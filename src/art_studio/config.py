from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
# Accepted only in explicit container mode. Compose publishes the port on host loopback.
CONTAINER_BIND = "0.0.0.0"  # noqa: S104


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_ignore_empty=True, extra="ignore")

    app_host: str = "127.0.0.1"
    app_container: bool = False
    app_port: Annotated[int, Field(ge=1024, le=65535)] = 8766
    comfyui_base_url: str = "http://127.0.0.1:8188"
    data_dir: Path = Path(".artstudio")
    storage_provider: str = "local"
    s3_endpoint_url: str | None = None
    s3_bucket: str | None = None
    s3_region: str | None = None
    s3_access_key_id: SecretStr | None = None
    s3_secret_access_key: SecretStr | None = None
    publication_bucket: str | None = None
    cdn_base_url: str | None = None
    cache_budget_mb: Annotated[int, Field(ge=0)] = 512
    max_batch: Annotated[int, Field(ge=1, le=32)] = 8
    job_timeout_seconds: Annotated[int, Field(ge=30)] = 1200
    max_image_bytes: Annotated[int, Field(ge=1024, le=100 * 1024 * 1024)] = 32 * 1024 * 1024
    ce_source_url: str = "http://127.0.0.1:8765"
    ce_source_profile: str | None = None
    ce_source_manifest: Path | None = None
    ce_artwork_root: Path | None = None
    ce_source_cache_mb: Annotated[int, Field(ge=0, le=2048)] = 128
    ce_ollama_url: str = "http://127.0.0.1:11434"
    ce_vision_model: str = "qwen3-vl:8b-instruct"
    ce_vision_side: Annotated[int, Field(ge=384, le=1536)] = 640
    ce_vision_context: Annotated[int, Field(ge=4096, le=16384)] = 8192
    ce_storage_warn_gb: Annotated[int, Field(ge=1)] = 5
    ce_storage_high_gb: Annotated[int, Field(ge=1)] = 8

    @field_validator("app_host")
    @classmethod
    def require_loopback(cls, value: str) -> str:
        if value not in LOOPBACK | {CONTAINER_BIND}:
            raise ValueError("Art Studio requires a local host")
        return value

    @field_validator("comfyui_base_url")
    @classmethod
    def validate_comfy(cls, value: str) -> str:
        parsed = urlsplit(value)
        if (
            parsed.scheme != "http"
            or parsed.hostname not in LOOPBACK | {"host.docker.internal"}
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
        ):
            raise ValueError("ComfyUI requires a loopback HTTP base URL")
        _ = parsed.port
        return value.rstrip("/")

    @field_validator("s3_endpoint_url", "cdn_base_url")
    @classmethod
    def validate_https(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Configure an approved HTTPS provider base URL")
        return value.rstrip("/")

    @model_validator(mode="after")
    def validate_storage(self) -> "Settings":
        if not self.app_container and (
            self.app_host not in LOOPBACK
            or urlsplit(self.comfyui_base_url).hostname not in LOOPBACK
        ):
            raise ValueError("Non-loopback listening and Docker host access require APP_CONTAINER")
        if bool(self.ce_source_manifest) != bool(self.ce_artwork_root):
            raise ValueError("Configure both the CE export manifest and its artwork root")
        if self.ce_storage_high_gb < self.ce_storage_warn_gb:
            raise ValueError("The CE high storage threshold must be at least the warning threshold")
        if self.storage_provider not in {"local", "s3"}:
            raise ValueError("Storage provider must be local or s3")
        if self.storage_provider == "s3" and not self.s3_bucket:
            raise ValueError("S3 storage requires a private bucket")
        if bool(self.s3_access_key_id) != bool(self.s3_secret_access_key):
            raise ValueError("Configure both S3 credential fields or the AWS credential chain")
        if self.publication_bucket and (
            self.storage_provider != "s3"
            or self.publication_bucket == self.s3_bucket
            or not self.cdn_base_url
        ):
            raise ValueError("Publication requires a separate S3 bucket and an HTTPS CDN")
        return self
