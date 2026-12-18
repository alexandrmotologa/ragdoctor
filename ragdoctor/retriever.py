"""Deterministic BM25 + character n-gram TF-IDF cosine retrieval & A/B evaluator."""

from __future__ import annotations

import math
import re
from collections import Counter

from ragdoctor.chunker import chunk_corpus
from ragdoctor.models import (
    ABComparisonResult,
    ABStrategyMetrics,
    ChunkConfig,
    CorpusDocument,
    CoverageGap,
    DocumentChunk,
    QueryLogEntry,
    RetrievalHit,
)

TOKEN_RE = re.compile(r"[a-z0-9]{2,}")

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "have", "has", "had", "not", "but", "can", "will", "what", "when", "where",
    "how", "why", "who", "which", "your", "our", "you", "all", "any", "into",
    "about", "does", "did", "use", "using", "used", "onto", "per",
}

INTENT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "Billing & Refunds": ("refund", "return", "invoice", "charge", "billing", "eur", "usd", "cap", "reimburse", "expense"),
    "Security & Auth": ("sso", "saml", "mfa", "2fa", "token", "oauth", "password", "ip", "allowlist", "tls", "encryption", "audit"),
    "API & Rate Limits": ("api", "rate", "limit", "429", "webhook", "retry", "timeout", "sdk", "endpoint", "pagination"),
    "Onboarding & Access": ("onboard", "seat", "role", "rbac", "admin", "invite", "workspace", "trial", "provision"),
    "SLA & Retention": ("sla", "uptime", "backup", "retention", "gdpr", "delete", "export", "archive", "restore"),
}


def tokenize(text: str) -> list[str]:
    """Lowercase alphanumeric tokens excluding common English stopwords."""
    return [t for t in TOKEN_RE.findall(text.lower()) if t not in STOPWORDS]


def char_ngrams(text: str, ns: tuple[int, ...] = (3, 4)) -> list[str]:
    """Generate normalized character n-grams for morphological similarity."""
    cleaned = re.sub(r"\s+", " ", text.lower().strip())
    if len(cleaned) < 3:
        return [cleaned] if cleaned else []
    grams: list[str] = []
    for n in ns:
        if len(cleaned) < n:
            continue
        for i in range(len(cleaned) - n + 1):
            gram = cleaned[i : i + n]
            if not gram.isspace():
                grams.append(gram)
    return grams


def infer_intent_cluster(query_text: str) -> str:
    """Group unanswered queries into readable operational topic clusters."""
    lower = query_text.lower()
    best_cluster = "General Troubleshooting"
    best_hits = 0
    for cluster, keywords in INTENT_KEYWORDS.items():
        hits = sum(1 for kw in keywords if kw in lower)
        if hits > best_hits:
            best_hits = hits
            best_cluster = cluster
    return best_cluster


