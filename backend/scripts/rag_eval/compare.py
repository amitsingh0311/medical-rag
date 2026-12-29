"""Compare offline retrieval plans and publish a self-contained local dashboard."""

import argparse
import asyncio
import json
from html import escape
from pathlib import Path
from typing import Any

from .__main__ import run
from .dataset import cases, reference

# Measured v2 holdout at 0.5 with the offline adapters and default retrieval settings.
BASELINE = dict(recall5=0.8333, room_exact=0.5714, abstention_accuracy=1.0, task_success=0.7)

METRICS = {
    "task_success": "Task success",
    "recall5": "Recall@5",
    "precision5": "Precision@5",
    "mrr": "MRR",
    "context_precision": "Context precision",
    "context_recall": "Context recall",
    "room_support": "Fact support",
    "unsupported_fact_rate": "Unsupported facts",
    "answer_precision": "Answer precision",
    "room_exact": "Exact rooms",
    "citation_precision": "Citation precision",
    "citation_recall": "Citation recall",
    "abstention_accuracy": "Abstention accuracy",
    "false_abstention": "False abstentions",
}


def regressions(base: dict[str, Any], candidate: dict[str, Any]) -> list[str]:
    failures = []
    for name in ("recall5", "room_exact", "abstention_accuracy", "task_success"):
        if candidate.get(name) is None or base.get(name) is None or candidate[name] < base[name]:
            failures.append(name)
    return failures


def table(entries: list[tuple[str, dict[str, Any]]]) -> str:
    columns = "".join(f"<th>{escape(label)}</th>" for label, _ in entries)
    rows = []
    for field, label in METRICS.items():
        cells = []
        for _, metrics in entries:
            value = metrics[field]
            n = metrics["denominators"][field]
            cells.append(
                "<td>n/a</td>"
                if value is None
                else f"<td>{value:.1%} <small>n={n}</small>"
                f'<meter min="0" max="1" value="{value}"></meter></td>'
            )
        rows.append(f"<tr><th>{label}</th>{''.join(cells)}</tr>")
    for key in ("mean_ms", "p95_ms"):
        rows.append(
            f"<tr><th>{key}</th>" + "".join(f"<td>{m[key]}</td>" for _, m in entries) + "</tr>"
        )
    return (
        f"<table><thead><tr><th>Measure</th>{columns}</tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def render(reports: list[dict[str, Any]], failures: list[str]) -> str:
    output = [
        """<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Retrieval evaluation</title>
    <style>body{font:16px/1.5 system-ui;color:#193b37;
    background:#f0f6f5;margin:4% auto;padding:0 4%;max-width:1040px}
    table{width:100%;background:white;border-collapse:collapse}
    th,td{padding:10px;text-align:left;border-bottom:1px solid #dae6e3}
    small{color:#486961}meter{display:block;width:100%}
    details{margin:14px 0;overflow:auto}summary{cursor:pointer;font-weight:600}
    h1{line-height:1.15}header{padding:20px;background:#124b45;color:white;border-radius:16px}</style>
    <header>OFFLINE EVALUATION / SYNTHETIC ROOMS V2<h1>Retrieval quality</h1>
    Binary word vectors and first-passage extraction.
    No provider charges or clinical validation.</header>"""
    ]
    entries = [
        ("Expanded" if report["advanced"] else "Standard", item)
        for report in reports
        for item in report["runs"]
    ]
    output.append(
        f"<p>{len(entries)} runs. {len(entries[0][1]['rows'])} questions per run. "
        f"Safety controls passed in every run.</p>"
    )
    output.append(
        "<p>Comparison checks at 0.5 &middot; "
        + (escape(", ".join(failures)) if failures else "No measured regression")
        + "</p>"
    )
    for split in ("holdout", "tune"):
        output.append(
            f"<h2>{split.title()}</h2><details open><summary>"
            f"Compare plans by cosine cutoff</summary>"
        )
        output.append(
            table(
                [(f"{name} {entry['cutoff']}", entry["splits"][split]) for name, entry in entries]
            )
        )
        output.append("</details>")
    output.append("""<h2>Investigate missed questions</h2>
        <p>Numbers are chunk indexes. For example, 3 refers to REF03.
        The first-passage generator can return only one room per answer.</p>
        <label>Filter by question or category <input type="search" id="filter"></label>
        <script>document.getElementById("filter").oninput = function () {
          for (const list of document.querySelectorAll("ol")) {
            let count = 0;
            for (const row of list.children) {
              row.hidden = !row.textContent.toLowerCase().includes(this.value.toLowerCase());
              if (!row.hidden) count++;
            }
            list.parentElement.hidden = !count;
            list.parentElement.open = !!this.value;
          }
        }</script>""")
    questions = {c.key: c.question for c in cases(extended=True)}
    for name, entry in entries:
        misses = [row for row in entry["rows"] if not row["task_success"]]
        output.append(
            f"<details><summary>{name} {entry['cutoff']} &middot; {len(misses)} "
            f"misses</summary><ol>"
        )
        for row in misses:
            output.append(
                "<li>"
                + escape(f"{row['split']} / {row['category']} - {questions[row['key']]}")
                + "<br><small>"
                + escape(
                    f"Expected {row['expected_status']} {list(row['expected'])}, "
                    f"got {row['status']}. Top five {row['raw'][:5]}, "
                    f"context {row['kept']}, cited {row['cited']}"
                )
                + "</small></li>"
            )
        output.append("</ol></details>")
    return "".join(output) + "</html>"


async def compare(directory: Path) -> list[str]:
    reports = [await run(False, [0.3, 0.5, 0.7], comparison=advanced) for advanced in (False, True)]
    fixed = [
        next(item for item in report["runs"] if item["cutoff"] == 0.5)["splits"]["holdout"]
        for report in reports
    ]
    failures = ["expanded vs standard " + key for key in regressions(fixed[0], fixed[1])]
    for name, metrics in zip(("standard", "expanded"), fixed, strict=True):
        failures.extend(name + " vs baseline " + key for key in regressions(BASELINE, metrics))
    directory.mkdir(exist_ok=True, parents=True)
    for filename, data in (
        ("dataset", [reference(c) for c in cases(extended=True)]),
        ("reports", reports),
    ):
        (directory / (filename + ".json")).write_text(json.dumps(data, indent=2), encoding="utf8")
    (directory / "index.html").write_text(render(reports, failures), encoding="utf8")
    return failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    failures = asyncio.run(compare(args.output))
    print("Dashboard", args.output / "index.html", "Regressions", failures)
    if args.check and failures:
        raise SystemExit(1)
