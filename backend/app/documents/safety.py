"""Upload validation and ClamAV scanning; uploaded bytes remain untrusted."""

from __future__ import annotations

import asyncio
import io
import logging
import socket
import struct
import zipfile
from dataclasses import dataclass
from pathlib import PurePath, PurePosixPath
from typing import Protocol


class UploadSafetyError(ValueError):
    """A file failed an upload validation rule; safe to return to the client."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class ScannerUnavailable(RuntimeError):
    """Malware scanning is not configured or not reachable."""


class MalwareDetected(RuntimeError):
    """ClamAV reported an infected file."""


class FileScanner(Protocol):
    async def scan(self, content: bytes) -> None: ...


@dataclass(frozen=True)
class ValidatedUpload:
    filename: str
    media_type: str
    content: bytes


MAX_DOCX_ENTRIES = 2000
MAX_DOCX_EXPANSION_RATIO = 100
MAX_DOCX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
logger = logging.getLogger("app.documents.safety")


async def scan_upload(
    content: bytes, scanner: FileScanner, *, allow_unscanned: bool = False
) -> None:
    """Scan an upload, or explicitly allow it only for local learning use."""

    if allow_unscanned:
        logger.warning("upload_scan_skipped_learning_mode")
        return
    await scanner.scan(content)


def validate_upload(filename: str, content: bytes, max_bytes: int) -> ValidatedUpload:
    """Validate extension, signature, encoding and DOCX archive limits."""

    safe_name = PurePath(filename.replace("\\", "/")).name
    if not safe_name or len(safe_name) > 255 or any(ord(char) < 32 for char in safe_name):
        raise UploadSafetyError("invalid_filename", "The file name is invalid.")
    if not content:
        raise UploadSafetyError("empty_file", "The uploaded file is empty.")
    if len(content) > max_bytes:
        raise UploadSafetyError("file_too_large", "The uploaded file exceeds the size limit.")

    suffix = PurePath(safe_name).suffix.lower()
    if suffix == ".pdf":
        if not content.startswith(b"%PDF-"):
            raise UploadSafetyError("invalid_file_type", "The file content is not a valid PDF.")
        media_type = "application/pdf"
    elif suffix in {".txt", ".md", ".markdown"}:
        try:
            decoded = content.decode("utf-8-sig", errors="strict")
        except UnicodeDecodeError:
            raise UploadSafetyError(
                "invalid_text_encoding", "Text documents must use UTF-8."
            ) from None
        if "\x00" in decoded:
            raise UploadSafetyError(
                "invalid_text_content", "The text document contains invalid bytes."
            )
        media_type = "text/markdown" if suffix in {".md", ".markdown"} else "text/plain"
    elif suffix == ".docx":
        media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        _validate_docx(content)
    else:
        raise UploadSafetyError(
            "unsupported_file_type", "Only PDF, DOCX, TXT and Markdown are supported."
        )

    return ValidatedUpload(filename=safe_name, media_type=media_type, content=content)


def _validate_docx(content: bytes) -> None:
    if not content.startswith(b"PK\x03\x04"):
        raise UploadSafetyError(
            "invalid_file_type", "The file content is not a valid DOCX document."
        )
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entries = archive.infolist()
            names = {entry.filename for entry in entries}
            if (
                len(entries) > MAX_DOCX_ENTRIES
                or "[Content_Types].xml" not in names
                or "word/document.xml" not in names
                or any(_unsafe_archive_path(name) for name in names)
                or any("vbaproject.bin" in name.lower() for name in names)
                or any(entry.flag_bits & 0x1 for entry in entries)
                or any((entry.external_attr >> 16) & 0o170000 == 0o120000 for entry in entries)
            ):
                raise UploadSafetyError(
                    "unsafe_docx_archive", "The DOCX archive structure is unsafe."
                )
            uncompressed = sum(entry.file_size for entry in entries)
            if (
                uncompressed > MAX_DOCX_UNCOMPRESSED_BYTES
                or uncompressed > max(len(content), 1) * MAX_DOCX_EXPANSION_RATIO
            ):
                raise UploadSafetyError(
                    "unsafe_docx_archive", "The DOCX archive expands beyond safe limits."
                )
    except zipfile.BadZipFile:
        raise UploadSafetyError(
            "invalid_file_type", "The file content is not a valid DOCX document."
        ) from None


def _unsafe_archive_path(name: str) -> bool:
    """Reject empty, absolute, traversal, and drive-qualified ZIP entry names."""

    parts = PurePosixPath(name).parts
    return (
        not name
        or name.startswith(("/", "\\"))
        or "\\" in name
        or not parts
        or ":" in parts[0]
        or ".." in parts
    )


class ClamAvScanner:
    """Stream content to a ClamAV daemon and fail closed on scanner errors."""

    def __init__(self, host: str | None, port: int = 3310, timeout_seconds: float = 15) -> None:
        self.host = host
        self.port = port
        self.timeout_seconds = timeout_seconds

    async def scan(self, content: bytes) -> None:
        if not self.host:
            raise ScannerUnavailable("Malware scanning is not configured")
        try:
            await asyncio.to_thread(self._scan_sync, content)
        except MalwareDetected:
            raise
        except OSError as exc:
            raise ScannerUnavailable("Malware scanner is unavailable") from exc

    def _scan_sync(self, content: bytes) -> None:
        with socket.create_connection(
            (self.host, self.port), timeout=self.timeout_seconds
        ) as client:
            client.settimeout(self.timeout_seconds)
            client.sendall(b"zINSTREAM\0")
            view = memoryview(content)
            for offset in range(0, len(content), 1024 * 1024):
                block = view[offset : offset + 1024 * 1024]
                client.sendall(struct.pack(">I", len(block)))
                client.sendall(block)
            client.sendall(struct.pack(">I", 0))
            response_bytes = bytearray()
            while len(response_bytes) <= 4096 and not response_bytes.endswith((b"\0", b"\n")):
                block = client.recv(1024)
                if not block:
                    break
                response_bytes.extend(block)
        # zINSTREAM uses a NUL terminator. Accept legacy newline replies as well.
        if len(response_bytes) > 4096 or not response_bytes.endswith((b"\0", b"\n")):
            raise ScannerUnavailable("Incomplete malware scanner response")
        response = bytes(response_bytes[:-1]).removesuffix(b"\r")
        if b"\0" in response or b"\n" in response:
            raise ScannerUnavailable("Ambiguous malware scanner response")
        if response.startswith(b"stream: ") and response.endswith(b" FOUND"):
            raise MalwareDetected("ClamAV detected malware")
        if response != b"stream: OK":
            raise ScannerUnavailable("Malware scanner returned an invalid response")
