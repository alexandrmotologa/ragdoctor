# `ragdoctor`: Architecture, Engineering and Vercel Deployment Master Plan

> Production RAG knowledge-rot auditor: cross-document contradiction detector, dead-chunk coverage analyzer, and A/B chunking simulator.
> Target positioning: Applied AI Engineer, RAG Evaluation & Knowledge Systems Architect, Python Automation Developer.
> Deployment model: **Python 3.12 CLI (`Rich` terminal reports) + FastAPI Audit Engine deployed live on Vercel** so recruiters and engineers can either run `ragdoctor audit` in terminal or inspect contradiction diffs and chunk heatmaps interactively in the browser.

## 1. Executive Summary and Strategic Positioning

### 1.1 Real-World Business Problem
Building a "Chat with PDFs" RAG prototype takes one afternoon, but after 90 days in production, company knowledge bases rot in three invisible ways:
1. **Cross-document contradictions:** An updated 2026 refund policy states *"30-day return window for unopened hardware"* while an older onboarding FAQ still synced to Qdrant/pgvector says *"14-day limit on all electronics"*, causing the LLM to hallucinate inconsistent answers depending on which chunk wins top-k.
2. **Dead chunks and bloated embeddings:** Over-chunked appendices, boilerplates, and boilerplate tables absorb 40% of vector index storage with `0` retrieval hits across 1,000 real user queries while crowding out dense policy clauses.
3. **Unmeasured query coverage gaps:** Real customer questions fall below similarity thresholds (`max cosine < 0.55`) because documentation omits actual troubleshooting terms, yet engineering teams re-chunk blindly without running an A/B regression check first.

### 1.2 Ecosystem Audit Across `B:\workgit` (0% Overlap)
An audit of existing repositories in `B:\workgit` confirms zero functional duplication:
- `parsebench`: Multimodal PDF/OCR extraction fidelity benchmark (Table TEDS, Reading Order Kendall Tau, CER).
- `chunkcraft`: Ingestion-time TypeScript/React 19 chunking splitter visualizer and embedding model benchmark on single documents.
- `hnswprobe`: Low-level HNSW vector database index decay, tombstone bloat, and recall profiler in Go.
- `embdb` / `embshift` / `searchcraft`: Embedded vector/BM25 database, zero-downtime shadow re-embedding migrator, and hybrid search command palette in Go.
- `multihop`: Agentic multi-hop SQLite property-graph GraphRAG retrieval engine in Go.
- `needlescope`: Context-window attention degradation ("Lost in the Middle") U-curve profiler and re-ordering proxy in Go.
- `ragfuzz`: Adversarial fuzzing and semantic stress-testing engine in Go for live RAG endpoints.
- `docudrift`: AST code-diffing engine that updates `README.md` and API docs when source code changes.
- `reconcileai`: 3-way Accounts Payable invoice, PO, and receipt matching auditor in Go.
- `ragdoctor` (this project): Audits the **post-deployment semantic health of the Knowledge Base corpus itself** in **Python 3.12 (`FastAPI` + `Rich` CLI)**. Unlike `chunkcraft` (ingestion splitter & embedding benchmark) or `docudrift` (code-to-doc drift), `ragdoctor` evaluates multi-document production corpora (`MD/TXT/JSON/CSV`) against real query-log telemetry: it detects cross-document numeric, polarity, and stale-year contradictions with side-by-side line quotes, maps dead chunks (`0` top-k retrieval hits) and coverage gaps (`best_score < threshold`), simulates targeted A/B re-chunking impact (`Recall@K`, `MRR`, dead-chunk reduction) on the audited corpus, and enforces a Human Patch Approval gate before firing an anti-SSRF protected re-index webhook.

### 1.3 Portfolio, GitHub and LinkedIn Positioning
- GitHub metadata coupling (12 topics across 4 dimensions):
  - Primary Domain: `rag-evaluation`, `knowledge-management`, `applied-ai`, `vector-search`
  - Protocols / Formats: `markdown-corpus`, `json-schema`, `cli-tool`
  - Engineering Patterns: `contradiction-detection`, `deterministic-retrieval`, `human-in-the-loop`
  - Stack / Category: `python`, `fastapi`, `supabase`
