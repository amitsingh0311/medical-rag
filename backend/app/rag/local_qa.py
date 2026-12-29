"""Development-only extractive QA over already authorized, screened statements."""

import asyncio
import re
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from typing import Any

from app.rag.generation import GenerationUnavailable, GroundedModelOutput
from app.rag.grounding import statements
from app.rag.schemas import ChatClaim

REVISION = "c41ae84c58896901a6dcf3a4ecbc1f2d91c8bfd1"
FILES = {
    "model.onnx": "7c1bb0a2746e2ef6ab3e0283ab92889e1c859ba1ee6bddca4eedd926f1c6599c",
    "tokenizer.json": "1649e42e2e4cc707159be564b62216cd3c21a0225fad65b04bed94477dd79083",
}
ROOT = Path("/models/qa")
if not ROOT.is_dir():
    ROOT = Path(__file__).resolve().parents[3] / ".local-models/qa"


@lru_cache(maxsize=1)
def runtime() -> tuple[Any, Any]:
    import onnxruntime as ort
    from tokenizers import Tokenizer

    for name, digest in FILES.items():
        path = ROOT / name
        if not path.is_file() or sha256(path.read_bytes()).hexdigest() != digest:
            raise GenerationUnavailable("local_qa_missing_or_invalid")
    tokenizer = Tokenizer.from_file(str(ROOT / "tokenizer.json"))
    tokenizer.no_padding()
    tokenizer.no_truncation()
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    return tokenizer, ort.InferenceSession(
        str(ROOT / "model.onnx"), opts, providers=["CPUExecutionProvider"]
    )


def select_claim(question: str, evidence: list[dict[str, str]]) -> GroundedModelOutput:
    import numpy as np

    empty = GroundedModelOutput(status="abstained", claims=[])
    tokenizer, model = runtime()
    selected: dict[str, ChatClaim] = {}
    for item in evidence:
        source = item["text"]
        encoded = tokenizer.encode(question, source)
        if len(encoded.ids) > 512:
            return empty
        ids = np.asarray([encoded.ids], dtype=np.int64)
        start, end = [
            out[0]
            for out in model.run(None, {"input_ids": ids, "attention_mask": np.ones_like(ids)})
        ]
        positions = [i for i, seq in enumerate(encoded.sequence_ids) if seq == 1]
        if not positions:
            return empty
        score, i, j = max(
            (start[i] + end[j], i, j)
            for i in positions
            for j in range(i, min(i + 32, positions[-1] + 1))
        )
        # Compare the best contiguous answer span with the model's null answer.
        margin = score - start[0] - end[0]
        if not np.isfinite(margin) or margin < 8:
            continue
        left, right = encoded.offsets[i][0], encoded.offsets[j][1]
        cursor = 0
        for line in statements(source):
            pos = source.index(line, cursor)
            cursor = pos + len(line)
            if pos <= left < right <= cursor:
                if len(line) > 1500:
                    return empty
                selected.setdefault(line, ChatClaim(chunk_id=item["chunk_id"], quote=line))
                break
        else:
            return empty
    if len(selected) != 1:
        return empty
    return GroundedModelOutput(status="answered", claims=list(selected.values()))


class LocalQA:
    resolved_model = "local/tinyroberta-squad2"

    async def generate(
        self, *, question: str, locale: str, evidence: list[dict[str, str]]
    ) -> GroundedModelOutput:
        if (
            locale.split("-")[0].lower() != "en"
            or not re.match(r"^(what|when|where|who|how many|how much)\b", question, re.I)
            or re.search(r"\b(and|or|except|unless|not|compare)\b", question, re.I)
            or question.count("?") > 1
        ):
            return GroundedModelOutput(status="abstained", claims=[])
        try:
            return await asyncio.to_thread(select_claim, question, evidence)
        except Exception:
            raise GenerationUnavailable("local_qa_unavailable") from None

    async def close(self) -> None:
        pass
