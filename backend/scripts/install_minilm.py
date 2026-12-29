"""Fetch only the pinned weights and tokenizer. Never reads application credentials."""

from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

from app.core.minilm import FILES, REVISION


def main() -> None:
    from argparse import ArgumentParser

    parser = ArgumentParser(description="Install local retrieval or question-answering weights")
    parser.add_argument("--qa", action="store_true", help="Install TinyRoBERTa instead of MiniLM")
    args = parser.parse_args()
    if args.qa:
        from app.rag.local_qa import FILES as qa_files
        from app.rag.local_qa import REVISION as qa_revision

        install(
            "qa",
            f"weakit-v/tinyroberta-squad2-onnx/resolve/{qa_revision}",
            qa_files,
            "onnx/model_quantized.onnx",
        )
    else:
        install(
            "minilm",
            f"sentence-transformers/all-MiniLM-L6-v2/resolve/{REVISION}",
            FILES,
            "onnx/model_quint8_avx2.onnx",
        )


def install(folder: str, repo: str, files: dict[str, str], model: str) -> None:
    root = Path(__file__).resolve().parents[2] / ".local-models" / folder
    root.mkdir(parents=True, exist_ok=True)
    base = f"https://huggingface.co/{repo}"
    for name, digest in files.items():
        target = root / name
        if target.is_file() and sha256(target.read_bytes()).hexdigest() == digest:
            continue
        source = model if name == "model.onnx" else name
        with urlopen(f"{base}/{source}", timeout=90) as response:
            data = response.read(85_000_000)
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"Unexpected digest for {name}")
        with NamedTemporaryFile(dir=root, delete=False) as tmp:
            tmp.write(data)
        Path(tmp.name).replace(target)
    print(f"Verified {folder} tokenizer and weights")


if __name__ == "__main__":
    main()
