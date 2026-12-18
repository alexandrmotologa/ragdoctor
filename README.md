<p align="center">
  <img src="docs/images/logo.png?raw=true" alt="ragdoctor Logo" width="130" style="border-radius: 24px;" />
</p>

<h1 align="center">ragdoctor</h1>

<p align="center">
  <strong>Production RAG knowledge-rot auditor: cross-document contradiction detector, dead-chunk coverage analyzer, and A/B chunking simulator in Python 3.12.</strong>
</p>

<p align="center">
  <a href="https://ragdoctor.vercel.app"><img src="https://img.shields.io/badge/Live%20Studio-ragdoctor.vercel.app-10B981?style=flat-square" alt="Live Studio" /></a>
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.12" />
  <img src="https://img.shields.io/badge/FastAPI-0.115+-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/Supabase-Postgres%20RLS-3ECF8E?style=flat-square&logo=supabase&logoColor=white" alt="Supabase" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue?style=flat-square" alt="MIT License" /></a>
</p>

<p align="center">
  <img src="docs/images/ragdoctor_demo.gif?raw=true" alt="ragdoctor Live Interactive Demo" width="100%" />
</p>

---

## Overview

Knowledge bases degrade after deployment in three measurable ways:

1. **Cross-document contradictions**: A newer policy specifies a 30-day refund window while an older onboarding FAQ synced to the vector index still states 14 days, causing inconsistent LLM answers depending on top-k ranking.
2. **Dead chunks**: Over-split appendices and boilerplate sections absorb index storage with zero retrieval hits across production user queries.
3. **Query coverage gaps**: User questions fall below retrieval similarity thresholds because documentation lacks real troubleshooting terms, while teams adjust chunk sizes without running an A/B regression check.

`ragdoctor` audits the corpus deterministically in pure Python (`0.6 * BM25_norm + 0.4 * char_ngram_cosine`), isolates line-level conflicts, maps chunk utilization against query logs, tests A/B chunking configurations on `Recall@3`, `Recall@5`, and `MRR`, and requires human patch approval before firing an anti-SSRF protected re-index webhook.

Live Web Studio: [https://ragdoctor.vercel.app](https://ragdoctor.vercel.app)

---

## Interactive Web Studio & CLI

### 1. Chunk Utilization Heatmap & Side-by-Side Conflict Diff
Inspect every indexed chunk (`HOT`, `WARM`, `DEAD`) alongside conflicting cross-document quotes (`Doc A` vs `Doc B`), highlighted diverging values, and the Human Patch Approval Gate.

<p align="center">
  <img src="docs/images/ragdoctor_overview.png?raw=true" alt="ragdoctor Chunk Utilization Heatmap and Conflict Diff" width="100%" />
</p>

### 2. Query Coverage Gaps & Live Retrieval Tester
Cluster unanswered production queries falling below threshold and run one-click top-k retrieval diagnostics showing normalized BM25 and n-gram cosine scores.

<p align="center">
  <img src="docs/images/ragdoctor_gaps_query.png?raw=true" alt="ragdoctor Coverage Gaps and Live Query Tester" width="100%" />
</p>

### 3. A/B Chunking Simulator
Compare baseline vs candidate chunk sizes, overlap, and header-prefixing across the audited corpus and query log before re-indexing.

<p align="center">
  <img src="docs/images/ragdoctor_ab_sim.png?raw=true" alt="ragdoctor A/B Chunking Simulator" width="100%" />
</p>

### 4. Rich Terminal CLI & Mobile Layout
Run local audits and CI checks from the terminal or inspect reports across mobile viewports (`320px` to `1920px`).

<p align="center">
  <img src="docs/images/ragdoctor_cli.png?raw=true" alt="ragdoctor Rich CLI Terminal Audit" width="70%" />
  <img src="docs/images/ragdoctor_mobile.png?raw=true" alt="ragdoctor Mobile Responsive View" width="26%" />
</p>

---

## Ecosystem Positioning (`B:\workgit`)

`ragdoctor` has zero overlap with neighboring repositories in `B:\workgit`:

| Repository | Scope | Runtime |
|---|---|---|
| `parsebench` | Multimodal PDF and OCR table extraction benchmarks (TEDS, Kendall Tau, CER) | Python |
| `chunkcraft` | Ingestion-time text splitter visualizer and embedding benchmark on single files | TypeScript / React |
| `hnswprobe` | Low-level vector index tombstone bloat and HNSW recall profiler | Go |
| `embdb`, `embshift`, `searchcraft` | Embedded hybrid vector storage, shadow re-embedding migrator, and search widget | Go |
| `multihop` | SQLite property-graph multi-hop GraphRAG retrieval engine | Go |
| `needlescope` | Context-window attention degradation ("Lost in the Middle") profiler and proxy | Go |
| `ragfuzz` | Adversarial fuzzer and stress tester for live RAG HTTP endpoints | Go |
| `docudrift` | AST code-diffing engine for `README.md` and API documentation drift | TypeScript |
| `reconcileai` | Three-way Accounts Payable invoice, PO, and receipt matching auditor | Go |
| `ragdoctor` | Post-deployment multi-document knowledge base contradiction, dead-chunk, and A/B re-chunk auditor | Python 3.12 / FastAPI |

---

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
python -m ragdoctor scan

# Run A/B chunking simulation (96/0 vs 256/64 header-prefixed)
python -m ragdoctor ab-test

# Query the indexed corpus directly from terminal
python -m ragdoctor query "HMAC-SHA256 webhook signature" --top-k 3

# Export reconciled Markdown patches and CI evaluation JSON
python -m ragdoctor export-patch --out-dir ./out_patches
```

### 2. Local Web Studio

```bash
uvicorn ragdoctor.server:app --reload --port 8000
```

Open `http://localhost:8000` in a browser.

---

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
│   ├── cli.py                    # Rich terminal scan, ab-test, query, and export-patch commands
│   ├── server.py                 # FastAPI routes and static serving
│   └── sample_corpus/            # 14 realistic docs with planted conflicts + 40 queries
├── public/                       # Diagnostic Web Studio frontend
├── tests/                        # pytest unit and API integration suites
├── docs/
│   ├── ARCHITECTURE.md
│   ├── EVALUATION_MATH.md
│   ├── supabase_schema.sql
│   └── images/
├── pyproject.toml
├── requirements.txt
├── vercel.json
├── .env.example
└── LICENSE
```

---

## Environment Variables

Copy `.env.example` to `.env` for local configuration:

- `RAGDOCTOR_STORAGE_MODE`: `memory` (default), `sqlite`, or `supabase`.
- `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `RAGDOCTOR_SERVER_SECRET`: Required when `RAGDOCTOR_STORAGE_MODE=supabase`.
- `GEMINI_API_KEY`, `GEMINI_MODEL`: Optional server-side reconciliation assistant. When omitted or rate-limited, `ragdoctor` runs deterministically.
- `RAGDOCTOR_REINDEX_WEBHOOK_URL`, `RAGDOCTOR_WEBHOOK_HMAC_SECRET`: Optional HTTPS webhook triggered after human patch approval (loopback, private, and link-local IPs blocked).

## Testing & Linting

```bash
ruff check ragdoctor api tests
pytest -v
```

## License

MIT License. See [LICENSE](LICENSE).
