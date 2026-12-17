import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from art_studio.domain.models import Category

Graph = dict[str, dict[str, Any]]
MAX_SEED = 9_007_199_254_740_991
REFERENCE_DIR = "artstudio/references"
REFERENCE_EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
REFERENCE_PATH = re.compile(rf"{REFERENCE_DIR}/[a-f0-9]{{64}}\.(?:png|jpg|webp)")


class ProviderUnavailable(RuntimeError):
    pass


class ProviderRejected(RuntimeError):
    pass


@dataclass(frozen=True)
class Output:
    filename: str
    subfolder: str
    kind: str


class ProgressStream(Protocol):
    def __iter__(self) -> Iterator[tuple[int, int]]: ...
    def close(self) -> None: ...


class GenerationProvider(Protocol):
    def stats(self) -> dict[str, Any]: ...
    def node_info(self, names: set[str]) -> dict[str, Any]: ...
    def submit(self, graph: Graph, prompt_id: str, client_id: str) -> str: ...
    def history(self, prompt_id: str) -> dict[str, Any]: ...
    def queue(self) -> tuple[set[str], set[str]]: ...
    def cancel_pending(self, prompt_id: str) -> None: ...
    def results(self, history: dict[str, Any]) -> list[Output]: ...
    def fetch(self, output: Output) -> bytes: ...
    def upload_reference(self, path: str, payload: bytes, mime: str) -> None: ...
    def progress(self, prompt_id: str, client_id: str) -> ProgressStream: ...


class Brief(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    subject: str = Field("", max_length=500)
    environment: str = Field("", max_length=500)
    style: str = Field("", max_length=500)
    mood: str = Field("", max_length=500)
    lighting: str = Field("", max_length=500)
    composition: str = Field("", max_length=500)
    palette: str = Field("", max_length=500)
    perspective: str = Field("", max_length=500)
    character_position: str = Field("", max_length=500)
    viewport: str = Field("", max_length=500)
    negative_space: str = Field("", max_length=500)
    foreground: str = Field("", max_length=500)
    background: str = Field("", max_length=500)
    narrative: str = Field("", max_length=500)
    excluded: str = Field("", max_length=500)

    def prompts(self, category: Category) -> tuple[str, str]:
        parts = self.model_dump(exclude={"excluded"})
        negative = ["text, watermark, signature, logo", self.excluded]
        if category == Category.ENVIRONMENT:
            negative.append("people, character, portrait, crowd, foreground figure")
        return ", ".join(filter(None, parts.values())), ", ".join(filter(None, negative))


class GenerationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=160)
    project_id: str = Field("studio", min_length=1, max_length=80)
    workflow_id: str = Field("environment", pattern=r"^[a-z0-9][a-z0-9_-]{0,59}$")
    workflow_version: int = Field(1, ge=1)
    checkpoint: str = Field(min_length=1, max_length=240)
    positive: str = Field("", max_length=7000)
    negative: str = Field("", max_length=7000)
    brief: Brief | None = None
    width: int = Field(1216, ge=256, le=1536, multiple_of=64)
    height: int = Field(832, ge=256, le=1536, multiple_of=32)
    steps: int = Field(30, ge=1, le=60)
    cfg: float = Field(5.5, ge=1, le=15)
    sampler: str = Field("dpmpp_2m", max_length=80)
    scheduler: str = Field("karras", max_length=80)
    denoise: float | None = Field(None, ge=0.01, le=1)
    reference_revision_id: UUID | None = None
    reference_weight: float | None = Field(None, gt=0, le=2)
    seed: int | None = Field(None, ge=0, le=MAX_SEED)
    seeds: list[int] = Field(default_factory=list, max_length=32)
    variants: int = Field(1, ge=1, le=32)
    priority: int = Field(0, ge=-10, le=10)
    confirm_batch: bool = False

    @model_validator(mode="after")
    def validate_generation(self) -> "GenerationRequest":
        if not self.positive and (not self.brief or not self.brief.prompts(Category.ENVIRONMENT)[0]):
            raise ValueError("A positive prompt or a structured brief is required")
        if self.width * self.height > 1536 * 1024:
            raise ValueError("Generation exceeds the configured workflow pixel limit")
        if self.seeds and (self.seed is not None or self.variants != 1):
            raise ValueError("Use explicit seeds or a base seed and variant count")
        if len(set(self.seeds)) != len(self.seeds) or any(not 0 <= seed <= MAX_SEED for seed in self.seeds):
            raise ValueError("Explicit seeds must be unique and within the supported range")
        if self.seed is not None and self.seed + self.variants - 1 > MAX_SEED:
            raise ValueError("The seed sequence exceeds the supported range")
        return self
