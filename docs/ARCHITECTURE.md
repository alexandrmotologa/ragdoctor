# ragdoctor Architecture

## Overview

`ragdoctor` audits production knowledge bases before and after vector indexing. It runs in Python 3.12 with two execution surfaces over the same deterministic core:

1. **Rich CLI (`ragdoctor`)**: Scans local Markdown, plain text, JSON, and CSV corpora with path-containment validation, simulates production query logs, runs A/B chunking comparisons, and exports reconciled patches.
2. **FastAPI Web Studio (`api/index.py` + `public/`)**: Serves an interactive diagnostic interface on Vercel backed by Supabase Postgres (`ragdoctor_*` tables with Row Level Security).

## Pipeline Flow

```text
Corpus Docs (MD/TXT/JSON/CSV) + Production Query Logs (JSON/CSV)
  |
  +--> [1] Chunker (token-budget & heading-aware splitting)
  |
  +--> [2] Deterministic Retriever (BM25 k1=1.5, b=0.75 + char n-gram TF-IDF cosine)
  |      |--> Top-K simulation over query logs -> Chunk hit counts & DeadChunkRatio
  |      |--> Queries with max_score < min_coverage_score -> Coverage Gaps
  |
  +--> [3] Contradiction Detector (cross-doc numeric, polarity, stale-year rules)
  |      |--> Optional Gemini Judge (rate-limited, strict Pydantic schema, deterministic fallback)
  |
  +--> [4] A/B Chunk Simulator (Config A vs Config B on Recall@3, Recall@5, MRR)
  |
  +--> [5] Human Patch Approval Gate
         |--> Reconciled document export (Markdown + CI eval JSON)
         |--> Optional anti-SSRF outbound re-index webhook (HTTPS + DNS IP validation + HMAC)
```

## Ecosystem Separation (`B:\workgit`)

`ragdoctor` shares zero runtime responsibility with neighboring repositories:

| Repository | Scope | Runtime |
|---|---|---|
| `parsebench` | Multimodal PDF and OCR table extraction benchmarks | Python |
| `chunkcraft` | Ingestion-time text splitter and embedding benchmark on single files | TypeScript / React |
| `hnswprobe` | Vector index tombstone bloat and HNSW recall profiler | Go |
| `embdb` / `embshift` | Embedded hybrid vector database and shadow re-embedding migrator | Go |
| `searchcraft` | Single-binary hybrid search engine and command palette widget | Go |
| `multihop` | SQLite property-graph multi-hop GraphRAG retrieval engine | Go |
| `needlescope` | Context-window attention degradation profiler and proxy | Go |
| `ragfuzz` | Adversarial fuzzer for live RAG HTTP endpoints | Go |
| `docudrift` | AST code-diffing engine for API and README drift | TypeScript |
| `reconcileai` | Three-way Accounts Payable invoice, PO, and receipt matcher | Go |
| `ragdoctor` | Post-deployment knowledge base contradiction, dead-chunk, and A/B re-chunk auditor | Python 3.12 / FastAPI |

## Security Boundaries

- **Upload Limits**: Web audits cap uploads at 4 MB total, 60 files, and 25,000 characters per document.
- **Path Containment**: CLI directory scans resolve every candidate file with `Path.resolve()` and reject files outside the target corpus root.
- **Rate Limiting**: Optional LLM reconciliation calls enforce sliding limits (`5` calls per 2 minutes, `25/day` per salted IP hash, `120/day` global cap) with immediate deterministic fallback.
- **Anti-SSRF Webhook**: Outbound re-index triggers accept `https://` targets only, resolve hostnames prior to connection, reject private/loopback/link-local/reserved IPs, disable HTTP redirects, and sign payloads with `HMAC-SHA256` when configured.
