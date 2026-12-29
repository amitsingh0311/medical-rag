"""Use the same pinned encoder for documents and questions."""

from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.core.minilm import FILES, LOCAL_MODEL, REVISION
from app.documents.processing import DocumentProcessingError, OpenRouterEmbeddingAdapter
from app.rag.safety import QuestionClass, blocked_reference, classify_question


@lru_cache(maxsize=1)
def runtime() -> tuple[Any, Any]:
    import onnxruntime as ort
    from tokenizers import Tokenizer

    root = Path("/models/minilm")
    if not root.is_dir():
        root = Path(__file__).resolve().parents[3] / ".local-models/minilm"
    for name, digest in FILES.items():
        path = root / name
        if not path.is_file() or sha256(path.read_bytes()).hexdigest() != digest:
            raise DocumentProcessingError("embedding_model_missing_or_invalid")
    tokenizer = Tokenizer.from_file(str(root / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=256)
    tokenizer.no_padding()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    return tokenizer, ort.InferenceSession(
        str(root / "model.onnx"), options, providers=["CPUExecutionProvider"]
    )


class LocalEncoder:
    model_name = resolved_model = LOCAL_MODEL
    dimensions = 384
    revision = REVISION

    def embed(self, texts: list[str], *, input_type: str = "passage") -> list[list[float]]:
        import numpy as np

        if input_type not in {"passage", "query"}:
            raise ValueError("unknown embedding input type")
        if any(
            classify_question(text).classification != QuestionClass.KNOWLEDGE_LOOKUP
            if input_type == "query"
            else blocked_reference(text)
            for text in texts
        ):
            raise DocumentProcessingError("content_safety_blocked")
        tokenizer, session = runtime()
        vectors = []
        for text in texts:
            encoded = tokenizer.encode(text)
            # Pool every window to retain evidence beyond the first 256 tokens.
            total = np.zeros(384, dtype=np.float64)
            for window in [encoded, *encoded.overflowing]:
                ids = np.asarray([window.ids], dtype=np.int64)
                inputs = {
                    "input_ids": ids,
                    "attention_mask": np.ones_like(ids),
                    "token_type_ids": np.zeros_like(ids),
                }
                hidden = session.run(None, inputs)[0]
                total += hidden[0].sum(axis=0)
            norm = np.linalg.norm(total)
            if not np.isfinite(norm) or not norm:
                raise DocumentProcessingError("embedding_invalid_output")
            vectors.append((total / norm).tolist())
        return vectors

    def close(self) -> None:
        pass


def create_embedder(settings: Settings) -> LocalEncoder | OpenRouterEmbeddingAdapter:
    if settings.embedding_model_name == LOCAL_MODEL:
        if settings.embedding_model_revision != REVISION or settings.embedding_dimensions != 384:
            raise ValueError("MiniLM requires the pinned revision and 384 dimensions")
        return LocalEncoder()
    return OpenRouterEmbeddingAdapter(
        model_name=settings.embedding_model_name,
        revision=settings.embedding_model_revision,
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
        dimensions=settings.embedding_dimensions,
        batch_size=settings.embedding_batch_size,
        min_request_interval_seconds=settings.embedding_min_request_interval_seconds,
        timeout_seconds=settings.embedding_request_timeout_seconds,
    )
