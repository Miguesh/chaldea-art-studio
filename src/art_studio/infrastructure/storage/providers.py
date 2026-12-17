import hashlib
import os
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from io import BufferedReader
from pathlib import Path
from typing import Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from art_studio.config import Settings

KEY_PART = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,160}\Z")


class StorageError(RuntimeError):
    pass


def validate_key(key: str) -> str:
    parts = key.split("/")
    if not all(KEY_PART.fullmatch(part) and not part.endswith(".") for part in parts):
        raise StorageError("Invalid object key")
    if any(
        part.split(".", 1)[0].upper()
        in {"CON", "PRN", "AUX", "NUL", *(f"{prefix}{i}" for prefix in ("COM", "LPT") for i in range(10))}
        for part in parts
    ):
        raise StorageError("Reserved object key")
    return key


@dataclass(frozen=True)
class ObjectInfo:
    bytes: int
    sha256: str


class StorageProvider(Protocol):
    def put(self, key: str, payload: bytes, mime: str) -> ObjectInfo: ...
    def head(self, key: str) -> ObjectInfo | None: ...
    def read(self, key: str, digest: str, limit: int) -> bytes: ...


class LocalStorageProvider:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.io_path(self.root).mkdir(parents=True, exist_ok=True)

    @staticmethod
    def io_path(path: Path) -> Path:
        if os.name != "nt":
            return path
        absolute = str(path)
        prefix = "\\\\?\\"
        if absolute.startswith(prefix):
            return path
        if absolute.startswith("\\\\"):
            return Path(prefix + "UNC\\" + absolute[2:])
        return Path(prefix + absolute)

    def path(self, key: str) -> Path:
        key = validate_key(key)
        target = self.root.joinpath(*key.split("/")).resolve()
        if not target.is_relative_to(self.root):
            raise StorageError("Object key escapes the storage directory")
        return self.io_path(target)

    def put(self, key: str, payload: bytes, mime: str) -> ObjectInfo:
        digest = hashlib.sha256(payload).hexdigest()
        path = self.path(key)
        if path.is_file() and self.head(key) == ObjectInfo(len(payload), digest):
            return ObjectInfo(len(payload), digest)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
                tmp = Path(handle.name)
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
        return ObjectInfo(len(payload), digest)

    @contextmanager
    def open(self, key: str) -> Iterator[BufferedReader]:
        with self.path(key).open("rb") as handle:
            yield handle

    def head(self, key: str) -> ObjectInfo | None:
        try:
            with self.open(key) as handle:
                return ObjectInfo(
                    os.fstat(handle.fileno()).st_size, hashlib.file_digest(handle, "sha256").hexdigest()
                )
        except FileNotFoundError:
            return None

    def read(self, key: str, digest: str, limit: int) -> bytes:
        with self.open(key) as handle:
            return verified_bytes(handle.read(limit + 1), digest, limit)


def verified_bytes(payload: bytes, digest: str, limit: int) -> bytes:
    if len(payload) != limit or hashlib.sha256(payload).hexdigest() != digest:
        raise StorageError("Object integrity verification failed")
    return payload


class S3CompatibleStorageProvider:
    def __init__(self, settings: Settings, bucket: str, cache_control: str = "private, no-store"):
        access_key = settings.s3_access_key_id
        secret_key = settings.s3_secret_access_key
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            region_name=settings.s3_region,
            config=Config(
                signature_version="s3v4",
                connect_timeout=3,
                read_timeout=20,
                retries={"mode": "standard", "total_max_attempts": 3},
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
            aws_access_key_id=access_key.get_secret_value() if access_key else None,
            aws_secret_access_key=secret_key.get_secret_value() if secret_key else None,
        )
        self.bucket = bucket
        self.cache_control = cache_control

    def put(self, key: str, payload: bytes, mime: str) -> ObjectInfo:
        key = validate_key(key)
        info = ObjectInfo(len(payload), hashlib.sha256(payload).hexdigest())
        try:
            if self.head(key) == info:
                try:
                    self.read(key, info.sha256, info.bytes)
                    return info
                except StorageError:
                    pass
            self.client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=payload,
                ContentType=mime,
                CacheControl=self.cache_control,
                Metadata={"sha256": info.sha256},
            )
        except (ClientError, BotoCoreError) as exc:
            raise StorageError("S3 upload failed") from exc
        self.read(key, info.sha256, info.bytes)
        return info

    def head(self, key: str) -> ObjectInfo | None:
        try:
            result = self.client.head_object(Bucket=self.bucket, Key=validate_key(key))
        except ClientError as exc:
            if exc.response["Error"]["Code"] in {"404", "NoSuchKey", "NotFound"}:
                return None
            raise StorageError("S3 metadata lookup failed") from exc
        except BotoCoreError as exc:
            raise StorageError("S3 metadata lookup failed") from exc
        return ObjectInfo(result.get("ContentLength", 0), result.get("Metadata", {}).get("sha256", ""))

    def read(self, key: str, digest: str, limit: int) -> bytes:
        try:
            result = self.client.get_object(Bucket=self.bucket, Key=validate_key(key))
            body = result["Body"]
            try:
                return verified_bytes(body.read(limit + 1), digest, limit)
            finally:
                body.close()
        except (ClientError, BotoCoreError) as exc:
            raise StorageError("S3 read failed") from exc

    def presign(self, key: str, seconds: int = 300) -> str:
        if not 1 <= seconds <= 900:
            raise StorageError("Invalid expiration")
        try:
            return self.client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self.bucket, "Key": validate_key(key)},
                ExpiresIn=seconds,
            )
        except (ClientError, BotoCoreError) as exc:
            raise StorageError("S3 URL signing failed") from exc

    def remove(self, key: str) -> None:
        try:
            self.client.delete_object(Bucket=self.bucket, Key=validate_key(key))
        except (ClientError, BotoCoreError) as exc:
            raise StorageError("S3 removal failed") from exc