class HybridIndex:
    """In-memory deterministic BM25 (k1=1.5, b=0.75) + char n-gram TF-IDF cosine index."""

    def __init__(self, chunks: list[DocumentChunk], k1: float = 1.5, b: float = 0.75) -> None:
        self.chunks = chunks
        self.k1 = k1
        self.b = b
        self.n_docs = len(chunks)

        self.doc_tokens: list[list[str]] = [tokenize(c.text) for c in chunks]
        self.doc_tf: list[Counter[str]] = [Counter(toks) for toks in self.doc_tokens]
        self.doc_lens: list[int] = [len(toks) for toks in self.doc_tokens]
        self.avgdl = (sum(self.doc_lens) / self.n_docs) if self.n_docs else 0.0

        df: Counter[str] = Counter()
        for tf in self.doc_tf:
            for term in tf:
                df[term] += 1

        self.idf: dict[str, float] = {
            term: math.log((self.n_docs - freq + 0.5) / (freq + 0.5) + 1.0)
            for term, freq in df.items()
        }

        # Character n-gram TF-IDF vectors for cosine similarity.
        ngram_lists = [char_ngrams(c.text) for c in chunks]
        ngram_df: Counter[str] = Counter()
        for grams in ngram_lists:
            for g in set(grams):
                ngram_df[g] += 1

        self.ngram_idf: dict[str, float] = {
            g: math.log((self.n_docs + 1.0) / (freq + 1.0)) + 1.0
            for g, freq in ngram_df.items()
        }
        self.doc_ngram_vecs: list[dict[str, float]] = []
        self.doc_ngram_norms: list[float] = []

        for grams in ngram_lists:
            counts = Counter(grams)
            vec: dict[str, float] = {}
            sq_sum = 0.0
            for g, cnt in counts.items():
                weight = (1.0 + math.log(cnt)) * self.ngram_idf.get(g, 1.0)
                vec[g] = weight
                sq_sum += weight * weight
            self.doc_ngram_vecs.append(vec)
            self.doc_ngram_norms.append(math.sqrt(sq_sum) if sq_sum > 0.0 else 0.0)

    def _bm25_scores(self, query_tokens: list[str]) -> list[float]:
        if not self.n_docs or not query_tokens:
            return [0.0] * self.n_docs
        scores = [0.0] * self.n_docs
        avgdl = self.avgdl if self.avgdl > 0 else 1.0
        for idx in range(self.n_docs):
            tf = self.doc_tf[idx]
            dl = self.doc_lens[idx]
            total = 0.0
            for term in query_tokens:
                freq = tf.get(term, 0)
                if freq == 0:
                    continue
                idf = self.idf.get(term, 0.0)
                denom = freq + self.k1 * (1.0 - self.b + self.b * (dl / avgdl))
                total += idf * (freq * (self.k1 + 1.0)) / denom
            scores[idx] = total
        return scores

    def _cosine_scores(self, query_text: str) -> list[float]:
        if not self.n_docs:
            return []
        q_grams = Counter(char_ngrams(query_text))
        if not q_grams:
            return [0.0] * self.n_docs

        q_vec: dict[str, float] = {}
        q_sq = 0.0
        for g, cnt in q_grams.items():
            idf = self.ngram_idf.get(g)
            if idf is None:
                continue
            w = (1.0 + math.log(cnt)) * idf
            q_vec[g] = w
            q_sq += w * w
        q_norm = math.sqrt(q_sq)
        if q_norm == 0.0:
            return [0.0] * self.n_docs

        scores: list[float] = []
        for idx in range(self.n_docs):
            d_norm = self.doc_ngram_norms[idx]
            if d_norm == 0.0:
                scores.append(0.0)
                continue
            d_vec = self.doc_ngram_vecs[idx]
            dot = sum(w * d_vec.get(g, 0.0) for g, w in q_vec.items())
            scores.append(max(0.0, min(1.0, dot / (q_norm * d_norm))))
        return scores

    def search(self, query_text: str, top_k: int = 5) -> list[RetrievalHit]:
        """Rank all chunks using 0.6 * BM25_norm + 0.4 * Cosine."""
        if not self.n_docs or not query_text.strip():
            return []

        q_tokens = tokenize(query_text)
        raw_bm25 = self._bm25_scores(q_tokens)
        max_bm25 = max(raw_bm25) if raw_bm25 else 0.0
        cosines = self._cosine_scores(query_text)

        scored: list[tuple[int, float, float, float]] = []
        unique_q = set(q_tokens)
        q_len = max(1, len(unique_q))
        for idx in range(self.n_docs):
            raw = raw_bm25[idx]
            if raw > 0.0:
                matched = sum(1 for t in unique_q if self.doc_tf[idx].get(t, 0) > 0)
                coverage = matched / q_len
                bm25_sat = raw / (raw + 2.5)
                bm25_norm = min(1.0, bm25_sat * (0.35 + 0.65 * coverage))
            else:
                bm25_norm = 0.0
            cos_val = cosines[idx]
            hybrid = (0.6 * bm25_norm + 0.4 * cos_val) if max_bm25 > 0.0 else (0.4 * cos_val)
            scored.append((idx, round(hybrid, 4), round(bm25_norm, 4), round(cos_val, 4)))

        scored.sort(key=lambda item: item[1], reverse=True)
        hits: list[RetrievalHit] = []
        for idx, score, bm25_norm, cos_val in scored[:top_k]:
            chunk = self.chunks[idx]
            snippet = " ".join(chunk.text.splitlines())[:240]
            hits.append(
                RetrievalHit(
                    chunk_id=chunk.chunk_id,
                    doc_id=chunk.doc_id,
                    section_heading=chunk.section_heading,
                    start_line=chunk.start_line,
                    end_line=chunk.end_line,
                    score=score,
                    bm25_norm=bm25_norm,
                    cosine_score=cos_val,
                    snippet=snippet,
                )
            )
        return hits


