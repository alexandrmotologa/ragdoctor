"""FastAPI Diagnostic Studio backend for ragdoctor."""

from __future__ import annotations

import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ragdoctor import __version__
from ragdoctor.chunker import infer_document_year, parse_queries_bytes
from ragdoctor.engine import (
    build_ci_eval_json,
    load_sample_dataset,
    query_corpus_interactive,
    render_patched_markdown,
    run_full_audit,
)
from ragdoctor.models import (
    ABComparisonResult,
    ABSimulationRequest,
    AuditRequest,
    AuditSummary,
    ChunkConfig,
    CorpusDocument,
    PatchApprovalRequest,
    PatchRecord,
    PatchStatus,
    QueryLogEntry,
    RetrievalHit,
)
from ragdoctor.retriever import run_ab_simulation
from ragdoctor.security import (
    ALLOWED_DOC_EXTENSIONS,
    MAX_CORPUS_BYTES,
    MAX_DOC_CHARS,
    MAX_DOC_COUNT,
    SecurityValidationError,
    decode_text_bytes,
    dispatch_reindex_webhook,
    hash_client_ip,
    validate_corpus_documents,
    validate_public_webhook_url,
)
from ragdoctor.storage import create_storage_backend, get_storage_diagnostics

load_dotenv()

SESSION_KEY_RE = re.compile(r"^[a-zA-Z0-9_-]{3,64}$")

