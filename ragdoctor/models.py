"""Pydantic data contracts for ragdoctor audits, A/B simulations, and patches."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class ConflictType(str, Enum):
    NUMERIC_CONFLICT = "NUMERIC_CONFLICT"
    POLARITY_CONFLICT = "POLARITY_CONFLICT"
    STALE_DATE_SUPERSESSION = "STALE_DATE_SUPERSESSION"


class Severity(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class PatchStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class CorpusDocument(BaseModel):
    """Single knowledge base document submitted for audit."""

    doc_id: str = Field(..., min_length=1, max_length=200)
    filename: str = Field(..., min_length=1, max_length=260)
    content: str = Field(..., max_length=25_000)
    year: int | None = Field(default=None, ge=1990, le=2100)

    @field_validator("doc_id", "filename")
    @classmethod
    def strip_names(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Identifier cannot be blank.")
        return cleaned


class QueryLogEntry(BaseModel):
    """Production search query with optional expected target document or phrase."""

    query_id: str = Field(..., min_length=1, max_length=120)
    query: str = Field(..., min_length=1, max_length=1_000)
    expected_doc: str | None = Field(default=None, max_length=200)
    expected_terms: list[str] = Field(default_factory=list)
    frequency: int = Field(default=1, ge=1, le=100_000)


class ChunkConfig(BaseModel):
    """Chunking strategy configuration for corpus indexing and A/B simulation."""

    name: str = Field(default="baseline-96-0", min_length=1, max_length=64)
    chunk_tokens: int = Field(default=96, ge=32, le=2048)
    overlap_tokens: int = Field(default=0, ge=0, le=512)
    header_prefixed: bool = Field(default=False)

    @field_validator("overlap_tokens")
    @classmethod
    def validate_overlap(cls, v: int, info) -> int:
        chunk_tokens = info.data.get("chunk_tokens", 512)
        if v >= chunk_tokens:
            raise ValueError("overlap_tokens must be smaller than chunk_tokens.")
        return v


class DocumentChunk(BaseModel):
    """Indexed text chunk with line boundaries and retrieval utilization."""

    chunk_id: str
    doc_id: str
    filename: str
    section_heading: str
    text: str
    token_count: int
    start_line: int
    end_line: int
    year: int | None = None
    hit_count: int = 0
    avg_score: float = 0.0
    status: Literal["HOT", "WARM", "DEAD"] = "DEAD"


class ContradictionFinding(BaseModel):
    """Verified cross-document policy or numeric conflict."""

    conflict_id: str
    conflict_type: ConflictType
    severity: Severity
    topic_terms: list[str]
    doc_a: str
    doc_a_line: int
    doc_a_year: int | None = None
    doc_a_quote: str
    doc_a_highlight: str | None = None
    doc_b: str
    doc_b_line: int
    doc_b_year: int | None = None
    doc_b_quote: str
    doc_b_highlight: str | None = None
    evidence_summary: str
    reconciled_proposal: str
    judge_source: Literal["deterministic", "gemini"] = "deterministic"


class CoverageGap(BaseModel):
    """Production query falling below retrieval coverage threshold."""

    query_id: str
    query: str
    best_score: float
    best_doc: str | None = None
    best_chunk_id: str | None = None
    intent_cluster: str
    frequency: int = 1


class RetrievalHit(BaseModel):
    """Single retrieved chunk for interactive query testing."""

    chunk_id: str
    doc_id: str
    section_heading: str
    start_line: int
    end_line: int
    score: float
    bm25_norm: float
    cosine_score: float
    snippet: str


class ABStrategyMetrics(BaseModel):
    """Retrieval quality metrics for one chunking strategy."""

    config: ChunkConfig
    chunk_count: int
    dead_chunk_count: int
    dead_chunk_ratio: float
    recall_at_3: float
    recall_at_5: float
    mrr: float
    avg_top_score: float


class ABComparisonResult(BaseModel):
    """Side-by-side comparison of Strategy A vs Strategy B."""

    strategy_a: ABStrategyMetrics
    strategy_b: ABStrategyMetrics
    recall_at_5_delta: float
    mrr_delta: float
    dead_chunk_ratio_delta: float
    recommended: Literal["A", "B", "TIE"]
    rationale: str


class PatchRecord(BaseModel):
    """Human curation gate record for a contradiction patch."""

    patch_id: str
    conflict_id: str
    doc_a: str
    doc_b: str
    reconciled_text: str
    status: PatchStatus = PatchStatus.PENDING
    operator_note: str | None = None
    webhook_status: str | None = None
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    resolved_at: str | None = None


class AuditRequest(BaseModel):
    """Input payload for running a full corpus diagnostic audit."""

    corpus_name: str = Field(default="uploaded-corpus", min_length=1, max_length=120)
    documents: list[CorpusDocument] = Field(..., min_length=1, max_length=60)
    queries: list[QueryLogEntry] = Field(default_factory=list, max_length=500)
    min_coverage_score: float = Field(default=0.38, ge=0.05, le=0.95)
    top_k: int = Field(default=5, ge=1, le=20)
    chunk_config: ChunkConfig = Field(default_factory=ChunkConfig)
    use_ai_judge: bool = Field(default=False)


class ABSimulationRequest(BaseModel):
    """Input payload for simulating two chunking strategies on the same corpus."""

    documents: list[CorpusDocument] | None = Field(default=None, max_length=60)
    queries: list[QueryLogEntry] = Field(default_factory=list, max_length=500)
    config_a: ChunkConfig = Field(
        default_factory=lambda: ChunkConfig(
            name="Config A (96 / 0 Naive)",
            chunk_tokens=96,
            overlap_tokens=0,
            header_prefixed=False,
        )
    )
    config_b: ChunkConfig = Field(
        default_factory=lambda: ChunkConfig(
            name="Config B (256 / 64 + Headers)",
            chunk_tokens=256,
            overlap_tokens=64,
            header_prefixed=True,
        )
    )
    top_k: int = Field(default=5, ge=1, le=20)
    min_coverage_score: float = Field(default=0.38, ge=0.05, le=0.95)


class PatchApprovalRequest(BaseModel):
    """Human sign-off decision for a reconciled contradiction patch."""

    audit_id: str | None = None
    conflict_id: str = Field(..., min_length=1, max_length=120)
    doc_a: str = Field(..., min_length=1, max_length=200)
    doc_b: str = Field(..., min_length=1, max_length=200)
    reconciled_text: str = Field(..., min_length=10, max_length=10_000)
    decision: Literal["APPROVED", "REJECTED"]
    operator_note: str | None = Field(default=None, max_length=1_000)
    webhook_url: str | None = Field(default=None, max_length=500)


class AuditSummary(BaseModel):
    """Complete diagnostic result returned by CLI and FastAPI."""

    audit_id: str
    corpus_name: str
    created_at: str
    doc_count: int
    chunk_count: int
    query_count: int
    labeled_query_count: int
    health_score: float
    dead_chunk_count: int
    dead_chunk_ratio: float
    coverage_gap_count: int
    coverage_gap_ratio: float
    contradiction_count: int
    recall_at_3: float
    recall_at_5: float
    mrr: float
    min_coverage_score: float
    top_k: int
    chunk_config: ChunkConfig
    chunks: list[DocumentChunk]
    contradictions: list[ContradictionFinding]
    coverage_gaps: list[CoverageGap]
    ab_preview: ABComparisonResult | None = None
    patches: list[PatchRecord] = Field(default_factory=list)
