"""Token-budget and Markdown-heading-aware chunking engine."""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path

from ragdoctor.models import ChunkConfig, CorpusDocument, DocumentChunk, QueryLogEntry
from ragdoctor.security import decode_text_bytes, resolve_safe_corpus_files

YEAR_PATTERN = re.compile(r"\b(20[1-3][0-9])\b")
HEADING_PATTERN = re.compile(r"^\s{0,3}(#{1,4})\s+(.+?)\s*$")
WORD_PATTERN = re.compile(r"\S+")


def infer_document_year(filename: str, content: str) -> int | None:
    """Infer effective policy year from frontmatter, title, or filename."""
    header_window = "\n".join(content.splitlines()[:12])
    frontmatter_match = re.search(
        r"(?:effective|updated|year|date)\s*[:=]\s*['\"]?(20[1-3][0-9])",
        header_window,
        re.IGNORECASE,
    )
    if frontmatter_match:
        return int(frontmatter_match.group(1))
    name_match = YEAR_PATTERN.search(filename)
    if name_match:
        return int(name_match.group(1))
    title_match = YEAR_PATTERN.search(header_window)
    if title_match:
        return int(title_match.group(1))
    return None


def estimate_tokens(text: str) -> int:
    """Estimate token count deterministically without heavyweight tokenizer models."""
    words = WORD_PATTERN.findall(text)
    if not words:
        return 0
    # Average English technical prose is ~1.3 subword tokens per whitespace word.
    return max(1, round(len(words) * 1.25))


def _split_into_sections(content: str, default_heading: str) -> list[tuple[str, int, list[str]]]:
    """Group lines into (section_heading, start_line, lines) preserving Markdown headings."""
    lines = content.splitlines()
    if not lines:
        return []

    sections: list[tuple[str, int, list[str]]] = []
    current_heading = default_heading
    current_start = 1
    current_lines: list[str] = []

    for idx, line in enumerate(lines, start=1):
        heading_match = HEADING_PATTERN.match(line)
        if heading_match:
            if any(item.strip() for item in current_lines):
                sections.append((current_heading, current_start, current_lines))
            current_heading = heading_match.group(2).strip()
            current_start = idx
            current_lines = [line]
        else:
            current_lines.append(line)

    if any(item.strip() for item in current_lines):
        sections.append((current_heading, current_start, current_lines))
    return sections


def _normalize_structured_content(doc: CorpusDocument) -> str:
    """Convert JSON or CSV documents into readable line-preserving text when needed."""
    ext = Path(doc.filename).suffix.lower()
    raw = doc.content.strip()
    if not raw:
        return ""
    if ext == ".json":
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                lines = [f"{k}: {v}" for k, v in parsed.items()]
                return "\n".join(lines)
            if isinstance(parsed, list):
                lines = [
                    json.dumps(item, ensure_ascii=True) if isinstance(item, (dict, list)) else str(item)
                    for item in parsed
                ]
                return "\n".join(lines)
        except json.JSONDecodeError:
            return doc.content
    if ext == ".csv":
        try:
            reader = csv.reader(io.StringIO(raw))
            rows = [" | ".join(cell.strip() for cell in row) for row in reader if any(cell.strip() for cell in row)]
            if rows:
                return "\n".join(rows)
        except csv.Error:
            return doc.content
    return doc.content


def _strip_frontmatter(content: str) -> str:
    """Remove leading YAML frontmatter block while keeping body line alignment."""
    lines = content.splitlines()
    if lines and lines[0].strip() == "---":
        for idx in range(1, min(len(lines), 20)):
            if lines[idx].strip() == "---":
                return "\n".join([""] * (idx + 1) + lines[idx + 1 :])
    return content


