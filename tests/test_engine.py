"""Unit tests for ragdoctor core chunker, retriever, contradiction detector, and security."""

from __future__ import annotations

from pathlib import Path

import pytest

from ragdoctor.ai_judge import refine_contradictions_with_gemini
from ragdoctor.chunker import parse_queries_bytes
from ragdoctor.contradictions import detect_contradictions
from ragdoctor.engine import load_sample_dataset, query_corpus_interactive, run_full_audit
from ragdoctor.models import AuditRequest, ChunkConfig, ConflictType, CorpusDocument
from ragdoctor.retriever import run_ab_simulation
from ragdoctor.security import (
    SecurityValidationError,
    resolve_safe_corpus_files,
    sign_webhook_payload,
    validate_corpus_documents,
    validate_public_webhook_url,
)


def test_sample_corpus_audit_detects_conflicts_dead_chunks_and_gaps():
    docs, queries = load_sample_dataset()
    assert len(docs) == 14
    assert len(queries) == 40

    summary = run_full_audit(
        AuditRequest(
            corpus_name="sample-saas-kb",
            documents=docs,
            queries=queries,
            top_k=5,
            min_coverage_score=0.38,
        )
    )

    assert summary.doc_count == 14
    assert summary.chunk_count >= 14
    # Exactly the 3 planted contradictions (redundant stale-year noise suppressed).
    assert summary.contradiction_count == 3

    conflict_types = {c.conflict_type for c in summary.contradictions}
    assert ConflictType.NUMERIC_CONFLICT in conflict_types
    assert ConflictType.POLARITY_CONFLICT in conflict_types
    assert all(c.doc_a_highlight and c.doc_b_highlight for c in summary.contradictions)

    # Dead chunks from archival SOAP, catering, and legal disclaimers must be detected.
    assert summary.dead_chunk_count > 0
    assert summary.dead_chunk_ratio > 0.0

    # Queries 29-40 target missing topics and must appear as coverage gaps.
    assert summary.coverage_gap_count >= 6
    assert 0.0 <= summary.health_score <= 100.0


def test_ab_simulation_compares_two_configs():
    docs, queries = load_sample_dataset()
    res = run_ab_simulation(
        documents=docs,
        queries=queries,
        config_a=ChunkConfig(name="A", chunk_tokens=512, overlap_tokens=32, header_prefixed=False),
        config_b=ChunkConfig(name="B", chunk_tokens=128, overlap_tokens=32, header_prefixed=True),
        top_k=5,
    )
    assert res.strategy_a.chunk_count > 0
    assert res.strategy_b.chunk_count >= res.strategy_a.chunk_count
    assert res.strategy_b.recall_at_5 >= res.strategy_a.recall_at_5


def test_contradiction_suppresses_same_doc_and_unit_mismatch():
    docs = [
        CorpusDocument(
            doc_id="a.md",
            filename="a.md",
            year=2025,
            content=(
                "Hardware refunds are valid for 30 days after parcel delivery.\n"
                "Standard SLA availability is guaranteed at 30% minimum uptime.\n"
                "Previously refunds were capped at 14 days in 2022.\n"
            ),
        ),
        CorpusDocument(
            doc_id="b.md",
            filename="b.md",
            year=2025,
            content="Hardware refunds are valid for 30 days after parcel delivery.\n",
        ),
    ]
    findings = detect_contradictions(docs)
    assert len(findings) == 0


def test_empty_single_doc_and_zero_queries_edge_cases():
    docs = [
        CorpusDocument(
            doc_id="only.md",
            filename="only.md",
            content="# Single Doc\n\nAPI keys support 100 requests per minute.",
        )
    ]
    summary = run_full_audit(
        AuditRequest(corpus_name="single", documents=docs, queries=[])
    )
    assert summary.contradiction_count == 0
    assert summary.coverage_gap_count == 0
    assert summary.dead_chunk_count == summary.chunk_count
    assert summary.recall_at_5 == 0.0


def test_interactive_query_and_csv_parser():
    docs, _ = load_sample_dataset()
    hits = query_corpus_interactive(docs, "HMAC-SHA256 webhook signature X-Signature-256", top_k=3)
    assert len(hits) > 0
    assert hits[0].doc_id == "08_webhook_retries.md"

    csv_bytes = (
        b"query_id,query,expected_doc,expected_terms,frequency\n"
        b"q_csv_1,What is the hardware return window?,01_refund_policy_2026.md,30 days|unopened,4\n"
    )
    parsed = parse_queries_bytes(csv_bytes, "logs.csv")
    assert len(parsed) == 1
    assert parsed[0].frequency == 4
    assert parsed[0].expected_terms == ["30 days", "unopened"]


def test_security_limits_path_traversal_and_ssrf(tmp_path: Path):
    # Path traversal / empty dir check
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    with pytest.raises(SecurityValidationError):
        resolve_safe_corpus_files(empty_dir)

    # Doc count cap
    too_many = [
        CorpusDocument(doc_id=f"d{i}.md", filename=f"d{i}.md", content="hello world policy 10 days")
        for i in range(61)
    ]
    with pytest.raises(SecurityValidationError):
        validate_corpus_documents(too_many)

    # Anti-SSRF blocks HTTP, localhost, loopback, private IPs, metadata IP
    for bad_url in [
        "http://example.com/hook",
        "https://localhost/hook",
        "https://127.0.0.1/hook",
        "https://169.254.169.254/latest/meta-data",
        "https://10.0.0.5/internal",
        "https://192.168.1.10/webhook",
    ]:
        with pytest.raises(SecurityValidationError):
            validate_public_webhook_url(bad_url)

    sig = sign_webhook_payload(b'{"ok":true}', "secret123")
    assert sig.startswith("sha256=")


def test_ai_judge_falls_back_deterministically_without_key():
    docs, _ = load_sample_dataset()
    findings = detect_contradictions(docs)
    assert len(findings) >= 3
    refined = refine_contradictions_with_gemini(findings, api_key="")
    assert refined == findings
    assert all(f.judge_source == "deterministic" for f in refined)