- 90-second demo hook: Upload or load a realistic 14-document company Knowledge Base + 40 production query logs (`JSON/CSV/MD`), run **Scan Corpus**, immediately see **3 verified numeric/policy contradictions** side by side with exact line highlights (*14 days vs 30 days*, *EUR 500 vs EUR 1,200 cap*), inspect the **Chunk Utilization Heatmap** spotting 38% dead chunks, run the **A/B Chunk Simulator** lifting Recall@5 from `68%` to `91%`, approve a patch in the Human Curation Gate, and export a patched corpus + CI eval JSON.

## 2. System Architecture

```
+-----------------------------------------------------------------------+
|       Corpus & Telemetry Intake (Docs MD/TXT + Query Logs JSON/CSV)   |
|   CLI (`ragdoctor scan ./kb`)  OR  Web Upload (<= 4 MB, <= 60 docs)   |
+-----------------------------------------------------------------------+
                                   |
                                   v
+-----------------------------------------------------------------------+
|          Python 3.12 Deterministic Audit & Evaluation Engine          |
|                                                                       |
|  +-----------------------------+     +-----------------------------+  |
|  | Contradiction Detector      |---->| Telemetry & Dead-Chunk Map  |  |
|  | - Extracts claims w/ numbers|     | - BM25 + TF-IDF cosine Sim  |  |
|  |   durations, money, modals  |     | - Top-k simulation on logs  |  |
|  |   ("must", "never", "only") |     | - Hit count per chunk       |  |
|  | - Gemini Judge + regex rule |     | - Gap queries (< threshold) |  |
|  +-----------------------------+     +-----------------------------+  |
|                                                    |                  |
|                                                    v                  |
|  +-----------------------------------------------------------------+  |
|  |        A/B Chunking & Re-Index Gate Simulator                   |  |
|  |  - Compares Chunk Size/Overlap configs on Recall@K & MRR        |  |
|  |  - Never re-indexes without Human Patch Sign-Off                |  |
|  +-----------------------------------------------------------------+  |
+-------------------------------------|---------------------------------+
                                      |
             +------------------------+------------------------+
             v                                                 v
+-------------------------------+         +-----------------------------+
|  Supabase Postgres (RLS)      |         |  CLI Rich Report & Web UI   |
|  - ragdoctor_* tables         |         |  - Side-by-Side Conflict Diff|
|  - Rate Limits & Audit Log    |         |  - A/B Recall@5 Bar Metrics |
|                               |         |  - Export Patched MD + JSON |
+-------------------------------+         +-----------------------------+
```

## 3. Mathematical, Algorithmic and Security Rules

### 3.1 Deterministic Retrieval & Utilization Metrics
All baseline retrieval and scoring works **100% locally in pure Python** with zero external API requirement:
- **Hybrid Scoring:** Combines deterministic BM25 (`k1=1.5, b=0.75`) with character n-gram TF-IDF cosine similarity ($0.6 \cdot \text{BM25}_{\text{norm}} + 0.4 \cdot \text{Cosine}$) across chunks.
- **Chunk Utilization & Dead-Chunk Ratio:**
  $$\text{DeadChunkRatio} = \frac{|\{c \in C : \text{topKHits}(c) = 0\}|}{|C|} \cdot 100$$
- **Coverage Gap Detection:** Any real user log query whose best chunk similarity score is below `minCoverageScore` (`0.38`) enters `COVERAGE_GAPS`, clustering unanswered intents for documentation authors.
- **A/B Chunk Simulator:** Re-chunks the exact corpus under Config A (e.g. `512 tokens / 32 overlap`) vs. Config B (`256 tokens / 64 overlap, header-prefixed`) and computes exact **Recall@3**, **Recall@5**, and **MRR (Mean Reciprocal Rank)** over labeled expected answers.

