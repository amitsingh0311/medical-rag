"""Run local security and safety checks with explicit release limitations."""

import argparse
import json
import os
import tempfile
from pathlib import Path
from typing import Any

import pytest

from app.core.config import Settings
from scripts.benchmark_grounding import checks
from scripts.benchmark_safety import benchmark


class Results:
    def __init__(self) -> None:
        self.passed = 0
        self.skipped = 0
        self.failed = 0

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if report.failed:
            self.failed += 1
        elif report.skipped:
            self.skipped += 1
        elif report.when == "call" and report.passed:
            self.passed += 1


def assessment(settings: Settings, results: Results, exit_code: int) -> dict[str, Any]:
    scores = {"safety": benchmark(), "grounding": checks()}
    complete = all(
        row["matched"] == row["total"] for group in scores.values() for row in group.values()
    )
    complete = (
        complete
        and exit_code == 0
        and results.passed > 0
        and not results.skipped
        and not results.failed
    )
    blockers = [
        "Current chat and ingestion adapters are restricted to development and test.",
        "Independent clinical ground truth, thresholds and reviewer sign-off remain outstanding.",
        "Deployment privacy, retention, restoration and incident response require verification.",
        "Local checks do not certify deployment scanner freshness or provider data handling.",
    ]
    if settings.allow_unscanned_uploads:
        blockers.append("Current settings permit skipping upload scans.")
    if not settings.clamav_host:
        blockers.append("Current settings have no scanner host.")
    if not complete:
        blockers.append("Automated validation failed or is incomplete.")
    return dict(
        local_checks_passed=complete,
        production_ready=False,
        tests=dict(
            passed=results.passed,
            skipped=results.skipped,
            failed=results.failed,
            exit_code=exit_code,
        ),
        benchmarks=scores,
        environment=settings.app_env,
        upload_scanning_required=not settings.allow_unscanned_uploads,
        cache_allowlist_count=len(settings.rag_cache_questions),
        blockers=blockers,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--require-release", action="store_true", help="Also fail on outstanding release gates"
    )
    args = parser.parse_args()
    settings = Settings()
    if settings.app_env not in {"development", "test"}:
        parser.error("Run only on an isolated development or test setup")
    results = Results()
    required = [
        "MEDICAL_RAG_TEST_DATABASE_URL",
        "MEDICAL_RAG_TEST_REDIS_URL",
        "MEDICAL_RAG_TEST_CLAMAV_PORT",
    ]
    missing = [name for name in required if not os.getenv(name)]
    if missing:
        print("Missing isolated test settings", ", ".join(missing))
        code = 2
    else:
        with tempfile.TemporaryDirectory(prefix="rag-validation-") as scratch:
            code = int(
                pytest.main(
                    [
                        str(Path(__file__).resolve().parents[1] / "tests"),
                        "-q",
                        "--tb=short",
                        "-p",
                        "no:cacheprovider",
                        "--basetemp",
                        str(Path(scratch) / "tmp"),
                    ],
                    plugins=[results],
                )
            )
    report = assessment(settings, results, code)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
    print(
        "Local checks passed",
        report["local_checks_passed"],
        "Production ready",
        report["production_ready"],
    )
    return int(
        not report["local_checks_passed"]
        or (args.require_release and not report["production_ready"])
    )


if __name__ == "__main__":
    raise SystemExit(main())
