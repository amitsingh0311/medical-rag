"""Safety and private-storage tests for Stage 4 document uploads."""

from __future__ import annotations

import io
import zipfile
from uuid import uuid4

import pytest

from app.documents.safety import (
    ClamAvScanner,
    MalwareDetected,
    ScannerUnavailable,
    UploadSafetyError,
    scan_upload,
    validate_upload,
)
from app.documents.storage import PrivateFilesystemStorage, S3CompatibleStorage


def test_accepts_supported_text_and_pdf_signatures() -> None:
    assert validate_upload("guide.TXT", b"Clinical reference", 100).media_type == "text/plain"
    assert validate_upload("guide.md", b"# Reference", 100).media_type == "text/markdown"
    assert validate_upload("guide.pdf", b"%PDF-1.7\n", 100).media_type == "application/pdf"


def test_learning_mode_can_skip_scanner_only_when_explicitly_enabled() -> None:
    class ScannerMustNotRun:
        async def scan(self, _content: bytes) -> None:
            raise AssertionError("scanner should be skipped in learning mode")

    import asyncio

    asyncio.run(scan_upload(b"synthetic learning file", ScannerMustNotRun(), allow_unscanned=True))


@pytest.mark.parametrize(
    ("filename", "content", "limit", "code"),
    [
        ("guide.exe", b"MZ...", 100, "unsupported_file_type"),
        ("guide.pdf", b"not a pdf", 100, "invalid_file_type"),
        ("guide.txt", b"\xff", 100, "invalid_text_encoding"),
        ("guide.txt", b"secret\x00data", 100, "invalid_text_content"),
        ("guide.md", b"too large", 2, "file_too_large"),
        ("../guide.txt", b"safe text", 100, None),
    ],
)
def test_rejects_invalid_uploads_or_sanitizes_filename(
    filename: str, content: bytes, limit: int, code: str | None
) -> None:
    if code is None:
        assert validate_upload(filename, content, limit).filename == "guide.txt"
    else:
        with pytest.raises(UploadSafetyError) as error:
            validate_upload(filename, content, limit)
        assert error.value.code == code


def _docx_bytes(*, unsafe_path: bool = False) -> bytes:
    target = io.BytesIO()
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<document/>")
        if unsafe_path:
            archive.writestr("../outside.txt", "bad")
    return target.getvalue()


def test_validates_docx_container_and_rejects_traversal() -> None:
    assert validate_upload("guide.docx", _docx_bytes(), 10000).media_type.startswith(
        "application/vnd.openxmlformats-officedocument"
    )
    with pytest.raises(UploadSafetyError, match="structure is unsafe"):
        validate_upload("guide.docx", _docx_bytes(unsafe_path=True), 10000)


def test_private_storage_uses_opaque_scoped_keys_and_rejects_traversal(tmp_path) -> None:
    storage = PrivateFilesystemStorage(tmp_path)
    key = storage.make_key(uuid4(), uuid4())
    storage.put(key, b"private")
    assert storage.read(key) == b"private"
    storage.delete(key)
    with pytest.raises(ValueError, match="Invalid object key"):
        storage.read("../../etc/passwd")


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (b"stream: OK\n", None),
        (b"stream: OK\0", None),
        (b"stream: test FOUND\0", MalwareDetected),
        (b"stream: OK", ScannerUnavailable),
        (b"stream: scanner ERROR\0", ScannerUnavailable),
        (b"invalid OK\0", ScannerUnavailable),
        (b"stream: OK\0stream: OK\0", ScannerUnavailable),
        (b"x" * 4100 + b"\0", ScannerUnavailable),
        (b"stream: malware FOUND\n", MalwareDetected),
        (b"unexpected\n", ScannerUnavailable),
    ],
)
def test_clamav_scanner_handles_fragmented_responses(monkeypatch, response: bytes, error) -> None:
    class FakeSocket:
        def __init__(self) -> None:
            self.parts = [response[:5], response[5:]]

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def settimeout(self, _timeout) -> None:
            return None

        def sendall(self, _content: bytes) -> None:
            return None

        def recv(self, _size: int) -> bytes:
            return self.parts.pop(0) if self.parts else b""

    monkeypatch.setattr(
        "app.documents.safety.socket.create_connection", lambda *_args, **_kwargs: FakeSocket()
    )
    scanner = ClamAvScanner("clamav")
    if error:
        with pytest.raises(error):
            import asyncio

            asyncio.run(scanner.scan(b"file"))
    else:
        import asyncio

        asyncio.run(scanner.scan(b"file"))


def test_s3_storage_uses_encryption_and_opaque_keys() -> None:
    class FakeBody(io.BytesIO):
        def close(self) -> None:
            super().close()

    class FakeClient:
        def __init__(self) -> None:
            self.calls = []

        def put_object(self, **kwargs) -> None:
            self.calls.append(("put", kwargs))

        def get_object(self, **kwargs):
            self.calls.append(("get", kwargs))
            return {"Body": FakeBody(b"private")}

        def delete_object(self, **kwargs) -> None:
            self.calls.append(("delete", kwargs))

    storage = S3CompatibleStorage(bucket="private-bucket")
    client = FakeClient()
    storage._client = client
    key = storage.make_key(uuid4(), uuid4())
    storage.put(key, b"private")
    assert storage.read(key) == b"private"
    storage.delete(key)
    assert client.calls[0][1]["ServerSideEncryption"] == "AES256"
    assert all(call[1]["Key"] == key for call in client.calls)
    with pytest.raises(ValueError, match="Invalid object key"):
        storage.read("../../untrusted")


def test_clean_upload_with_real_clamav() -> None:
    import asyncio
    import os

    port = os.getenv("MEDICAL_RAG_TEST_CLAMAV_PORT")
    if not port:
        pytest.skip("Requires an isolated local ClamAV scanner")
    scanner = ClamAvScanner("127.0.0.1", int(port))
    upload = validate_upload("public-training.txt", b"Synthetic training reference.", 1024)
    asyncio.run(scan_upload(upload.content, scanner, allow_unscanned=False))
