"""High-level audit orchestrator tying chunking, retrieval, contradictions, and A/B sim."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

from ragdoctor.ai_judge import refine_contradictions_with_gemini
from ragdoctor.chunker import chunk_corpus, load_corpus_from_directory, parse_queries_bytes
from ragdoctor.contradictions import compute_health_score, detect_contradictions
from ragdoctor.models import (
    ABComparisonResult,
    AuditRequest,
    AuditSummary,
    ChunkConfig,
    CorpusDocument,
    PatchRecord,
    PatchStatus,
    QueryLogEntry,
    RetrievalHit,
)
from ragdoctor.retriever import HybridIndex, evaluate_corpus_utilization, run_ab_simulation
from ragdoctor.security import validate_corpus_documents


def sample_corpus_dir() -> Path:
    """Return path to the bundled 14-document sample corpus."""
    return Path(__file__).resolve().parent / "sample_corpus"


def load_sample_dataset() -> tuple[list[CorpusDocument], list[QueryLogEntry]]:
    """Load the bundled 14-doc SaaS/HR/Support KB and 40 production query logs."""
    cdir = sample_corpus_dir()
    docs = [d for d in load_corpus_from_directory(cdir) if d.filename != "queries.json"]
    queries_file = cdir / "queries.json"
    queries = parse_queries_bytes(queries_file.read_bytes(), "queries.json") if queries_file.exists() else []
    return docs, queries


def run_full_audit(
    request: AuditRequest,
    ai_api_key: str | None = None,
    ai_allowed: bool = True,
) -> AuditSummary:
    """Execute deterministic corpus audit, optional Gemini refinement, and A/B preview."""
    docs = validate_corpus_documents(request.documents)
    chunks = chunk_corpus(docs, request.chunk_config)

    evaluated_chunks, coverage_gaps, metrics = evaluate_corpus_utilization(
        chunks=chunks,
        queries=request.queries,
        top_k=request.top_k,
        min_coverage_score=request.min_coverage_score,
    )

    contradictions = detect_contradictions(docs)
    if request.use_ai_judge and ai_allowed:
        contradictions = refine_contradictions_with_gemini(
            contradictions,
            api_key=ai_api_key,
        )

    dead_ratio = float(metrics["dead_chunk_ratio"])
    gap_ratio = float(metrics["coverage_gap_ratio"])
    health_score = compute_health_score(contradictions, dead_ratio, gap_ratio)

    ab_preview: ABComparisonResult | None = None
    if request.queries:
        ab_preview = run_ab_simulation(
            documents=docs,
            queries=request.queries,
            config_a=ChunkConfig(
                name="Config A (96 / 0 Naive)",
                chunk_tokens=96,
                overlap_tokens=0,
                header_prefixed=False,
            ),
            config_b=ChunkConfig(
                name="Config B (256 / 64 + Headers)",
                chunk_tokens=256,
                overlap_tokens=64,
                header_prefixed=True,
            ),
            top_k=request.top_k,
            min_coverage_score=request.min_coverage_score,
        )

    audit_id = f"aud_{uuid.uuid4().hex[:12]}"
    patches = [
        PatchRecord(
            patch_id=f"pat_{c.conflict_id.replace('cnf_', '')}",
            conflict_id=c.conflict_id,
            doc_a=c.doc_a,
            doc_b=c.doc_b,
            reconciled_text=c.reconciled_proposal,
            status=PatchStatus.PENDING,
        )
        for c in contradictions
    ]

    return AuditSummary(
        audit_id=audit_id,
        corpus_name=request.corpus_name,
        created_at=datetime.now(UTC).isoformat(),
        doc_count=len(docs),
        chunk_count=len(evaluated_chunks),
        query_count=len(request.queries),
        labeled_query_count=int(metrics["labeled_query_count"]),
        health_score=health_score,
        dead_chunk_count=int(metrics["dead_chunk_count"]),
        dead_chunk_ratio=dead_ratio,
        coverage_gap_count=len(coverage_gaps),
        coverage_gap_ratio=gap_ratio,
        contradiction_count=len(contradictions),
        recall_at_3=float(metrics["recall_at_3"]),
        recall_at_5=float(metrics["recall_at_5"]),
        mrr=float(metrics["mrr"]),
        min_coverage_score=request.min_coverage_score,
        top_k=request.top_k,
        chunk_config=request.chunk_config,
        chunks=evaluated_chunks,
        contradictions=contradictions,
        coverage_gaps=coverage_gaps,
        ab_preview=ab_preview,
        patches=patches,
    )


def query_corpus_interactive(
    documents: list[CorpusDocument],
    query_text: str,
    config: ChunkConfig | None = None,
    top_k: int = 5,
) -> list[RetrievalHit]:
    """Run an ad-hoc query against chunked documents to inspect live top-k ranking."""
    docs = validate_corpus_documents(documents)
    cfg = config or ChunkConfig()
    chunks = chunk_corpus(docs, cfg)
    index = HybridIndex(chunks)
    return index.search(query_text, top_k=top_k)


def render_patched_markdown(audit: AuditSummary, approved_patches: list[PatchRecord] | None = None) -> str:
    """Build a reconciled Markdown knowledge patch bundle from an audit."""
    patches = approved_patches if approved_patches is not None else audit.patches
    lines = [
        f"# ragdoctor Reconciliation Bundle ({audit.corpus_name})",
        "",
        f"- Audit ID: `{audit.audit_id}`",
        f"- Generated: `{audit.created_at}`",
        f"- Health Score: `{audit.health_score}/100`",
        f"- Dead Chunk Ratio: `{audit.dead_chunk_ratio}%` ({audit.dead_chunk_count}/{audit.chunk_count})",
        f"- Coverage Gaps: `{audit.coverage_gap_count}` / `{audit.query_count}` queries",
        "",
        "## Reconciled Policy Clauses",
        "",
    ]
    if not patches:
        lines.append("No cross-document contradictions detected.")
    else:
        for patch in patches:
            lines.extend(
                [
                    f"### {patch.conflict_id} ({patch.status.value})",
                    f"- Sources: `{patch.doc_a}` vs `{patch.doc_b}`",
                    f"- Reconciled Clause: {patch.reconciled_text}",
                ]
            )
            if patch.operator_note:
                lines.append(f"- Operator Note: {patch.operator_note}")
            lines.append("")

    if audit.coverage_gaps:
        lines.extend(["## Top Unanswered Coverage Gaps", ""])
        for gap in audit.coverage_gaps[:15]:
            lines.append(
                f"- [{gap.intent_cluster}] `{gap.query}` (best={gap.best_score:.3f}, freq={gap.frequency})"
            )
        lines.append("")

    return "\n".join(lines)


def build_ci_eval_json(audit: AuditSummary) -> str:
    """Serialize CI/CD machine-readable evaluation artifact."""
    payload = {
        "audit_id": audit.audit_id,
        "corpus_name": audit.corpus_name,
        "health_score": audit.health_score,
        "metrics": {
            "doc_count": audit.doc_count,
            "chunk_count": audit.chunk_count,
            "dead_chunk_ratio": audit.dead_chunk_ratio,
            "coverage_gap_count": audit.coverage_gap_count,
            "contradiction_count": audit.contradiction_count,
            "recall_at_3": audit.recall_at_3,
            "recall_at_5": audit.recall_at_5,
            "mrr": audit.mrr,
        },
        "ab_preview": audit.ab_preview.model_dump() if audit.ab_preview else None,
        "contradictions": [c.model_dump() for c in audit.contradictions],
    }
    return json.dumps(payload, indent=2)
