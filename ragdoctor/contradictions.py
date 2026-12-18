"""Cross-document numeric, polarity, and stale-year contradiction detector."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from ragdoctor.chunker import infer_document_year
from ragdoctor.models import ConflictType, ContradictionFinding, CorpusDocument, Severity

# Unit-aware numeric patterns so days never collide with percentages or currency.
NUMERIC_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("days", re.compile(r"\b(\d+(?:[.,]\d+)?)\s*(?:-|\s)?(?:calendar\s+|business\s+)?days?\b", re.IGNORECASE)),
    ("hours", re.compile(r"\b(\d+(?:[.,]\d+)?)\s*(?:-|\s)?hours?\b", re.IGNORECASE)),
    ("minutes", re.compile(r"\b(\d+(?:[.,]\d+)?)\s*(?:-|\s)?minutes?\b", re.IGNORECASE)),
    ("percent", re.compile(r"\b(\d+(?:[.,]\d+)?)\s*%", re.IGNORECASE)),
    ("eur", re.compile(r"(?:\bEUR\s*(\d+(?:,\d{3})*(?:\.\d+)?)|(\d+(?:,\d{3})*(?:\.\d+)?)\s*EUR\b)", re.IGNORECASE)),
    ("usd", re.compile(r"(?:\bUSD\s*(\d+(?:,\d{3})*(?:\.\d+)?)|\$(\d+(?:,\d{3})*(?:\.\d+)?)|(\d+(?:,\d{3})*(?:\.\d+)?)\s*USD\b)", re.IGNORECASE)),
    ("gb", re.compile(r"\b(\d+(?:[.,]\d+)?)\s*GB\b", re.IGNORECASE)),
    ("mb", re.compile(r"\b(\d+(?:[.,]\d+)?)\s*MB\b", re.IGNORECASE)),
    ("req_per_min", re.compile(r"\b(\d+(?:,\d{3})*)\s*(?:requests?/min|rpm|req/min)\b", re.IGNORECASE)),
]

AFFIRMATIVE_RE = re.compile(
    r"\b(must|required|mandatory|allowed|permitted|supported|enabled|included|always)\b",
    re.IGNORECASE,
)
NEGATIVE_RE = re.compile(
    r"\b(never|prohibited|not allowed|not permitted|forbidden|unsupported|disabled|excluded|deprecated|no longer)\b",
    re.IGNORECASE,
)
HISTORICAL_MARKER_RE = re.compile(
    r"\b(previously|used to be|formerly|changelog|release notes|prior to 20\d{2})\b",
    re.IGNORECASE,
)

TOPIC_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "have", "has", "had", "not", "but", "can", "will", "all", "any", "into",
    "must", "required", "allowed", "permitted", "never", "prohibited", "only",
    "days", "day", "hours", "hour", "minutes", "eur", "usd", "policy", "document",
    "section", "should", "may", "within", "after", "before", "under", "over",
}

CONTENT_WORD_RE = re.compile(r"[a-z][a-z0-9_-]{2,}")
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")


@dataclass
class _Clause:
    doc_id: str
    line_no: int
    year: int | None
    text: str
    tokens: set[str]
    numbers: dict[str, list[tuple[float, str]]]
    polarity: int  # +1 affirmative, -1 negative, 0 neutral
    polarity_span: str | None = None


def _parse_float(raw: str) -> float | None:
    cleaned = raw.replace(",", "").strip()
    try:
        return float(cleaned)
    except ValueError:
        return None


def _extract_unit_numbers(text: str) -> dict[str, list[tuple[float, str]]]:
    found: dict[str, list[tuple[float, str]]] = {}
    for unit, pattern in NUMERIC_PATTERNS:
        for match in pattern.finditer(text):
            raw_num = next((g for g in match.groups() if g is not None), None)
            if raw_num is None:
                continue
            val = _parse_float(raw_num)
            if val is not None:
                found.setdefault(unit, []).append((val, match.group(0)))
    return found


def _extract_polarity(text: str) -> tuple[int, str | None]:
    neg_match = NEGATIVE_RE.search(text)
    pos_match = AFFIRMATIVE_RE.search(text)
    if neg_match:
        return -1, neg_match.group(0)
    if pos_match:
        return 1, pos_match.group(0)
    return 0, None


def _extract_clauses(doc: CorpusDocument) -> list[_Clause]:
    year = doc.year if doc.year is not None else infer_document_year(doc.filename, doc.content)
    clauses: list[_Clause] = []
    for line_no, raw_line in enumerate(doc.content.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or len(stripped) < 18:
            continue
        for sentence in SENTENCE_SPLIT_RE.split(stripped):
            clean_sent = sentence.lstrip("-* ").strip()
            if len(clean_sent) < 18 or HISTORICAL_MARKER_RE.search(clean_sent):
                continue
            numbers = _extract_unit_numbers(clean_sent)
            polarity, polarity_span = _extract_polarity(clean_sent)
            if not numbers and polarity == 0:
                continue
            tokens = {
                t
                for t in CONTENT_WORD_RE.findall(clean_sent.lower())
                if t not in TOPIC_STOPWORDS and not t.isdigit()
            }
            if len(tokens) < 2:
                continue
            clauses.append(
                _Clause(
                    doc_id=doc.doc_id,
                    line_no=line_no,
                    year=year,
                    text=clean_sent,
                    tokens=tokens,
                    numbers=numbers,
                    polarity=polarity,
                    polarity_span=polarity_span,
                )
            )
    return clauses


def _format_num(val: float) -> str:
    return f"{int(val)}" if val.is_integer() else f"{val:.2f}"


def _build_deterministic_reconciliation(
    c_a: _Clause,
    c_b: _Clause,
    conflict_type: ConflictType,
    detail: str,
) -> str:
    newer, older = (c_b, c_a)
    if (c_a.year or 0) > (c_b.year or 0):
        newer, older = (c_a, c_b)

    if newer.year and older.year and newer.year != older.year:
        return (
            f"Retain the {newer.year} clause from {newer.doc_id} (line {newer.line_no}): "
            f"\"{newer.text}\" and archive or update the {older.year} statement in {older.doc_id} "
            f"(line {older.line_no}). ({detail})"
        )
    return (
        f"Reconcile {c_a.doc_id} (line {c_a.line_no}) and {c_b.doc_id} (line {c_b.line_no}) "
        f"into one canonical policy statement. Keep: \"{newer.text}\" after SME confirmation. ({detail})"
    )


def detect_contradictions(documents: list[CorpusDocument]) -> list[ContradictionFinding]:
    """Detect numeric, polarity, and stale-year conflicts across distinct documents."""
    if len(documents) < 2:
        return []

    clauses_by_doc: list[list[_Clause]] = [_extract_clauses(doc) for doc in documents]
    findings: list[ContradictionFinding] = []
    seen_pairs: set[tuple[str, int, str, int]] = set()

    for i in range(len(clauses_by_doc)):
        for j in range(i + 1, len(clauses_by_doc)):
            for c_a in clauses_by_doc[i]:
                for c_b in clauses_by_doc[j]:
                    if c_a.doc_id == c_b.doc_id:
                        continue
                    shared = sorted(c_a.tokens & c_b.tokens)
                    if len(shared) < 2:
                        continue

                    # Require reasonable lexical overlap relative to clause size to avoid spurious noise.
                    jaccard = len(shared) / max(1, len(c_a.tokens | c_b.tokens))
                    if jaccard < 0.14 and len(shared) < 3:
                        continue

                    pair_key = (c_a.doc_id, c_a.line_no, c_b.doc_id, c_b.line_no)
                    if pair_key in seen_pairs:
                        continue

                    # 1. Check unit-compatible numeric disagreement first.
                    numeric_diff: tuple[str, float, str, float, str] | None = None
                    for unit in set(c_a.numbers) & set(c_b.numbers):
                        items_a = c_a.numbers[unit]
                        items_b = c_b.numbers[unit]
                        vals_a = [v for v, _ in items_a]
                        vals_b = [v for v, _ in items_b]
                        if len(vals_a) == 1 and len(vals_b) == 1 and vals_a[0] != vals_b[0]:
                            numeric_diff = (unit, vals_a[0], items_a[0][1], vals_b[0], items_b[0][1])
                            break
                        if not set(vals_a) & set(vals_b):
                            numeric_diff = (unit, vals_a[0], items_a[0][1], vals_b[0], items_b[0][1])
                            break

                    conflict_type: ConflictType | None = None
                    severity = Severity.MEDIUM
                    detail = ""
                    hl_a: str | None = None
                    hl_b: str | None = None

                    if numeric_diff is not None:
                        unit, v_a, span_a, v_b, span_b = numeric_diff
                        detail = f"{unit}: {_format_num(v_a)} vs {_format_num(v_b)}"
                        hl_a = span_a
                        hl_b = span_b
                        conflict_type = ConflictType.NUMERIC_CONFLICT
                        if c_a.year and c_b.year and c_a.year != c_b.year:
                            severity = Severity.HIGH
                        else:
                            severity = Severity.HIGH if unit in {"days", "eur", "usd", "percent"} else Severity.MEDIUM
                    elif c_a.polarity != 0 and c_b.polarity != 0 and c_a.polarity != c_b.polarity:
                        conflict_type = ConflictType.POLARITY_CONFLICT
                        detail = "affirmative vs negative requirement"
                        hl_a = c_a.polarity_span
                        hl_b = c_b.polarity_span
                        severity = Severity.HIGH if len(shared) >= 3 else Severity.MEDIUM
                    elif (
                        c_a.year
                        and c_b.year
                        and abs(c_a.year - c_b.year) >= 2
                        and len(shared) >= 4
                    ):
                        conflict_type = ConflictType.STALE_DATE_SUPERSESSION
                        detail = f"policy year {c_a.year} vs {c_b.year}"
                        severity = Severity.LOW

                    if conflict_type is None:
                        continue

                    seen_pairs.add(pair_key)
                    digest = hashlib.sha1(
                        f"{c_a.doc_id}:{c_a.line_no}:{c_b.doc_id}:{c_b.line_no}".encode()
                    ).hexdigest()[:10]
                    findings.append(
                        ContradictionFinding(
                            conflict_id=f"cnf_{digest}",
                            conflict_type=conflict_type,
                            severity=severity,
                            topic_terms=shared[:6],
                            doc_a=c_a.doc_id,
                            doc_a_line=c_a.line_no,
                            doc_a_year=c_a.year,
                            doc_a_quote=c_a.text[:280],
                            doc_a_highlight=hl_a,
                            doc_b=c_b.doc_id,
                            doc_b_line=c_b.line_no,
                            doc_b_year=c_b.year,
                            doc_b_quote=c_b.text[:280],
                            doc_b_highlight=hl_b,
                            evidence_summary=f"Shared topics ({', '.join(shared[:4])}): {detail}",
                            reconciled_proposal=_build_deterministic_reconciliation(
                                c_a, c_b, conflict_type, detail
                            ),
                            judge_source="deterministic",
                        )
                    )

    # Suppress redundant STALE_DATE_SUPERSESSION alerts on document pairs with a concrete conflict.
    primary_doc_pairs = {
        tuple(sorted((f.doc_a, f.doc_b)))
        for f in findings
        if f.conflict_type in {ConflictType.NUMERIC_CONFLICT, ConflictType.POLARITY_CONFLICT}
    }
    findings = [
        f
        for f in findings
        if not (
            f.conflict_type == ConflictType.STALE_DATE_SUPERSESSION
            and tuple(sorted((f.doc_a, f.doc_b))) in primary_doc_pairs
        )
    ]

    severity_order = {Severity.HIGH: 0, Severity.MEDIUM: 1, Severity.LOW: 2}
    findings.sort(key=lambda f: (severity_order[f.severity], f.doc_a, f.doc_a_line))
    return findings


def compute_health_score(
    contradictions: list[ContradictionFinding],
    dead_chunk_ratio: float,
    coverage_gap_ratio: float,
) -> float:
    """Compute composite 0..100 RAG Knowledge Health Score."""
    weights = {Severity.HIGH: 10.0, Severity.MEDIUM: 6.0, Severity.LOW: 3.0}
    conflict_penalty = min(40.0, sum(weights[c.severity] for c in contradictions))
    dead_penalty = min(30.0, dead_chunk_ratio * 0.35)
    gap_penalty = min(30.0, coverage_gap_ratio * 0.40)
    raw = 100.0 - conflict_penalty - dead_penalty - gap_penalty
    return round(max(0.0, min(100.0, raw)), 1)