app = FastAPI(
    title="ragdoctor API",
    version=__version__,
    description="Production RAG knowledge-rot auditor, contradiction diff engine, and A/B chunk simulator.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

storage = create_storage_backend()
_session_corpora: dict[str, tuple[list[CorpusDocument], list[QueryLogEntry]]] = {}


def _resolve_session_key(raw_key: str | None) -> str:
    candidate = (raw_key or "").strip()
    if candidate and SESSION_KEY_RE.match(candidate):
        return candidate
    return "default-studio"


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "127.0.0.1"


def _ensure_session_corpus(session_key: str) -> tuple[list[CorpusDocument], list[QueryLogEntry]]:
    if session_key not in _session_corpora:
        restored = storage.get_corpus_snapshot(session_key)
        if restored is not None:
            _session_corpora[session_key] = restored
        else:
            docs, queries = load_sample_dataset()
            _session_corpora[session_key] = (docs, queries)
    return _session_corpora[session_key]


def _sanitize_upload_doc_id(raw_filename: str, seen_ids: set[str]) -> str:
    parts = [p for p in raw_filename.replace("\\", "/").split("/") if p and p not in {".", ".."}]
    candidate = "/".join(parts) if parts else "untitled.txt"
    if candidate not in seen_ids:
        seen_ids.add(candidate)
        return candidate
    stem = Path(candidate).stem
    suffix = Path(candidate).suffix
    idx = 2
    while f"{stem}_{idx}{suffix}" in seen_ids:
        idx += 1
    unique = f"{stem}_{idx}{suffix}"
    seen_ids.add(unique)
    return unique


class InteractiveQueryRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    top_k: int = Field(default=5, ge=1, le=20)
    chunk_config: ChunkConfig = Field(default_factory=ChunkConfig)
    documents: list[CorpusDocument] | None = Field(default=None, max_length=60)


class InteractiveQueryResponse(BaseModel):
    query: str
    hits: list[RetrievalHit]


@app.get("/api/health")
def health() -> dict:
    return {
        "status": "ok",
        "version": __version__,
        "storage_mode": storage.mode_name,
        "storage_diagnostics": get_storage_diagnostics(),
        "ai_judge_configured": bool((os.getenv("GEMINI_API_KEY") or "").strip()),
        "limits": {
            "max_corpus_mb": MAX_CORPUS_BYTES // (1024 * 1024),
            "max_docs": MAX_DOC_COUNT,
            "max_doc_chars": MAX_DOC_CHARS,
            "ai_rate_limit": "5/2min, 25/day per IP, 120/day global",
        },
    }


@app.get("/api/sample")
def get_sample(
    x_session_key: Annotated[str | None, Header()] = None,
) -> dict:
    session_key = _resolve_session_key(x_session_key)
    docs, queries = load_sample_dataset()
    _session_corpora[session_key] = (docs, queries)
    return {
        "corpus_name": "sample-saas-kb",
        "doc_count": len(docs),
        "query_count": len(queries),
        "documents": [d.model_dump() for d in docs],
        "queries": [q.model_dump() for q in queries],
    }


@app.post("/api/audit", response_model=AuditSummary)
def run_audit(
    payload: AuditRequest,
    request: Request,
    x_session_key: Annotated[str | None, Header()] = None,
    x_gemini_key: Annotated[str | None, Header()] = None,
) -> AuditSummary:
    session_key = _resolve_session_key(x_session_key)
    try:
        validated_docs = validate_corpus_documents(payload.documents)
    except SecurityValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    ai_allowed = False
    resolved_key = (x_gemini_key or os.getenv("GEMINI_API_KEY") or "").strip()
    if payload.use_ai_judge and resolved_key:
        salt = os.getenv("RAGDOCTOR_IP_SALT") or "ragdoctor-default-salt"
        ip_hash = hash_client_ip(_client_ip(request), salt)
        allowed, _reason = storage.consume_ai_rate_limit(ip_hash)
        ai_allowed = allowed

    summary = run_full_audit(
        request=payload,
        ai_api_key=resolved_key if ai_allowed else None,
        ai_allowed=ai_allowed,
    )
    _session_corpora[session_key] = (validated_docs, payload.queries)
    snapshot = {
        "documents": [d.model_dump() for d in validated_docs],
        "queries": [q.model_dump() for q in payload.queries],
    }
    storage.save_audit(session_key, summary, corpus_snapshot=snapshot)
    storage.append_audit_log(
        session_key=session_key,
        event_type="AUDIT_COMPLETED",
        actor="studio_user",
        target_id=summary.audit_id,
        details={
            "corpus_name": summary.corpus_name,
            "health_score": summary.health_score,
            "contradictions": summary.contradiction_count,
            "dead_chunk_ratio": summary.dead_chunk_ratio,
        },
    )
    return summary


@app.post("/api/audit/upload", response_model=AuditSummary)
async def upload_and_audit(
    request: Request,
    files: Annotated[list[UploadFile], File(...)],
    queries_file: Annotated[UploadFile | None, File()] = None,
    corpus_name: Annotated[str, Form()] = "uploaded-corpus",
    min_coverage_score: Annotated[float, Form()] = 0.38,
    top_k: Annotated[int, Form()] = 5,
    chunk_tokens: Annotated[int, Form()] = 96,
    overlap_tokens: Annotated[int, Form()] = 0,
    header_prefixed: Annotated[bool, Form()] = False,
    use_ai_judge: Annotated[bool, Form()] = False,
    x_session_key: Annotated[str | None, Header()] = None,
    x_gemini_key: Annotated[str | None, Header()] = None,
) -> AuditSummary:
    if len(files) > MAX_DOC_COUNT:
        raise HTTPException(
            status_code=422,
            detail=f"Upload exceeds {MAX_DOC_COUNT} document limit.",
        )

    docs: list[CorpusDocument] = []
    total_bytes = 0
    seen_ids: set[str] = set()
    for up in files:
        safe_id = _sanitize_upload_doc_id(up.filename or "untitled.txt", seen_ids)
        ext = Path(safe_id).suffix.lower()
        if ext not in ALLOWED_DOC_EXTENSIONS:
            raise HTTPException(
                status_code=422,
                detail=f"Unsupported file extension for '{safe_id}'. Allowed: {', '.join(sorted(ALLOWED_DOC_EXTENSIONS))}.",
            )
        raw_bytes = await up.read()
        total_bytes += len(raw_bytes)
        if total_bytes > MAX_CORPUS_BYTES:
            raise HTTPException(
                status_code=422,
                detail=f"Total upload exceeds {MAX_CORPUS_BYTES // (1024 * 1024)} MB limit.",
            )
        text = decode_text_bytes(raw_bytes)
        if len(text) > MAX_DOC_CHARS:
            raise HTTPException(
                status_code=422,
                detail=f"Document '{safe_id}' exceeds {MAX_DOC_CHARS:,} characters.",
            )
        docs.append(
            CorpusDocument(
                doc_id=safe_id,
                filename=safe_id,
                content=text,
                year=infer_document_year(safe_id, text),
            )
        )

    queries: list[QueryLogEntry] = []
    if queries_file is not None:
        q_bytes = await queries_file.read()
        try:
            queries = parse_queries_bytes(q_bytes, queries_file.filename or "queries.json")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"Invalid query log file: {exc}") from exc

    audit_req = AuditRequest(
        corpus_name=corpus_name.strip() or "uploaded-corpus",
        documents=docs,
        queries=queries,
        min_coverage_score=min_coverage_score,
        top_k=top_k,
        chunk_config=ChunkConfig(
            name=f"{chunk_tokens}/{overlap_tokens}",
            chunk_tokens=chunk_tokens,
            overlap_tokens=overlap_tokens,
            header_prefixed=header_prefixed,
        ),
        use_ai_judge=use_ai_judge,
    )
    return run_audit(
        payload=audit_req,
        request=request,
        x_session_key=x_session_key,
        x_gemini_key=x_gemini_key,
    )


@app.get("/api/audit/latest")
def get_latest_audit(
    x_session_key: Annotated[str | None, Header()] = None,
) -> dict:
    session_key = _resolve_session_key(x_session_key)
    latest = storage.get_latest_audit(session_key)
    if latest is None:
        docs, queries = load_sample_dataset()
        latest = run_full_audit(
            AuditRequest(
                corpus_name="sample-saas-kb",
                documents=docs,
                queries=queries,
            )
        )
        _session_corpora[session_key] = (docs, queries)
        storage.save_audit(
            session_key,
            latest,
            corpus_snapshot={
                "documents": [d.model_dump() for d in docs],
                "queries": [q.model_dump() for q in queries],
            },
        )
    else:
        docs, queries = _ensure_session_corpus(session_key)
    return {
        "audit": latest.model_dump(),
        "patches": [p.model_dump() for p in storage.list_patches(session_key)],
        "history": storage.list_audits(session_key, limit=8),
        "corpus": {
            "documents": [d.model_dump() for d in docs],
            "queries": [q.model_dump() for q in queries],
        },
    }


