"""Phase 5C boundary, quality and context tests."""

from dataclasses import replace
from io import BytesIO
from uuid import uuid4

import pytest
from docx import Document

from app.core.config import Settings
from app.documents.chunking import structured_chunks, text_quality, token_cost
from app.documents.processing import DocumentProcessingError, TextBlock, extract_document
from app.rag.retrieval import RetrievedChunk
from app.rag.service import RagService
from scripts.benchmark_chunking import compare


def test_heading_stack_and_page_boundaries() -> None:
    blocks = extract_document(b"# A\n## First\ntext\n## Second\nmore\n# B\nend", "test.md")
    chunks = structured_chunks(blocks + [TextBlock("other page", 2, "B")])
    assert [c.section_title for c in chunks] == ["A", "A > First", "A > Second", "B", "B"]
    assert all(c.parent_content is None for c in chunks)
    assert "text" not in chunks[2].content


def test_docx_hierarchy_and_table_row_context() -> None:
    doc = Document()
    doc.add_heading("Training", 1)
    doc.add_heading("Schedule", 2)
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Event"
    table.cell(0, 1).text = "Room"
    for i in range(12):
        row = table.add_row()
        row.cells[0].text = f"R{i}"
        row.cells[1].text = f"Z{i}"
    data = BytesIO()
    doc.save(data)
    chunks = structured_chunks(extract_document(data.getvalue(), "test.docx"), limit=22, overlap=2)
    rows = [c for c in chunks if "Event | Room" in c.content]
    assert len(rows) > 1
    assert all(c.section_title == "Training > Schedule" and c.token_count <= 22 for c in rows)
    for i in range(12):
        assert sum(f"R{i} | Z{i}" in c.content for c in rows) == 1
    assert rows[0].parent_content.count("Event | Room") == 1


def test_overlap_parent_reconstruction_and_integrity() -> None:
    source = " ".join(f"x{i}" for i in range(17))
    chunks = structured_chunks([TextBlock(source)], limit=10, overlap=3)
    assert chunks[0].parent_content == chunks[1].parent_content == source
    assert chunks[1].content.startswith("x7 x8 x9 ")
    assert text_quality("abc\ufffd") == 75
    assert token_cost("A-1234") == 3
    assert token_cost("abcdefgh") == 2


def test_oversized_rows_are_not_silently_split() -> None:
    with pytest.raises(DocumentProcessingError, match="oversized_table_row"):
        structured_chunks(
            [TextBlock("Header", table_id=1), TextBlock("x " * 50, table_id=1)], limit=10, overlap=2
        )


def test_parent_budget_dedup_and_version_isolation() -> None:
    hit = RetrievedChunk(
        uuid4(), uuid4(), uuid4(), "Title", 1, "one", 1, None, uuid4(), 0.9, 0.02, 1, 1, "one two"
    )
    sibling = replace(hit, chunk_id=uuid4(), content="two")
    other = replace(hit, chunk_id=uuid4(), document_version_id=uuid4())
    service = RagService(Settings(app_env="test"))
    try:
        selected, evidence = service._build_context([hit, sibling, other])
        assert selected == [hit, other]
        assert evidence[0]["text"] == "one two"
        service.settings.rag_context_max_chars = 3
        assert service._build_context([hit])[1][0]["text"] == "one"
    finally:
        import asyncio

        asyncio.run(service.close())


def test_comparison_covers_all_table_rows() -> None:
    result = compare()
    assert result["legacy_words"]["table_complete"] < 240
    assert result["structured_600"]["prose_complete"] == 240
    assert result["structured_600"]["table_complete"] == 240
    assert result["structured_600"]["max_child_estimate"] <= 600


def test_short_notice_preserves_context_and_boundaries() -> None:
    source = "Visitor policy\nThe shop opens at noon.\nThe bus stops here.\nNo service on Sundays."
    chunks = structured_chunks(
        [TextBlock(source, 1), TextBlock("Other page.", 2)], topic_lines=True
    )
    assert [c.index for c in chunks] == [0, 1, 2, 3]
    assert [c.content for c in chunks[:3]] == source.splitlines()[1:]
    assert all(c.parent_content == source and c.page_number == 1 for c in chunks[:3])
    assert chunks[-1].parent_content is None
    assert all(c.token_count == token_cost(c.content) for c in chunks)


@pytest.mark.parametrize(
    "source",
    [
        "Line wrapped\nacross two different\nlines of text.",
        "The office is open.\nThe fee is waived.",
        "The office is open.\nIf still closed\nPlease come back later.",
        "Full sentence on line.\n" * 17,
    ],
)
def test_notice_fallback(source: str) -> None:
    blocks = [TextBlock(source)]
    assert structured_chunks(blocks, topic_lines=True) == structured_chunks(
        blocks, topic_lines=False
    )


@pytest.mark.parametrize("mode", ["openrouter", "local"])
def test_notice_threshold_and_context_are_scoped(mode: str) -> None:
    import asyncio

    from app.core.minilm import LOCAL_MODEL, REVISION

    line = "The shop opens at noon."
    source = line + "\nThe bus stops here.\nNo service on Sundays."
    hit = RetrievedChunk(
        uuid4(), uuid4(), uuid4(), "Title", 1, line, 1, None, uuid4(), 0.4, 0.02, 1, 1, source
    )
    service = RagService(
        Settings(
            app_env="test",
            rag_answer_mode=mode,
            rag_notice_floor=0.35,
            rag_min_cosine_similarity=0.5,
            embedding_model_name=LOCAL_MODEL,
            embedding_model_revision=REVISION,
            embedding_dimensions=384,
            openrouter_api_key=None,
        )
    )
    try:
        assert bool(service._relevant_chunks([hit])) == (mode == "local")
        assert not service._relevant_chunks([replace(hit, parent_content=None)])
        assert not service._relevant_chunks([replace(hit, cosine_similarity=0.34)])
        service.settings.rag_context_max_tokens = token_cost(line)
        assert service._build_context([hit]) == ([], [])
    finally:
        asyncio.run(service.close())