def _is_relevant_hit(hit: RetrievalHit, chunk_map: dict[str, DocumentChunk], entry: QueryLogEntry) -> bool:
    if entry.expected_doc and hit.doc_id != entry.expected_doc:
        return False
    if entry.expected_terms:
        chunk_text = chunk_map[hit.chunk_id].text.lower()
        return all(term.lower() in chunk_text for term in entry.expected_terms)
    return bool(entry.expected_doc)


def evaluate_corpus_utilization(
    chunks: list[DocumentChunk],
    queries: list[QueryLogEntry],
    top_k: int = 5,
    min_coverage_score: float = 0.38,
) -> tuple[list[DocumentChunk], list[CoverageGap], dict[str, float]]:
    """Simulate production queries against chunks, updating hit counts and metrics."""
    updated_chunks = [c.model_copy(deep=True) for c in chunks]
    for c in updated_chunks:
        c.hit_count = 0
        c.avg_score = 0.0
        c.status = "DEAD"

    if not updated_chunks:
        return updated_chunks, [], {
            "dead_chunk_count": 0,
            "dead_chunk_ratio": 0.0,
            "coverage_gap_ratio": 0.0,
            "recall_at_3": 0.0,
            "recall_at_5": 0.0,
            "mrr": 0.0,
            "avg_top_score": 0.0,
            "labeled_query_count": 0,
        }

    index = HybridIndex(updated_chunks)
    chunk_map = {c.chunk_id: c for c in updated_chunks}
    score_totals: dict[str, float] = {c.chunk_id: 0.0 for c in updated_chunks}

    gaps: list[CoverageGap] = []
    recall_3_hits = 0
    recall_5_hits = 0
    mrr_sum = 0.0
    labeled_count = 0
    top_scores: list[float] = []

    eval_k = max(top_k, 5)
    for entry in queries:
        hits = index.search(entry.query, top_k=eval_k)
        best_hit = hits[0] if hits else None
        best_score = best_hit.score if best_hit else 0.0
        top_scores.append(best_score)

        # Record chunk hits within operational top_k above relevance floor.
        hit_floor = max(0.24, min_coverage_score * 0.65)
        for hit in hits[:top_k]:
            if hit.score >= hit_floor:
                chunk_map[hit.chunk_id].hit_count += entry.frequency
                score_totals[hit.chunk_id] += hit.score * entry.frequency

        if best_score < min_coverage_score:
            gaps.append(
                CoverageGap(
                    query_id=entry.query_id,
                    query=entry.query,
                    best_score=round(best_score, 4),
                    best_doc=best_hit.doc_id if best_hit else None,
                    best_chunk_id=best_hit.chunk_id if best_hit else None,
                    intent_cluster=infer_intent_cluster(entry.query),
                    frequency=entry.frequency,
                )
            )

        if entry.expected_doc or entry.expected_terms:
            labeled_count += 1
            first_rank: int | None = None
            for rank_idx, hit in enumerate(hits[:5], start=1):
                if _is_relevant_hit(hit, chunk_map, entry):
                    first_rank = rank_idx
                    break
            if first_rank is not None:
                if first_rank <= 3:
                    recall_3_hits += 1
                if first_rank <= 5:
                    recall_5_hits += 1
                mrr_sum += 1.0 / first_rank

    max_hits = max((c.hit_count for c in updated_chunks), default=0)
    warm_threshold = max(1, math.ceil(max_hits * 0.25)) if max_hits > 0 else 1

    dead_count = 0
    for chunk in updated_chunks:
        if chunk.hit_count == 0:
            chunk.status = "DEAD"
            chunk.avg_score = 0.0
            dead_count += 1
        else:
            chunk.avg_score = round(score_totals[chunk.chunk_id] / chunk.hit_count, 4)
            chunk.status = "HOT" if chunk.hit_count >= warm_threshold and chunk.hit_count >= 2 else "WARM"

    total_chunks = len(updated_chunks)
    dead_ratio = round((dead_count / total_chunks) * 100.0, 2) if total_chunks else 0.0
    gap_ratio = round((len(gaps) / len(queries)) * 100.0, 2) if queries else 0.0
    recall_at_3 = round((recall_3_hits / labeled_count) * 100.0, 2) if labeled_count else 0.0
    recall_at_5 = round((recall_5_hits / labeled_count) * 100.0, 2) if labeled_count else 0.0
    mrr = round(mrr_sum / labeled_count, 4) if labeled_count else 0.0
    avg_top = round(sum(top_scores) / len(top_scores), 4) if top_scores else 0.0

    return updated_chunks, gaps, {
        "dead_chunk_count": dead_count,
        "dead_chunk_ratio": dead_ratio,
        "coverage_gap_ratio": gap_ratio,
        "recall_at_3": recall_at_3,
        "recall_at_5": recall_at_5,
        "mrr": mrr,
        "avg_top_score": avg_top,
        "labeled_query_count": labeled_count,
    }