@app.post("/api/query", response_model=InteractiveQueryResponse)
def test_query(
    payload: InteractiveQueryRequest,
    x_session_key: Annotated[str | None, Header()] = None,
) -> InteractiveQueryResponse:
    session_key = _resolve_session_key(x_session_key)
    docs = payload.documents
    if not docs:
        docs, _ = _ensure_session_corpus(session_key)
    try:
        hits = query_corpus_interactive(
            documents=docs,
            query_text=payload.query,
            config=payload.chunk_config,
            top_k=payload.top_k,
        )
    except SecurityValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return InteractiveQueryResponse(query=payload.query, hits=hits)


@app.post("/api/ab-simulate", response_model=ABComparisonResult)
def simulate_ab(
    payload: ABSimulationRequest,
    x_session_key: Annotated[str | None, Header()] = None,
) -> ABComparisonResult:
    session_key = _resolve_session_key(x_session_key)
    session_docs, session_queries = _ensure_session_corpus(session_key)
    raw_docs = payload.documents if payload.documents else session_docs
    try:
        docs = validate_corpus_documents(raw_docs)
    except SecurityValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    queries = payload.queries if payload.queries else session_queries

    return run_ab_simulation(
        documents=docs,
        queries=queries,
        config_a=payload.config_a,
        config_b=payload.config_b,
        top_k=payload.top_k,
        min_coverage_score=payload.min_coverage_score,
    )


@app.post("/api/patch/approve", response_model=PatchRecord)
def approve_patch(
    payload: PatchApprovalRequest,
    x_session_key: Annotated[str | None, Header()] = None,
) -> PatchRecord:
    session_key = _resolve_session_key(x_session_key)
    target_webhook = (payload.webhook_url or os.getenv("RAGDOCTOR_REINDEX_WEBHOOK_URL") or "").strip()

    webhook_status: str | None = None
    if payload.decision == "APPROVED" and target_webhook:
        try:
            validate_public_webhook_url(target_webhook)
        except SecurityValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        hmac_secret = (os.getenv("RAGDOCTOR_WEBHOOK_HMAC_SECRET") or "").strip() or None
        ok, status_msg = dispatch_reindex_webhook(
            webhook_url=target_webhook,
            payload={
                "event": "ragdoctor.patch.approved",
                "audit_id": payload.audit_id,
                "conflict_id": payload.conflict_id,
                "doc_a": payload.doc_a,
                "doc_b": payload.doc_b,
                "reconciled_text": payload.reconciled_text,
                "approved_at": datetime.now(UTC).isoformat(),
            },
            hmac_secret=hmac_secret,
        )
        webhook_status = status_msg if ok else f"failed:{status_msg}"

    record = PatchRecord(
        patch_id=f"pat_{payload.conflict_id.replace('cnf_', '')}",
        conflict_id=payload.conflict_id,
        doc_a=payload.doc_a,
        doc_b=payload.doc_b,
        reconciled_text=payload.reconciled_text,
        status=PatchStatus(payload.decision),
        operator_note=payload.operator_note,
        webhook_status=webhook_status,
        resolved_at=datetime.now(UTC).isoformat(),
    )
    storage.save_patch_decision(session_key, payload.audit_id, record)
    storage.append_audit_log(
        session_key=session_key,
        event_type=f"PATCH_{payload.decision}",
        actor="human_reviewer",
        target_id=payload.conflict_id,
        details={
            "doc_a": payload.doc_a,
            "doc_b": payload.doc_b,
            "webhook_status": webhook_status,
        },
    )
    return record


@app.get("/api/export/{audit_id}")
def export_audit_artifact(
    audit_id: str,
    format: str = "md",
    session_key_param: str | None = None,
    x_session_key: Annotated[str | None, Header()] = None,
) -> PlainTextResponse:
    session_key = _resolve_session_key(x_session_key or session_key_param)
    audit = storage.get_audit(session_key, audit_id) or storage.get_latest_audit(session_key)
    if audit is None:
        raise HTTPException(status_code=404, detail="Audit not found.")

    if format.lower() == "json":
        return PlainTextResponse(
            content=build_ci_eval_json(audit),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="ragdoctor_{audit.audit_id}.json"'},
        )

    patches = storage.list_patches(session_key)
    return PlainTextResponse(
        content=render_patched_markdown(audit, approved_patches=patches or audit.patches),
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="ragdoctor_{audit.audit_id}_patches.md"'},
    )


_public_dir = Path(__file__).resolve().parent.parent / "public"
if _public_dir.exists() and _public_dir.is_dir():
    app.mount("/", StaticFiles(directory=str(_public_dir), html=True), name="studio")
