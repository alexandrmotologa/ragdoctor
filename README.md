# ragdoctor

Production RAG knowledge-rot auditor: cross-document contradiction detector, dead-chunk coverage analyzer, and A/B chunking simulator in Python 3.12 (`Rich` CLI + FastAPI Web Studio).

## Overview

Knowledge bases degrade after deployment in three measurable ways:

1. **Cross-document contradictions**: A newer policy specifies a 30-day refund window while an older FAQ synced to the vector index still states 14 days, causing inconsistent LLM answers depending on top-k ranking.
2. **Dead chunks**: Over-split appendices and boilerplate sections absorb index storage with zero retrieval hits across production user queries.
3. **Query coverage gaps**: User questions fall below retrieval similarity thresholds because documentation lacks real troubleshooting phrasing, while teams adjust chunk sizes without running an A/B regression check.

`ragdoctor` audits the corpus deterministically in pure Python, surfaces exact line-level conflicts, maps chunk utilization against query logs, tests A/B chunking configurations on Recall@3, Recall@5, and MRR, and enforces human approval before triggering a re-index webhook.

## Ecosystem Positioning

`ragdoctor` has zero overlap with existing projects in `B:\workgit`:

- `parsebench` benchmarks PDF and OCR extraction accuracy (TEDS, Kendall Tau, CER).
- `chunkcraft` benchmarks ingestion-time text splitters and embedding models on single documents in TypeScript/React.
- `hnswprobe` profiles vector index tombstone bloat and HNSW recall decay in Go.
- `embdb`, `embshift`, and `searchcraft` implement embedded vector storage, shadow re-embedding migrations, and hybrid search widgets in Go.
- `multihop` handles multi-hop property-graph GraphRAG queries in Go.
- `needlescope` profiles context-window attention degradation and U-curve re-ordering in Go.
- `ragfuzz` stress-tests live RAG HTTP endpoints with adversarial fuzzing in Go.
- `docudrift` detects code-to-documentation drift from AST diffs in TypeScript.
- `ragdoctor` audits the semantic health of a live multi-document knowledge base against production query logs in Python 3.12.

## Quick Start

### 1. Local Python CLI

```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# Linux/macOS:
# source .venv/bin/activate

pip install -e ".[dev]"

# Scan the included 14-document sample corpus and 40 production queries
python -m ragdoctor scan --queries ragdoctor/sample_corpus/queries.json

# Run A/B chunking simulation (512/32 vs 256/64 header-prefixed)
python -m ragdoctor ab-test --queries ragdoctor/sample_corpus/queries.json

# Export reconciled markdown patches and CI evaluation JSON
python -m ragdoctor export-patch --out-dir ./out_patches
```

### 2. Local Web Studio

```bash
uvicorn ragdoctor.server:app --reload --port 8000
```

Open `http://localhost:8000` in a browser.

## Project Structure

```text
ragdoctor/
├── api/
│   └── index.py                  # Vercel ASGI entrypoint
├── ragdoctor/
│   ├── __init__.py
│   ├── __main__.py
│   ├── chunker.py                # Token and heading-aware A/B chunking engine
│   ├── retriever.py              # Deterministic BM25 + TF-IDF n-gram cosine & Recall@K / MRR
│   ├── contradictions.py         # Cross-doc numeric, polarity, and stale-year detector
│   ├── ai_judge.py               # Optional Gemini semantic verifier with deterministic fallback
│   ├── security.py               # Upload limits, path containment, anti-SSRF webhook validation
│   ├── storage.py                # Memory, SQLite WAL, and Supabase PostgREST persistence
│   ├── cli.py                    # Rich terminal audit, A/B test, and patch export commands
│   ├── server.py                 # FastAPI endpoints
│   └── sample_corpus/            # 14 realistic docs with planted conflicts + 40 queries
├── public/                       # Diagnostic Web Studio frontend
├── tests/                        # pytest unit and API integration suites
├── docs/
│   ├── ARCHITECTURE.md
│   ├── EVALUATION_MATH.md
│   └── supabase_schema.sql
├── pyproject.toml
├── requirements.txt
├── vercel.json
├── .env.example
└── LICENSE
```

## Environment Variables

Copy `.env.example` to `.env` for local configuration:

- `RAGDOCTOR_STORAGE_MODE`: `memory` (default), `sqlite`, or `supabase`.
- `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `RAGDOCTOR_SERVER_SECRET`: Required when `RAGDOCTOR_STORAGE_MODE=supabase`.
- `GEMINI_API_KEY`, `GEMINI_MODEL`: Optional server-side reconciliation assistant. When omitted or rate-limited, `ragdoctor` runs deterministically.
- `RAGDOCTOR_REINDEX_WEBHOOK_URL`, `RAGDOCTOR_WEBHOOK_HMAC_SECRET`: Optional HTTPS webhook triggered after human patch approval.

## Testing

```bash
pytest
```

## License

MIT License. See [LICENSE](file:///b:/workgit/ragdoctor/LICENSE).