def run_ab_simulation(
    documents: list[CorpusDocument],
    queries: list[QueryLogEntry],
    config_a: ChunkConfig,
    config_b: ChunkConfig,
    top_k: int = 5,
    min_coverage_score: float = 0.38,
) -> ABComparisonResult:
    """Compare two chunking configurations over the exact same corpus and query log."""

    def _eval_config(cfg: ChunkConfig) -> ABStrategyMetrics:
        chunks = chunk_corpus(documents, cfg)
        evaluated, _gaps, metrics = evaluate_corpus_utilization(
            chunks, queries, top_k=top_k, min_coverage_score=min_coverage_score
        )
        return ABStrategyMetrics(
            config=cfg,
            chunk_count=len(evaluated),
            dead_chunk_count=int(metrics["dead_chunk_count"]),
            dead_chunk_ratio=float(metrics["dead_chunk_ratio"]),
            recall_at_3=float(metrics["recall_at_3"]),
            recall_at_5=float(metrics["recall_at_5"]),
            mrr=float(metrics["mrr"]),
            avg_top_score=float(metrics["avg_top_score"]),
        )

    strat_a = _eval_config(config_a)
    strat_b = _eval_config(config_b)

    r5_delta = round(strat_b.recall_at_5 - strat_a.recall_at_5, 2)
    mrr_delta = round(strat_b.mrr - strat_a.mrr, 4)
    dead_delta = round(strat_b.dead_chunk_ratio - strat_a.dead_chunk_ratio, 2)

    score_b = (r5_delta * 1.5) + (mrr_delta * 40.0) - (dead_delta * 0.4)
    if score_b > 1.5:
        rec = "B"
        rationale = (
            f"{config_b.name} improves Recall@5 by {r5_delta:+.1f} pts and MRR by {mrr_delta:+.3f}."
        )
    elif score_b < -1.5:
        rec = "A"
        rationale = (
            f"{config_a.name} retains higher retrieval efficiency with Recall@5 delta {r5_delta:+.1f} pts."
        )
    else:
        rec = "TIE"
        rationale = "Both chunking configurations achieve comparable Recall@5 and MRR on this corpus."

    return ABComparisonResult(
        strategy_a=strat_a,
        strategy_b=strat_b,
        recall_at_5_delta=r5_delta,
        mrr_delta=mrr_delta,
        dead_chunk_ratio_delta=dead_delta,
        recommended=rec,
        rationale=rationale,
    )
