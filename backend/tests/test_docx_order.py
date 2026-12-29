"""Preserve the source section and empty columns for DOCX rows."""

from io import BytesIO

from docx import Document

from app.documents.processing import extract_document


def test_interleaved_docx_sections() -> None:
    doc = Document()
    for title in ("Alpha", "Beta"):
        doc.add_heading(title, level=1)
        table = doc.add_table(rows=1, cols=3)
        table.cell(0, 0).text = "item"
        table.cell(0, 2).text = title
        doc.add_paragraph("End")
    data = BytesIO()
    doc.save(data)
    blocks = extract_document(data.getvalue(), "synthetic.docx")
    assert [(b.text, b.section_title) for b in blocks] == [
        (text, title) for title in ("Alpha", "Beta") for text in (title, f"item | | {title}", "End")
    ]