### 3.2 Cross-Document Contradiction Detection
- Splits documents into sentences/clauses carrying numeric constraints (`days`, `hours`, `%`, `EUR/USD`, version years) or polarity modals (`must`, `required`, `prohibited`, `not allowed`, `deprecated`).
- Pairs clauses sharing topic/entity terms (`>= 2` shared domain nouns) across distinct documents (`docA != docB`) and flags:
  - **`NUMERIC_CONFLICT`:** Different numbers on the same metric (`14 days` vs `30 days`).
  - **`POLARITY_CONFLICT`:** Affirmative vs. negative modal (`allowed` vs `not permitted`).
  - **`STALE_DATE_SUPERSESSION`:** Document dated older year conflicting with newer policy.
- Optional Gemini/LLM Semantic Judge refines severity and proposes a reconciled policy paragraph anchored strictly in verbatim excerpts from both documents.

### 3.3 Security & Validation Guardrails
- Corpus upload capped at `4 MB` total / `60` files (`MD/TXT/JSON/CSV`), text per doc capped at `25,000` chars.
- Path traversal sanitization (`Path.resolve()` boundary check) and symlink containment in CLI directory scanning.
- Supabase rate limiting (`ragdoctor_rate_limits`: 5 LLM contradiction refinement calls per 2 minutes, 25/day per hashed IP, 120/day global cap) with instant deterministic detection fallback.
- Anti-SSRF protection on outbound n8n re-index webhook trigger: HTTPS-only scheme check, DNS resolution validation blocking loopback, RFC1918 private networks, link-local / metadata (`169.254.0.0/16`), multicast, and reserved ranges, `follow_redirects=False`, and optional HMAC-SHA256 payload signing (`X-RagDoctor-Signature`).

### 3.4 Edge Cases & Failure-Mode Matrix
- **Empty or single-document corpora:** Returns `0` cross-document contradictions without error; `DeadChunkRatio` safely evaluates to `0.0` when total chunks `|C| == 0`; `Recall@K` and `MRR` evaluate over labeled queries only and return `0.0` when none exist.
- **Same-document and unit-mismatch suppression:** Clauses from the same document (`docA == docB`) never self-contradict. Numeric comparisons enforce unit compatibility (`days`, `hours`, `EUR/USD`, `%`, `GB/MB`, `version`) so `30 days` never collides with `30%`, and equal normalized values (`EUR 1,200` vs `1200 EUR`) are ignored.
- **Supersession and changelog awareness:** Explicit historical notes (`"previously 14 days"`, `"deprecated in 2024"`) are downgraded or tagged as `STALE_DATE_SUPERSESSION` rather than ambiguous live conflicts when document year metadata differs.
- **Encoding & malformed input resilience:** Handles UTF-8 BOM, fallback Latin-1 decoding, empty/whitespace documents, and malformed CSV/JSON query log rows with structured validation errors (`422` in FastAPI, clear exit status in CLI).
- **LLM unavailability or malformed output:** Missing `GEMINI_API_KEY`, rate-limit exhaustion, upstream timeouts, or invalid Pydantic JSON responses from Gemini automatically fall back to deterministic verbatim reconciliation without failing the audit request.

## 4. Core Workflows, Human Gates and Visual Identity

### 4.1 Differentiated Visual Identity (Anti-Template Rule)
- **Design Genre & Palette:** *Diagnostic Telemetry Lab* with clean Dark/Neutral Split or Crisp Clinical Paper (`#F7F9FB`) + Diagnostic Coral (`#E11D48` for Contradictions), Recall Emerald (`#059669`), Slate Charcoal (`#0F172A`), and `JetBrains Mono` (`tabular-nums`) for Recall@K, MRR, and chunk heatmaps.
- **Distinct Home (`/`) Architecture:** Avoids a generic KPI-card-plus-table layout. Opens with a **RAG Health Score (`0..100`) Diagnostic Header + Chunk Utilization Grid (visual block map showing Hot vs. Cold/Dead chunks)** directly beside the **Side-by-Side Conflict Diff Viewer** (`Doc A 2024` vs `Doc B 2026`).
- Secondary views: **Coverage Gaps & Query Tester**, **A/B Chunking Simulator**, and **Human Patch Gate & Re-Index Export**.

