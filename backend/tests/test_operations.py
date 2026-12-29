import asyncio
from uuid import uuid4

import pytest

from app.core import telemetry
from app.core.telemetry import Monitor, Trace, current, distribution, stage
from app.rag.usage import log_usage


def test_tenant_window_and_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    hospital, other = uuid4(), uuid4()
    now = 0
    monkeypatch.setattr(telemetry, "monotonic", lambda: now)
    monitor = Monitor(limit=2)
    monitor.record(hospital, Trace(status=500, chat=True, cost=100, cost_reports=1))
    monitor.record(other, Trace(status=403))
    monitor.record(
        hospital, Trace(status=200, chat=True, cache={"answer": "hit"}, outcome="answered")
    )
    data = monitor.summary(hospital)
    assert data["requests"]["count"] == 1
    assert data["client_errors"] == data["server_errors"] == 0
    assert data["cache"]["answer"] == {"hit": 1} and data["cost"] is None
    now = 3600
    assert monitor.summary(hospital)["requests"]["count"] == 0
    assert distribution(list(range(1, 21)))["p95_ms"] == 19


def test_concurrent_traces_and_failures() -> None:
    async def capture(n: int) -> Trace:
        trace = Trace(chat=True)
        token = current.set(trace)
        try:
            with stage("embedding", provider=True):
                await asyncio.to_thread(
                    log_usage, {"usage": {"total_tokens": n, "cost": 0}}, "embedding"
                )
            with pytest.raises(RuntimeError), stage("generation", provider=True):
                raise RuntimeError("private")
            return trace
        finally:
            current.reset(token)

    async def exercise() -> None:
        a, b = await asyncio.gather(capture(10), capture(50))
        assert a.tokens == 10 and b.tokens == 50
        assert a.calls == 2 and a.provider_failures == 1 and a.cost_reports == 1
        assert set(a.stages) == {"embedding", "generation"}
        assert "private" not in str(a)
        assert current.get() is None

    asyncio.run(exercise())
