"""Unit checks for extraction normalization and structure-aware chunking."""

from app.documents.processing import TextBlock, chunk_blocks, extract_document


def test_markdown_extraction_keeps_section_metadata_and_normalizes_whitespace() -> None:
    blocks = extract_document(b"# Protocol\n\nFirst   paragraph.\n\nSecond paragraph.", "policy.md")
    assert [block.section_title for block in blocks] == ["Protocol"] * 3
    assert blocks[0].text == "# Protocol"
    assert blocks[1].text == "First paragraph."


def test_chunking_overlaps_within_sections_and_splits_on_heading_boundaries() -> None:
    words = [f"word{index}" for index in range(1100)]
    chunks = chunk_blocks(
        [
            TextBlock(" ".join(words), page_number=1, section_title="One"),
            TextBlock("Next section content.", page_number=1, section_title="Two"),
        ]
    )

    assert [chunk.index for chunk in chunks] == list(range(len(chunks)))
    assert chunks[0].section_title == "One"
    assert chunks[-1].section_title == "Two"
    assert len(chunks) == 4
    assert "word499" in chunks[0].content
    assert "word420" in chunks[1].content
    assert chunks[-1].content == "Next section content."