## 5. UX, Accessibility and Persistence

- **Language:** Clean English-only UI and CLI (`EN`).
- **Two Real Execution Surfaces:**
  1. **Python CLI (`python -m ragdoctor scan ./sample_kb --queries ./sample_queries.json`)** rendering `Rich` colored terminal tables and JSON/HTML diagnostics.
  2. **Vercel Live Web Studio** powered by FastAPI (`/api/index.py`) + Supabase Postgres (`ragdoctor_*` isolated tables in `testeazycode` org).
- **Responsive & WCAG 2.1 AA:** Verified across `320px` to `1920px` (`0` overflow, `white-space: nowrap; flex-shrink: 0` on controls) + `accesslumens` (`0` Critical/Serious issues).
- **Portfolio Integration:** Real CLI terminal capture + live web UI screenshots + animated demo GIF (`docs/images/ragdoctor_demo.gif`), synced via `mtlg-portfolio-sync` and `B:\workgit\broadcast_x.js`.

## 6. Directory Structure

```text
B:\workgit\ragdoctor\
├── api/
│   └── index.py                             # Vercel FastAPI entrypoint
├── ragdoctor/
│   ├── __init__.py
│   ├── cli.py                               # Rich CLI (`scan`, `ab-test`, `export-patch`)
│   ├── server.py                            # FastAPI routes (/api/health, /api/audit, /api/ab-simulate, /api/patch/approve)
│   ├── retriever.py                         # Deterministic BM25 + TF-IDF cosine & Recall@K / MRR engine
│   ├── contradictions.py                    # Cross-doc numeric, polarity & stale-year conflict detector
│   ├── chunker.py                           # Token/heading-aware A/B chunking engine
│   ├── ai_judge.py                          # Optional Gemini/BYOK semantic verifier + deterministic fallback
│   ├── storage.py                           # Supabase PostgREST (`ragdoctor_*`) + local store
│   └── sample_corpus/                       # Realistic 14-doc SaaS/HR/Support KB with planted conflicts + 40 queries
├── public/                                  # Diagnostic Web Studio frontend
├── tests/                                   # pytest suites for BM25/MRR, conflict detector, path traversal & API
├── docs/
│   ├── ARCHITECTURE.md
│   ├── EVALUATION_MATH.md
│   ├── supabase_schema.sql
│   └── images/
├── pyproject.toml
├── requirements.txt
├── vercel.json
├── .env.example
├── LICENSE
├── README.md
└── MASTER_PLAN.md
```

## 7. Implementation and Verification Roadmap

1. **Phase 1: Pure Python Retrieval, Conflict Detector & A/B Simulator (`ragdoctor/`, `tests/`)**
   - Build deterministic chunker, BM25/TF-IDF index, Recall@K/MRR evaluator, cross-document conflict detector, and full `pytest` unit coverage (`python -m venv .venv`).
2. **Phase 2: Rich CLI, FastAPI Backend & Supabase Persistence**
   - Implement `ragdoctor` CLI commands, FastAPI endpoints, optional AI contradiction synthesizer with rate limiting, anti-SSRF re-index webhook, and `ragdoctor_*` Supabase schema.
3. **Phase 3: Diagnostic Web UI (`public/`)**
   - Build Chunk Utilization Heatmap, Side-by-Side Conflict Diff viewer, Query Coverage tester, A/B Chunk Comparator chart, and Human Patch Approval gate.
4. **Phase 4: Live Vercel & CLI Verification, Media & Portfolio Sync**
   - Run `pytest`, capture real CLI Rich terminal output + deploy live to Vercel, run Playwright 6-viewport responsive check + `accesslumens`, create logo/screenshots/demo GIF (`docs/images/ragdoctor_demo.gif`), sync `mtlg-site` + `mtlglabs-space`, and broadcast via `B:\workgit\broadcast_x.js`.
