from pathlib import Path

import numpy as np
import pytest

from app.core.config import Settings
from app.documents import heartbeat
from app.documents.embeddings import LOCAL_MODEL, REVISION, LocalEncoder, create_embedder
from app.documents.processing import DocumentProcessingError
from app.documents.worker import validate_embedding_runtime


def test_worker_deadline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(heartbeat, "DEADLINE", tmp_path / "deadline")
    assert not heartbeat.healthy()
    heartbeat.pulse(60)
    assert heartbeat.healthy()
    heartbeat.pulse(-1)
    assert not heartbeat.healthy()


def test_local_configuration() -> None:
    settings = Settings(
        embedding_model_name=LOCAL_MODEL,
        embedding_dimensions=1,
        app_env="test",
        openrouter_api_key=None,
    )
    validate_embedding_runtime(settings)
    with pytest.raises(ValueError, match="384"):
        create_embedder(settings)
    with pytest.raises(DocumentProcessingError, match="content_safety_blocked"):
        LocalEncoder().embed(["Patient ID: synthetic"])


def test_local_ranking() -> None:
    if not any(
        p.is_file()
        for p in (
            Path("/models/minilm/model.onnx"),
            Path(__file__).resolve().parents[2] / ".local-models/minilm/model.onnx",
        )
    ):
        pytest.skip("Install the pinned MiniLM files to run local retrieval")
    encoder = create_embedder(
        Settings(
            embedding_model_name=LOCAL_MODEL,
            embedding_model_revision=REVISION,
            embedding_dimensions=384,
            openrouter_api_key=None,
        )
    )
    passages = [
        "The cafeteria serves meals on floor three.",
        "The pharmacy is open around the clock.",
        "Visitors are welcome from four to six.",
    ]
    questions = ["Where can I get lunch?", "When is the pharmacy open?", "What are visiting hours?"]
    docs = np.array(encoder.embed(passages))
    queries = np.array(encoder.embed(questions, input_type="query"))
    assert docs.shape == (3, 384)
    assert np.allclose(np.linalg.norm(docs, axis=1), 1)
    assert (queries @ docs.T).argmax(axis=1).tolist() == [0, 1, 2]
    prefix = "Training information. " * 90
    long_docs = np.array(encoder.embed([prefix + p * 8 for p in passages]))
    assert (queries @ long_docs.T).argmax(axis=1).tolist() == [0, 1, 2]
