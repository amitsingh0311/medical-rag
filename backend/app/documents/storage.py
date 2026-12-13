"""Private local object storage for development deployments."""

from pathlib import Path
from typing import Protocol
from uuid import UUID


class ObjectStorage(Protocol):
    """Opaque-key storage API; callers must authorize before accessing an object."""

    def put(self, key: str, content: bytes) -> None: ...

    def read(self, key: str) -> bytes: ...

    def delete(self, key: str) -> None: ...

    @staticmethod
    def make_key(hospital_id: UUID, object_id: UUID) -> str: ...


class PrivateFilesystemStorage:
    """Store objects outside the web root using hospital and object UUIDs."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    @staticmethod
    def make_key(hospital_id: UUID, object_id: UUID) -> str:
        return f"{hospital_id.hex}/{object_id.hex}"

    def _path(self, key: str) -> Path:
        parts = key.split("/")
        if len(parts) != 2:
            raise ValueError("Invalid object key")
        try:
            UUID(hex=parts[0])
            UUID(hex=parts[1])
        except ValueError:
            raise ValueError("Invalid object key") from None
        path = (self.root / parts[0] / parts[1]).resolve()
        if self.root not in path.parents:
            raise ValueError("Invalid object key")
        return path

    def put(self, key: str, content: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with path.open("xb") as target:
            target.write(content)
        path.chmod(0o600)

    def read(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


class S3CompatibleStorage:
    """Private S3-compatible object store using opaque keys and server-side encryption."""

    def __init__(
        self,
        *,
        bucket: str,
        endpoint_url: str | None = None,
        region_name: str | None = None,
    ) -> None:
        self.bucket = bucket
        self.endpoint_url = endpoint_url
        self.region_name = region_name
        self._client = None

    @property
    def client(self):
        if self._client is None:
            import boto3

            self._client = boto3.client(
                "s3", endpoint_url=self.endpoint_url, region_name=self.region_name
            )
        return self._client

    @staticmethod
    def make_key(hospital_id: UUID, object_id: UUID) -> str:
        return f"{hospital_id.hex}/{object_id.hex}"

    def put(self, key: str, content: bytes) -> None:
        self._validate_key(key)
        self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=content,
            ServerSideEncryption="AES256",
        )

    def read(self, key: str) -> bytes:
        self._validate_key(key)
        response = self.client.get_object(Bucket=self.bucket, Key=key)
        body = response["Body"]
        try:
            return body.read()
        finally:
            body.close()

    def delete(self, key: str) -> None:
        self._validate_key(key)
        self.client.delete_object(Bucket=self.bucket, Key=key)

    @staticmethod
    def _validate_key(key: str) -> None:
        parts = key.split("/")
        if len(parts) != 2:
            raise ValueError("Invalid object key")
        try:
            UUID(hex=parts[0])
            UUID(hex=parts[1])
        except ValueError:
            raise ValueError("Invalid object key") from None


def create_object_storage(
    *,
    root: Path,
    bucket: str | None,
    endpoint_url: str | None,
    region_name: str | None,
) -> ObjectStorage:
    """Use private local storage for development or configured private S3 storage."""

    if bucket:
        return S3CompatibleStorage(
            bucket=bucket,
            endpoint_url=endpoint_url,
            region_name=region_name,
        )
    if endpoint_url:
        raise ValueError("OBJECT_STORAGE_BUCKET is required with OBJECT_STORAGE_ENDPOINT")
    return PrivateFilesystemStorage(root)
