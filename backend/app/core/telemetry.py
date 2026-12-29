"""Bounded, content-free request samples. Never use request headers as tenant identity."""

from collections import Counter, deque
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from math import ceil
from time import monotonic, perf_counter
from typing import Any
from uuid import UUID, uuid4


@dataclass
class Trace:
    trace_id: str = field(default_factory=lambda: uuid4().hex)
    stages: dict[str, float] = field(default_factory=dict)
    cache: dict[str, str] = field(default_factory=dict)
    usage: dict[str, dict[str, float | int | None]] = field(default_factory=dict)
    candidate_usage: dict[str, dict[str, float | int | None]] = field(default_factory=dict)
    saved: dict[str, dict[str, float | int | None]] = field(default_factory=dict)
    calls: int = 0
    provider_failures: int = 0
    fallback: bool = False
    token_reports: int = 0
    cost_reports: int = 0
    tokens: int = 0
    cost: float = 0
    chunks: int | None = None
    outcome: str | None = None
    chat: bool = False
    status: int = 500
    duration_ms: float = 0


current: ContextVar[Trace | None] = ContextVar("operations_trace", default=None)


@contextmanager
def stage(name: str, *, provider: bool = False) -> Iterator[None]:
    trace = current.get()
    if trace is None:
        yield
        return
    start = perf_counter()
    if provider:
        trace.calls += 1
    try:
        yield
    except Exception:
        if provider:
            trace.provider_failures += 1
        raise
    finally:
        trace.stages[name] = trace.stages.get(name, 0) + (perf_counter() - start) * 1000


def distribution(values: list[float]) -> dict[str, int | float | None]:
    return dict(
        count=len(values),
        mean_ms=round(sum(values) / len(values), 2) if values else None,
        p95_ms=round(sorted(values)[ceil(0.95 * len(values)) - 1], 2) if values else None,
    )


class Monitor:
    """Owned by an app instance and accessed on its event loop."""

    def __init__(self, limit: int = 10000) -> None:
        self.events: deque[tuple[float, UUID, Trace]] = deque(maxlen=limit)

    def prune(self) -> None:
        cutoff = monotonic() - 3600
        while self.events and self.events[0][0] <= cutoff:
            self.events.popleft()

    def record(self, hospital: UUID, event: Trace) -> None:
        self.prune()
        self.events.append((monotonic(), hospital, event))

    def summary(self, hospital: UUID) -> dict[str, Any]:
        self.prune()
        events = [t for _, tenant, t in self.events if tenant == hospital]
        chats = [t for t in events if t.chat]
        stages = sorted({name for t in chats for name in t.stages})
        chunks = [t.chunks for t in chats if t.chunks is not None]
        reused = [v for t in chats for v in t.saved.values()]
        prices = [v["cost"] for v in reused if v.get("cost") is not None]
        units = [v["tokens"] for v in reused if v.get("tokens") is not None]
        return dict(
            savings=dict(
                calls=len(reused),
                cost_reports=len(prices),
                token_reports=len(units),
                cost=sum(prices) if prices else None,
                tokens=sum(units) if units else None,
            ),
            requests=distribution([t.duration_ms for t in events]),
            server_errors=sum(t.status >= 500 for t in events),
            client_errors=sum(400 <= t.status < 500 for t in events),
            chats=len(chats),
            outcomes=dict(Counter(t.outcome or "failed" for t in chats)),
            stages={
                name: distribution([t.stages[name] for t in chats if name in t.stages])
                for name in stages
            },
            mean_chunks=round(sum(chunks) / len(chunks), 2) if chunks else None,
            cache={
                layer: dict(Counter(t.cache[layer] for t in chats if layer in t.cache))
                for layer in ("embedding", "answer")
            },
            rerank_fallbacks=sum(t.fallback for t in chats),
            provider_calls=sum(t.calls for t in chats),
            provider_failures=sum(t.provider_failures for t in chats),
            token_reports=sum(t.token_reports for t in chats),
            cost_reports=sum(t.cost_reports for t in chats),
            tokens=sum(t.tokens for t in chats) if any(t.token_reports for t in chats) else None,
            cost=sum(t.cost for t in chats) if any(t.cost_reports for t in chats) else None,
            recent=[
                dict(
                    id=t.trace_id,
                    status=t.status,
                    ms=t.duration_ms,
                    stages={name: round(value, 2) for name, value in t.stages.items()},
                )
                for t in reversed(chats[-10:])
            ],
        )
