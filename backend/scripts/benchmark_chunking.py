"""Structural retrieval comparison using synthetic handbook tables and prose."""

import json

from app.documents.chunking import structured_chunks, token_cost
from app.documents.processing import DocumentChunkData, chunk_blocks, extract_document


def compare() -> dict[str, dict[str, int]]:
    rows = [f"| T{i:03} | Z{i:03} |" for i in range(240)]
    prose = [f"Marker P{i:03} belongs to location L{i:03}." for i in range(240)]
    source = "\n".join(
        [
            "# Handbook",
            "## Schedule",
            "| Event | Room |",
            "| --- | --- |",
            *rows,
            "",
            "## Locations",
            *prose,
        ]
    )
    blocks = extract_document(source.encode(), "example.md")
    results = {}
    for label, chunks in (
        ("legacy_words", chunk_blocks(blocks)),
        ("structured_400", structured_chunks(blocks, limit=400)),
        ("structured_600", structured_chunks(blocks, limit=600)),
        ("structured_800", structured_chunks(blocks)),
    ):
        results[label] = measure(chunks)
    return results


def measure(chunks: list[DocumentChunkData]) -> dict[str, int]:
    """Check the first exact identifier match, including its neighboring evidence."""
    counts = dict(
        chunks=len(chunks),
        max_child_estimate=max(token_cost(c.content) for c in chunks),
        table_complete=0,
        prose_complete=0,
        neighbor_child=0,
        neighbor_parent=0,
    )
    for i in range(240):
        table = next(c for c in chunks if f"T{i:03}" in c.content)
        counts["table_complete"] += int(
            "Event | Room" in table.content and f"T{i:03} | Z{i:03}" in table.content
        )
        prose = next(c for c in chunks if f"P{i:03}" in c.content)
        counts["prose_complete"] += int(f"L{i:03}." in prose.content)
        if i < 230:
            target = f"L{i + 10:03}."
            counts["neighbor_child"] += int(target in prose.content)
            counts["neighbor_parent"] += int(target in (prose.parent_content or prose.content))
    return counts


if __name__ == "__main__":
    print(json.dumps(compare(), indent=2))