def chunk_document(doc: CorpusDocument, config: ChunkConfig) -> list[DocumentChunk]:
    """Split a document into overlapping line-indexed chunks under ChunkConfig."""
    normalized = _normalize_structured_content(doc)
    if not normalized.strip():
        return []

    doc_year = doc.year if doc.year is not None else infer_document_year(doc.filename, normalized)
    body = _strip_frontmatter(normalized)
    if not body.strip():
        return []

    # Heading-aware mode splits cleanly per section; plain fixed-window mode packs across sections.
    if config.header_prefixed:
        sections = _split_into_sections(body, default_heading=doc.filename)
    else:
        lines = body.splitlines()
        first_non_empty = next(
            (i + 1 for i, ln in enumerate(lines) if ln.strip()),
            1,
        )
        sections = [(doc.filename, first_non_empty, lines[first_non_empty - 1 :])]
    if not sections:
        return []

    chunks: list[DocumentChunk] = []
    # Convert token budgets back to approximate word counts for deterministic slicing.
    max_words = max(16, int(config.chunk_tokens / 1.25))
    overlap_words = min(max_words - 4, max(0, int(config.overlap_tokens / 1.25)))

    chunk_index = 0
    for heading, _sec_start, sec_lines in sections:
        line_records: list[tuple[int, list[str]]] = []
        for offset, line in enumerate(sec_lines):
            words = WORD_PATTERN.findall(line)
            if words:
                line_records.append((_sec_start + offset, words))

        if not line_records:
            continue

        # Flatten words while tracking their original 1-based line number.
        word_stream: list[tuple[int, str]] = []
        for line_no, words in line_records:
            for w in words:
                word_stream.append((line_no, w))

        cursor = 0
        total_words = len(word_stream)
        while cursor < total_words:
            end_cursor = min(total_words, cursor + max_words)
            window = word_stream[cursor:end_cursor]
            if not window:
                break

            start_line = window[0][0]
            end_line = window[-1][0]

            # Reconstruct line breaks cleanly within the window.
            lines_map: dict[int, list[str]] = {}
            for line_no, w in window:
                lines_map.setdefault(line_no, []).append(w)
            body_text = "\n".join(" ".join(lines_map[ln]) for ln in sorted(lines_map))

            if config.header_prefixed and not body_text.lstrip().startswith("#"):
                chunk_text = f"[{doc.doc_id} | {heading}]\n{body_text}"
            else:
                chunk_text = body_text

            chunk_index += 1
            chunks.append(
                DocumentChunk(
                    chunk_id=f"{doc.doc_id}::c{chunk_index:03d}",
                    doc_id=doc.doc_id,
                    filename=doc.filename,
                    section_heading=heading,
                    text=chunk_text,
                    token_count=estimate_tokens(chunk_text),
                    start_line=start_line,
                    end_line=end_line,
                    year=doc_year,
                )
            )

            if end_cursor >= total_words:
                break
            next_cursor = end_cursor - overlap_words
            if next_cursor <= cursor:
                next_cursor = end_cursor
            cursor = next_cursor

    return chunks


def chunk_corpus(documents: list[CorpusDocument], config: ChunkConfig) -> list[DocumentChunk]:
    """Chunk an entire corpus deterministically."""
    all_chunks: list[DocumentChunk] = []
    for doc in documents:
        all_chunks.extend(chunk_document(doc, config))
    return all_chunks


def load_corpus_from_directory(corpus_dir: Path) -> list[CorpusDocument]:
    """Load and validate corpus files from a local directory."""
    files = resolve_safe_corpus_files(corpus_dir)
    resolved_root = corpus_dir.resolve()
    documents: list[CorpusDocument] = []
    for path in files:
        rel_name = path.relative_to(resolved_root).as_posix()
        content = decode_text_bytes(path.read_bytes())
        year = infer_document_year(rel_name, content)
        documents.append(
            CorpusDocument(
                doc_id=rel_name,
                filename=rel_name,
                content=content[:25_000],
                year=year,
            )
        )
    return documents


def parse_queries_bytes(raw: bytes, filename: str) -> list[QueryLogEntry]:
    """Parse JSON or CSV query log uploads into validated QueryLogEntry items."""
    text = decode_text_bytes(raw).strip()
    if not text:
        return []

    ext = Path(filename).suffix.lower()
    entries: list[QueryLogEntry] = []

    if ext == ".csv":
        reader = csv.DictReader(io.StringIO(text))
        for idx, row in enumerate(reader, start=1):
            query_text = (row.get("query") or row.get("question") or row.get("text") or "").strip()
            if not query_text:
                continue
            expected_doc = (row.get("expected_doc") or row.get("target_doc") or "").strip() or None
            raw_terms = (row.get("expected_terms") or "").strip()
            terms = [t.strip() for t in raw_terms.split("|") if t.strip()] if raw_terms else []
            freq_raw = (row.get("frequency") or row.get("count") or "1").strip()
            try:
                freq = max(1, int(freq_raw))
            except ValueError:
                freq = 1
            entries.append(
                QueryLogEntry(
                    query_id=(row.get("query_id") or f"q_{idx:03d}").strip(),
                    query=query_text,
                    expected_doc=expected_doc,
                    expected_terms=terms,
                    frequency=freq,
                )
            )
        return entries

    # Default to JSON parsing
    parsed = json.loads(text)
    if isinstance(parsed, dict) and "queries" in parsed:
        parsed = parsed["queries"]
    if not isinstance(parsed, list):
        raise ValueError("Query log JSON must be a list of query objects.")  # noqa: TRY004

    for idx, item in enumerate(parsed, start=1):
        if isinstance(item, str):
            cleaned = item.strip()
            if cleaned:
                entries.append(QueryLogEntry(query_id=f"q_{idx:03d}", query=cleaned))
        elif isinstance(item, dict):
            query_text = str(item.get("query") or item.get("question") or "").strip()
            if not query_text:
                continue
            entries.append(
                QueryLogEntry(
                    query_id=str(item.get("query_id") or f"q_{idx:03d}"),
                    query=query_text,
                    expected_doc=item.get("expected_doc"),
                    expected_terms=list(item.get("expected_terms") or []),
                    frequency=max(1, int(item.get("frequency") or 1)),
                )
            )
    return entries
