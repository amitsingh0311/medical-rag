"""Record provider-reported usage without logging prompts or provider payloads."""

import logging
import math

from app.core.telemetry import current


def log_usage(body: dict, operation: str) -> None:
    usage = body.get("usage")
    if not isinstance(usage, dict):
        usage = {}

    def number(name: str) -> int | float | None:
        value = usage.get(name)
        if type(value) in (int, float) and 0 <= value < 1e15 and math.isfinite(value):
            return value
        return None

    trace = current.get()
    if trace is not None:
        tokens = number("total_tokens")
        cost = number("cost")
        trace.usage[operation] = {
            "tokens": tokens if isinstance(tokens, int) else None,
            "cost": cost,
        }
        if isinstance(tokens, int):
            trace.tokens += tokens
            trace.token_reports += 1
        if cost is not None:
            trace.cost += cost
            trace.cost_reports += 1
    logging.getLogger(__name__).info(
        "rag_provider operation=%s input_tokens=%s output_tokens=%s total_tokens=%s cost=%s",
        operation,
        number("prompt_tokens"),
        number("completion_tokens"),
        number("total_tokens"),
        number("cost"),
    )
