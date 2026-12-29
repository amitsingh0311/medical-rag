"""Bounded local passage construction for the document worker."""

import re
from collections.abc import Iterator
from itertools import groupby

from app.documents.processing import DocumentChunkData, DocumentProcessingError, TextBlock

CHILD_LIMIT = 800
OVERLAP = 80
MAX_CHUNKS_PER_VERSION = 10_000


def token_cost(text: str) -> int:
    """Estimate subword cost locally, charging punctuation and long UTF-8 words."""
    return sum((len(m[0].encode("utf8")) + 3) // 4 for m in re.finditer(r"\w+|[^\w\s]", text))


def text_quality(text: str) -> int:
    """Character integrity percentage, not semantic or OCR accuracy."""
    if not text.strip():
        return 0
    damaged = sum(c == "\ufffd" or (not c.isprintable() and not c.isspace()) for c in text)
    return int(100 * (len(text) - damaged) / len(text))


def _units(block: TextBlock, limit: int) -> Iterator[tuple[str, int]]:
    """Prefer complete sentences. Fall back to words for overlong sentences."""
    sentence: list[tuple[str, int]] = []
    size = 0
    long = False
    for match in re.finditer(r"\S+", block.text):
        word = match[0]
        cost = token_cost(word)
        if cost > limit:
            raise DocumentProcessingError("oversized_text_unit")
        size += cost
        if size > limit and not long:
            yield from sentence
            sentence.clear()
            long = True
        if long:
            yield word, cost
        else:
            sentence.append((word, cost))
        if word.endswith((".", "!", "?", "?", "?", "?")):
            if sentence:
                yield " ".join(w for w, _ in sentence), size
            sentence.clear()
            size = 0
            long = False
    if sentence:
        yield " ".join(w for w, _ in sentence), size


def _prose(blocks: Iterator[TextBlock], limit: int, overlap: int) -> Iterator[tuple[str, int]]:
    carry: list[tuple[str, int]] = []
    size = 0
    repeated = 0
    for block in blocks:
        for unit, cost in _units(block, limit):
            if size + cost > limit:
                yield " ".join(w for w, _ in carry), repeated
                tail = []
                size = 0
                for w, n in reversed(carry):
                    if size + n > min(overlap, limit - cost):
                        break
                    tail.append((w, n))
                    size += n
                carry = tail[::-1]
                repeated = sum(len(w.split()) for w, _ in tail)
            carry.append((unit, cost))
            size += cost
    if carry:
        yield " ".join(w for w, _ in carry), repeated


def _table(blocks: Iterator[TextBlock], limit: int) -> Iterator[tuple[str, int]]:
    # Repeat the first row as context without inventing column labels.
    header = next(blocks).text
    rows = [header]
    base = token_cost(header)
    if base > limit:
        raise DocumentProcessingError("oversized_table_row")
    size = base
    for block in blocks:
        cost = token_cost(block.text)
        if base + cost > limit:
            raise DocumentProcessingError("oversized_table_row")
        if size + cost > limit:
            yield "\n".join(rows), 1
            rows = [header]
            size = base
        rows.append(block.text)
        size += cost
    yield "\n".join(rows), 1


def _topic_lines(blocks: list[TextBlock], budget: int) -> tuple[list[str], str] | None:
    """Keep short, explicitly separated statements with their complete shared context."""
    if not 1 <= len(blocks) <= 16 or sum(len(b.text) for b in blocks) > 3000:
        return None
    lines = [line.strip() for b in blocks for line in b.text.splitlines() if line.strip()]
    if not 3 <= len(lines) <= 16 or token_cost("\n".join(lines)) > min(budget, 320):
        return None
    parent = "\n".join(lines)
    if len(lines) >= 4 and not lines[0].endswith((".", "!", "?")) and len(lines[0]) <= 80:
        lines = lines[1:]
    if any(
        not line.endswith((".", "!", "?")) or len(line.split()) < 3 or "|" in line for line in lines
    ):
        return None
    return lines, parent


def is_notice_line(content: str, parent: str | None, section: str | None) -> bool:
    """Recognize an indexed line only when its complete notice is available."""
    prefix = f"{section}\n" if section else ""
    if not parent or not parent.startswith(prefix) or not content.startswith(prefix):
        return False
    split = _topic_lines([TextBlock(parent.removeprefix(prefix))], CHILD_LIMIT)
    return split is not None and content.removeprefix(prefix) in split[0]


def structured_chunks(
    blocks: list[TextBlock],
    *,
    limit: int = CHILD_LIMIT,
    overlap: int = OVERLAP,
    topic_lines: bool = False,
) -> list[DocumentChunkData]:
    """Index children and keep paired context inside one page, section and table."""
    if not 0 <= overlap < limit:
        raise ValueError("Invalid overlap")
    chunks: list[DocumentChunkData] = []

    def boundary(b: TextBlock) -> tuple[int | None, str | None, int | None]:
        return b.page_number, b.section_title, b.table_id

    for (page, section, table), group in groupby(blocks, key=boundary):
        prefix = f"{section}\n" if section else ""
        budget = limit - token_cost(prefix)
        if budget <= overlap:
            raise DocumentProcessingError("oversized_section_title")
        if topic_lines and table is None:
            rows = list(group)
            split = _topic_lines(rows, budget)
            if split:
                lines, parent_text = split
                if len(chunks) + len(lines) > MAX_CHUNKS_PER_VERSION:
                    raise DocumentProcessingError("document_chunk_limit")
                parent = prefix + parent_text
                for line in lines:
                    child = prefix + line
                    chunks.append(
                        DocumentChunkData(
                            len(chunks),
                            child,
                            page,
                            section,
                            parent,
                            token_cost(child),
                            text_quality(child),
                        )
                    )
                continue
            items = iter(rows)
        else:
            items = iter(group)
        stream = _table(items, budget) if table is not None else _prose(items, budget, overlap)
        for first, _ in stream:
            second, count = next(stream, (None, 0))
            siblings = [first] if second is None else [first, second]
            parent = None
            if second is not None:
                if table is not None:
                    parent = prefix + first + "\n" + second.split("\n", 1)[1]
                else:
                    left, right = first.split(), second.split()
                    parent = prefix + " ".join(left + right[count:])
            for child in siblings:
                if len(chunks) >= MAX_CHUNKS_PER_VERSION:
                    raise DocumentProcessingError("document_chunk_limit")
                content = prefix + child
                chunks.append(
                    DocumentChunkData(
                        len(chunks),
                        content,
                        page,
                        section,
                        parent,
                        token_cost(content),
                        text_quality(content),
                    )
                )
    if not chunks:
        raise DocumentProcessingError("no_extractable_text")
    return chunks
