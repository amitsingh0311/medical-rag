"""Worker liveness is bounded by the current poll or ingestion deadline."""

import time
from pathlib import Path
from tempfile import gettempdir

DEADLINE = Path(gettempdir()) / "medical-rag-worker.deadline"


def pulse(seconds: float) -> None:
    DEADLINE.write_text(str(time.monotonic() + seconds))


def healthy() -> bool:
    try:
        return float(DEADLINE.read_text()) > time.monotonic()
    except (OSError, ValueError):
        return False


if __name__ == "__main__":
    raise SystemExit(0 if healthy() else 1)
