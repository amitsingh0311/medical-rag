"""Bounded local extraction, structure-aware chunking, and embedding adapters."""

from __future__ import annotations

import io
import math
import re
import time
from dataclasses import dataclass, replace
from typing import Literal, Protocol

import httpx
from pydantic import SecretStr

from app.rag.safety import QuestionClass, blocked_reference, classify_question
from app.rag.usage import log_usage


class DocumentProcessingError(RuntimeError):
    """Expected processing failure with a safe machine-readable code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class TextBlock:
    text: str
    page_number: int | None = None
    section_title: str | None = None
    table_id: int | None = None


@dataclass(frozen=True)
class DocumentChunkData:
    index: int
    content: str
    page_number: int | None
    section_title: str | None
    parent_content: str | None = None
    token_count: int | None = None
    text_quality: int | None = None


class EmbeddingAdapter(Protocol):
    model_name: str
    revision: str | None

    def embed(
        self, texts: list[str], *, input_type: Literal["query", "passage"] = "passage"
    ) -> list[list[float]]: ...


MAX_PDF_PAGES = 2000
MAX_EXTRACTED_CHARACTERS = 20_000_000
CHUNK_WORDS = 500
CHUNK_OVERLAP_WORDS = 80


def extract_document(content: bytes, filename: str) -> list[TextBlock]:
    """Extract text while retaining page and heading metadata where available."""

    suffix = filename.rsplit(".", 1)[-1].lower()
    try:
        if suffix == "pdf":
            blocks = _extract_pdf(content)
        elif suffix == "docx":
            blocks = _extract_docx(content)
        elif suffix in {"txt", "md", "markdown"}:
            text = content.decode("utf-8-sig", errors="strict")
            blocks = _blocks_from_plain_text(text)
        else:
            raise DocumentProcessingError("unsupported_file_type")
    except DocumentProcessingError:
        raise
    except Exception:
        raise DocumentProcessingError("extraction_failed") from None

    total_chars = 0
    bounded: list[TextBlock] = []
    for block in blocks:
        cleaned = re.sub(r"[ \t]+", " ", block.text).strip()
        if not cleaned:
            continue
        total_chars += len(cleaned)
        if total_chars > MAX_EXTRACTED_CHARACTERS:
            raise DocumentProcessingError("extracted_text_too_large")
        bounded.append(replace(block, text=cleaned))
    if not bounded:
        raise DocumentProcessingError("no_extractable_text")
    return bounded


def _extract_pdf(content: bytes) -> list[TextBlock]:
    import fitz

    with fitz.open(stream=content, filetype="pdf") as document:
        if document.page_count > MAX_PDF_PAGES:
            raise DocumentProcessingError("document_page_limit")
        output: list[TextBlock] = []
        for page_index, page in enumerate(document, start=1):
            raw = page.get_text("text", sort=True)
            output.extend(_blocks_from_plain_text(raw, page_number=page_index))
        return output


def _extract_docx(content: bytes) -> list[TextBlock]:
    from docx import Document
    from docx.table import Table

    document = Document(io.BytesIO(content))
    output: list[TextBlock] = []
    section: str | None = None
    headings: dict[int, str] = {}
    table_id = 0
    for paragraph in document.iter_inner_content():
        if isinstance(paragraph, Table):
            table_id += 1
            for row in paragraph.rows:
                cells = [" ".join(cell.text.split()) for cell in row.cells]
                if any(cells):
                    output.append(
                        TextBlock(" | ".join(cells), section_title=section, table_id=table_id)
                    )
            continue
        text = paragraph.text.strip()
        if not text:
            continue
        if paragraph.style and paragraph.style.name.lower().startswith("heading"):
            level = re.search(r"\d+", paragraph.style.name)
            section = _heading(headings, int(level.group()) if level else 1, text)
        output.append(TextBlock(text, section_title=section))
    return output


def _heading(path: dict[int, str], level: int, title: str) -> str:
    for key in list(path):
        if key >= level:
            del path[key]
    path[level] = title.strip()[:500]
    return " > ".join(path.values())[-500:]


def _blocks_from_plain_text(text: str, page_number: int | None = None) -> list[TextBlock]:
    output: list[TextBlock] = []
    section: str | None = None
    path: dict[int, str] = {}
    lines = text.splitlines()
    paragraph: list[str] = []
    table_id = 0

    def flush() -> None:
        if paragraph:
            output.append(TextBlock("\n".join(paragraph), page_number, section))
            paragraph.clear()

    i = 0
    while i < len(lines):
        line = lines[i].strip()
        i += 1
        heading = re.fullmatch(r"(#{1,6})\s+(.+)", line)
        if not line or heading:
            flush()
            if heading:
                section = _heading(path, len(heading[1]), heading[2])
                output.append(TextBlock(line, page_number, section))
        elif (
            "|" in line
            and i < len(lines)
            and "|" in lines[i]
            and all(
                re.fullmatch(r":?-{3,}:?", cell.strip())
                for cell in lines[i].strip().strip("|").split("|")
            )
        ):
            flush()
            table_id += 1
            output.append(TextBlock(line, page_number, section, table_id))
            i += 1
            while i < len(lines) and "|" in lines[i] and not lines[i].lstrip().startswith("#"):
                output.append(TextBlock(lines[i].strip(), page_number, section, table_id))
                i += 1
        else:
            paragraph.append(line)
    flush()
    return output


def chunk_blocks(
    blocks: list[TextBlock],
    *,
    chunk_words: int = CHUNK_WORDS,
    overlap_words: int = CHUNK_OVERLAP_WORDS,
) -> list[DocumentChunkData]:
    """Split by paragraph/section and overlap word windows at section boundaries."""

    if chunk_words < 100 or overlap_words < 0 or overlap_words >= chunk_words:
        raise ValueError("Invalid chunking limits")
    chunks: list[DocumentChunkData] = []
    carry: list[str] = []
    carry_count = 0
    carry_page: int | None = None
    carry_section: str | None = None
    carry_is_overlap = False

    def emit(*, keep_overlap: bool = True) -> None:
        nonlocal carry, carry_count, carry_page, carry_section, carry_is_overlap
        text = "\n\n".join(carry).strip()
        if text:
            chunks.append(DocumentChunkData(len(chunks), text, carry_page, carry_section))
        tail = text.split()[-overlap_words:] if keep_overlap and overlap_words else []
        carry = [" ".join(tail)] if tail else []
        carry_count = len(tail)
        carry_is_overlap = True

    for block in blocks:
        words = block.text.split()
        if not words:
            continue
        if carry and (
            block.section_title != carry_section
            or (block.page_number is not None and carry_page != block.page_number)
        ):
            emit(keep_overlap=False)
        if not carry:
            carry_page = block.page_number
            carry_section = block.section_title
        offset = 0
        while offset < len(words):
            remaining = chunk_words - carry_count
            take = min(remaining, len(words) - offset)
            carry.append(" ".join(words[offset : offset + take]))
            carry_count += take
            carry_is_overlap = False
            offset += take
            if carry_count >= chunk_words:
                emit()
                carry_page = block.page_number
                carry_section = block.section_title
    final_text = "\n\n".join(carry).strip()
    if final_text and not carry_is_overlap:
        chunks.append(DocumentChunkData(len(chunks), final_text, carry_page, carry_section))
    return chunks


class OpenRouterEmbeddingAdapter:
    """Development-only OpenRouter embeddings adapter for public/synthetic content."""

    def __init__(
        self,
        *,
        model_name: str,
        revision: str | None,
        api_key: SecretStr | str | None,
        base_url: str,
        dimensions: int,
        batch_size: int = 128,
        min_request_interval_seconds: float = 3.25,
        timeout_seconds: float = 60,
        client: httpx.Client | None = None,
    ) -> None:
        self.model_name = model_name
        self.revision = revision
        self.api_key = SecretStr(api_key) if isinstance(api_key, str) else api_key
        self.base_url = base_url.rstrip("/")
        self.dimensions = dimensions
        self.batch_size = batch_size
        self.min_request_interval_seconds = min_request_interval_seconds
        self._last_request_at: float | None = None
        self._client = client or httpx.Client(
            timeout=timeout_seconds, transport=httpx.HTTPTransport(retries=1)
        )
        self._owns_client = client is None
        self.resolved_model = model_name

    def embed(
        self, texts: list[str], *, input_type: Literal["query", "passage"] = "passage"
    ) -> list[list[float]]:
        if not texts:
            return []
        if input_type not in {"query", "passage"}:
            raise ValueError("input_type must be query or passage")
        if any(
            (
                classify_question(text).classification != QuestionClass.KNOWLEDGE_LOOKUP
                if input_type == "query"
                else blocked_reference(text)
            )
            for text in texts
        ):
            raise DocumentProcessingError("content_safety_blocked")
        if not self.api_key or not self.api_key.get_secret_value():
            raise DocumentProcessingError("embedding_provider_not_configured")

        output: list[list[float]] = []
        for offset in range(0, len(texts), self.batch_size):
            batch = texts[offset : offset + self.batch_size]
            if self._last_request_at is not None:
                elapsed = time.monotonic() - self._last_request_at
                delay = self.min_request_interval_seconds - elapsed
                if delay > 0:
                    time.sleep(delay)
            self._last_request_at = time.monotonic()
            try:
                response = self._client.post(
                    f"{self.base_url}/embeddings",
                    headers={"Authorization": f"Bearer {self.api_key.get_secret_value()}"},
                    json={
                        "model": self.model_name,
                        "input": batch,
                        "input_type": input_type,
                        "dimensions": self.dimensions,
                        "encoding_format": "float",
                    },
                )
            except httpx.TimeoutException:
                raise DocumentProcessingError("embedding_provider_timeout") from None
            except httpx.HTTPError:
                raise DocumentProcessingError("embedding_provider_unavailable") from None

            if response.status_code == 429:
                raise DocumentProcessingError("embedding_rate_limited")
            if response.is_error:
                raise DocumentProcessingError("embedding_provider_error")
            try:
                payload = response.json()
            except ValueError:
                raise DocumentProcessingError("embedding_invalid_output") from None
            data = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(data, list) or len(data) != len(batch):
                raise DocumentProcessingError("embedding_invalid_output")
            indexed: list[tuple[int, list[float]]] = []
            for item in data:
                if not isinstance(item, dict):
                    raise DocumentProcessingError("embedding_invalid_output")
                index, vector = item.get("index"), item.get("embedding")
                if (
                    not isinstance(index, int)
                    or isinstance(index, bool)
                    or not isinstance(vector, list)
                    or len(vector) != self.dimensions
                ):
                    raise DocumentProcessingError("embedding_invalid_dimensions")
                if any(
                    not isinstance(value, (int, float))
                    or isinstance(value, bool)
                    or not math.isfinite(float(value))
                    for value in vector
                ):
                    raise DocumentProcessingError("embedding_invalid_output")
                indexed.append((index, [float(value) for value in vector]))
            indexed.sort(key=lambda pair: pair[0])
            if [index for index, _ in indexed] != list(range(len(batch))):
                raise DocumentProcessingError("embedding_invalid_output")
            output.extend(vector for _, vector in indexed)
            log_usage(payload, "embedding")
            actual_model = payload.get("model")
            if isinstance(actual_model, str) and actual_model:
                self.resolved_model = actual_model
        return output

    def close(self) -> None:
        if self._owns_client:
            self._client.close()
