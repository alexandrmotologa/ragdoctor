"""Integration tests for FastAPI endpoints, upload guardrails, A/B simulator, and patch gate."""

from __future__ import annotations

from fastapi.testclient import TestClient

from ragdoctor.server import app

client = TestClient(app)


def test_health_and_sample_endpoints():
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["limits"]["max_docs"] == 60

    sample_resp = client.get("/api/sample", headers={"X-Session-Key": "test-session-1"})
    assert sample_resp.status_code == 200
    sample_data = sample_resp.json()
    assert sample_data["doc_count"] == 14
    assert sample_data["query_count"] == 40


def test_audit_query_ab_and_patch_flow():
    headers = {"X-Session-Key": "test-session-flow"}
    latest_resp = client.get("/api/audit/latest", headers=headers)
    assert latest_resp.status_code == 200
    latest = latest_resp.json()
    audit = latest["audit"]
    assert audit["doc_count"] == 14
    assert audit["contradiction_count"] >= 3

    # Interactive query test
    q_resp = client.post(
        "/api/query",
        headers=headers,
        json={"query": "HMAC-SHA256 signature verification 300 seconds", "top_k": 3},
    )
    assert q_resp.status_code == 200
    hits = q_resp.json()["hits"]
    assert len(hits) >= 1
    assert hits[0]["doc_id"] == "08_webhook_retries.md"

    # A/B simulate
    sample = client.get("/api/sample", headers=headers).json()
    ab_resp = client.post(
        "/api/ab-simulate",
        headers=headers,
        json={"documents": sample["documents"], "queries": sample["queries"]},
    )
    assert ab_resp.status_code == 200
    ab = ab_resp.json()
    assert ab["strategy_b"]["recall_at_5"] >= ab["strategy_a"]["recall_at_5"]

    # Patch approval blocks SSRF webhook URLs cleanly
    first_conflict = audit["contradictions"][0]
    bad_patch = client.post(
        "/api/patch/approve",
        headers=headers,
        json={
            "audit_id": audit["audit_id"],
            "conflict_id": first_conflict["conflict_id"],
            "doc_a": first_conflict["doc_a"],
            "doc_b": first_conflict["doc_b"],
            "reconciled_text": first_conflict["reconciled_proposal"],
            "decision": "APPROVED",
            "webhook_url": "http://127.0.0.1:8080/internal",
        },
    )
    assert bad_patch.status_code == 422

    # Valid approval without webhook succeeds and persists
    good_patch = client.post(
        "/api/patch/approve",
        headers=headers,
        json={
            "audit_id": audit["audit_id"],
            "conflict_id": first_conflict["conflict_id"],
            "doc_a": first_conflict["doc_a"],
            "doc_b": first_conflict["doc_b"],
            "reconciled_text": first_conflict["reconciled_proposal"],
            "decision": "APPROVED",
            "operator_note": "Verified against 2026 Finance policy.",
        },
    )
    assert good_patch.status_code == 200
    assert good_patch.json()["status"] == "APPROVED"

    # Export Markdown & JSON
    md_export = client.get(f"/api/export/{audit['audit_id']}?format=md", headers=headers)
    assert md_export.status_code == 200
    assert "Verified against 2026 Finance policy." in md_export.text

    json_export = client.get(f"/api/export/{audit['audit_id']}?format=json", headers=headers)
    assert json_export.status_code == 200
    assert audit["audit_id"] in json_export.text


def test_upload_endpoint_validates_extensions_and_runs_audit():
    headers = {"X-Session-Key": "test-upload-1"}
    resp = client.post(
        "/api/audit/upload",
        headers=headers,
        files=[
            ("files", ("policy_2026.md", b"# Refund\nRefunds take 30 days for hardware.", "text/markdown")),
            ("files", ("faq_2024.md", b"# FAQ\nRefunds take 14 days for hardware.", "text/markdown")),
            ("queries_file", ("queries.json", b'[{"query_id":"q1","query":"hardware refund days"}]', "application/json")),
        ],
        data={"corpus_name": "upload-smoke"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["corpus_name"] == "upload-smoke"
    assert body["contradiction_count"] == 1

    bad_ext = client.post(
        "/api/audit/upload",
        headers=headers,
        files=[("files", ("evil.exe", b"MZ...", "application/octet-stream"))],
    )
    assert bad_ext.status_code == 422


def test_upload_subfolder_disambiguation_and_cold_start_snapshot():
    headers = {"X-Session-Key": "test-cold-start"}
    resp = client.post(
        "/api/audit/upload",
        headers=headers,
        files=[
            ("files", ("hr/policy.md", b"# HR\nEquipment cap is EUR 1200 per year.", "text/markdown")),
            ("files", ("sales/policy.md", b"# Sales\nEquipment cap is EUR 400 per year.", "text/markdown")),
        ],
        data={"corpus_name": "multi-folder", "overlap_tokens": "16", "header_prefixed": "true"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["doc_count"] == 2
    assert body["contradiction_count"] == 1
    assert body["chunk_config"]["overlap_tokens"] == 16
    assert body["chunk_config"]["header_prefixed"] is True

    # Simulate cold-start cache eviction: clear in-memory _session_corpora and ensure snapshot restores
    from ragdoctor import server

    server._session_corpora.pop("test-cold-start", None)
    q_resp = client.post("/api/query", headers=headers, json={"query": "EUR 1200 equipment cap"})
    assert q_resp.status_code == 200
    hits = q_resp.json()["hits"]
    assert hits[0]["doc_id"] == "hr/policy.md"

    # Export with X-Session-Key header retrieves custom uploaded audit
    exp = client.get(f"/api/export/{body['audit_id']}?format=json", headers=headers)
    assert exp.status_code == 200
    assert "multi-folder" in exp.text
