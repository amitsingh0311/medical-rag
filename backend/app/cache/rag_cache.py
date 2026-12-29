"""Membership-scoped Redis reuse of generic embeddings and verified excerpt locations."""

import hashlib
import hmac
import json
import logging
import math
import secrets
from time import perf_counter
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.telemetry import current
from app.documents.models import KnowledgeBase
from app.rag.generation import SYSTEM_PROMPT, GroundedModelOutput
from app.rag.grounding import statements
from app.rag.schemas import ChatClaim, ChatRequest

log = logging.getLogger(__name__)


class RagCache:
    def __init__(self, redis: Redis, settings: Settings) -> None:
        self.redis = redis
        self.settings = settings
        shared = settings.rag_cache_shared_secret
        self.secret = shared.get_secret_value().encode() if shared else secrets.token_bytes(32)

    def digest(self, value: object) -> str:
        data = json.dumps(value, sort_keys=True, default=str, ensure_ascii=False).encode()
        return hmac.new(self.secret, data, hashlib.sha256).hexdigest()

    async def scope(
        self, session: AsyncSession, hospital: UUID, member: UUID, request: ChatRequest
    ) -> str | None:
        """Called only after classification and the full library grant check."""
        s = self.settings
        if (
            request.conversation_id
            or request.save_history
            or request.question not in s.rag_cache_questions
        ):
            return None
        rows = (
            await session.execute(
                select(KnowledgeBase.id, KnowledgeBase.corpus_version)
                .where(
                    KnowledgeBase.hospital_id == hospital,
                    KnowledgeBase.id.in_(request.knowledge_base_ids),
                )
                .order_by(KnowledgeBase.id)
            )
        ).all()
        if len(rows) != len(request.knowledge_base_ids):
            return None
        config = {
            k: getattr(s, k)
            for k in type(s).model_fields
            if k.startswith("rag_") and k not in ("rag_cache_questions", "rag_cache_shared_secret")
        }
        return self.digest(
            [
                "rag-cache-v2",
                s.app_env,
                hospital,
                member,
                [tuple(row) for row in rows],
                request.question,
                request.locale,
                s.openrouter_base_url,
                s.embedding_model_name,
                s.embedding_model_revision,
                s.embedding_dimensions,
                s.openrouter_chat_model,
                config,
                SYSTEM_PROMPT,
            ]
        )

    async def read(self, key: str) -> object:
        start = perf_counter()
        outcome = "miss"
        try:
            raw = await self.redis.get(key)
            if raw is None:
                return None
            outcome = "invalid"
            if not isinstance(raw, str) or len(raw) > 150000:
                return None
            signature, payload = raw.split(":", 1)
            if not hmac.compare_digest(signature, self.digest([key, payload])):
                return None
            envelope = json.loads(payload)
            if not isinstance(envelope, dict) or "value" not in envelope:
                return None
            trace = current.get()
            if trace is not None:
                trace.candidate_usage[key.split(":")[1]] = envelope.get("usage", {})
            result = envelope["value"]
            outcome = "hit"
            return result
        except (RedisError, OSError, ValueError, TypeError, RecursionError):
            outcome = "error"
            return None
        finally:
            trace = current.get()
            if trace is not None:
                trace.cache[key.split(":")[1]] = outcome
                trace.stages["cache_read"] = (
                    trace.stages.get("cache_read", 0) + (perf_counter() - start) * 1000
                )
            log.info(
                "rag_cache layer=%s outcome=%s ms=%.2f",
                key.split(":")[1],
                outcome,
                (perf_counter() - start) * 1000,
            )

    async def write(self, key: str, value: object) -> None:
        try:
            trace = current.get()
            operation = "embedding" if key.startswith("rag:embedding:") else "generation"
            usage = trace.usage.get(operation, {}) if trace else {}
            payload = json.dumps({"value": value, "usage": usage}, allow_nan=False)
            await self.redis.set(
                key,
                self.digest([key, payload]) + ":" + payload,
                ex=self.settings.rag_cache_ttl_seconds,
            )
        except (RedisError, OSError, ValueError, TypeError):
            log.warning("rag_cache write unavailable")

    async def vector(self, scope: str) -> list[float] | None:
        data = await self.read("rag:embedding:" + scope)
        if (
            isinstance(data, list)
            and len(data) == self.settings.embedding_dimensions
            and all(type(x) in (float, int) and math.isfinite(x) for x in data)
        ):
            if (trace := current.get()) is not None:
                trace.saved["embedding"] = trace.candidate_usage.get("embedding", {})
            return data
        return None

    def answer_key(self, scope: str, evidence: list[dict[str, str]]) -> str:
        return "rag:answer:" + self.digest([scope, evidence])

    async def restore(
        self, key: str, evidence: list[dict[str, str]]
    ) -> tuple[GroundedModelOutput, str] | None:
        data = await self.read(key)
        if not isinstance(data, dict) or not isinstance(data.get("model"), str):
            return None
        try:
            claims = []
            for i, j in data["positions"]:
                item = evidence[i]
                claims.append(
                    ChatClaim(chunk_id=UUID(item["chunk_id"]), quote=statements(item["text"])[j])
                )
            return GroundedModelOutput(status="answered", claims=claims), data["model"]
        except (KeyError, IndexError, TypeError, ValueError):
            return None

    async def remember(
        self, key: str, evidence: list[dict[str, str]], output: GroundedModelOutput, model: str
    ) -> None:
        positions = []
        for claim in output.claims:
            for i, item in enumerate(evidence):
                if item["chunk_id"] == str(claim.chunk_id):
                    positions.append((i, statements(item["text"]).index(claim.quote)))
                    break
        await self.write(key, dict(positions=positions, model=model))
