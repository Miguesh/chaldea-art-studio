import re
from dataclasses import dataclass
from typing import Annotated, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

INSTRUCTION_VERSION = "ce-director-3"
PROFILE = "craft-essence-environment-v1"
EDITION = "exhibition-v1"
PURPOSE = "hero-background"
PILOT_SIZE = 10


class SourceError(RuntimeError):
    pass


class VisionError(RuntimeError):
    pass


class Essence(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    region: Literal["NA"] = "NA"
    catalog_id: int = Field(gt=0)
    number: Annotated[int | None, Field(ge=0)] = None
    name: str = Field(min_length=1, max_length=160)
    rarity: Annotated[int | None, Field(ge=0, le=5)] = None
    category: str = Field(max_length=40)
    catalog_revision: str = Field(min_length=1, max_length=64)
    description: Annotated[str | None, Field(max_length=6000)] = None
    artwork: Annotated[str | None, Field(max_length=450)] = None
    artwork_width: Annotated[int | None, Field(gt=0)] = None
    artwork_height: Annotated[int | None, Field(gt=0)] = None
    artwork_sha256: Annotated[str | None, Field(pattern=r"^[0-9a-f]{64}$")] = None
    existing_background: Annotated[str | None, Field(max_length=96)] = None
    reason: str | None = None


@dataclass(frozen=True)
class Inventory:
    entries: list[Essence]
    copies: int | None


class CraftEssenceSource(Protocol):
    def inventory(self, profile: str | None = None) -> Inventory: ...
    def details(self, entry: Essence) -> Essence: ...
    def artwork(self, entry: Essence) -> bytes: ...


class Observations(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    setting: str
    objects: list[str] = Field(max_length=5)
    materials: list[str] = Field(max_length=5)
    colors: list[str] = Field(max_length=5)
    lighting: str
    composition: str
    depth: str
    background_type: Literal["abstract", "concrete", "mixed", "uncertain"]
    uncertainties: list[str] = Field(max_length=3)


class Direction(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    family: str
    mood: str
    rationale: str
    elements: list[str] = Field(min_length=2, max_length=5)
    palette: list[str] = Field(max_length=5)
    light_direction: str
    perspective: str
    depth_planes: list[str] = Field(min_length=2, max_length=3)
    focal_placement: str
    reserved_space: str
    safe_crop: str


class VisionDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    observations: Observations
    proposal: Direction
    positive_prompt: str = Field(min_length=55, max_length=3500)
    excluded_subjects: list[str] = Field(min_length=1, max_length=8)
    review_flags: list[str] = Field(max_length=3)

    @field_validator("positive_prompt")
    @classmethod
    def environment_only(cls, value: str) -> str:
        if re.search(r"\b(no|without|exclude|excluding)\b", value, re.I):
            raise ValueError("Keep exclusions in the negative prompt")
        if re.search(
            r"\b(1girl|1boy|portrait of|face of|fate/grand order|craft essence|watermark)\b", value, re.I
        ):
            raise ValueError("The positive prompt must describe independent scenery")
        return value


class EssenceBrief(VisionDraft):
    negative_prompt: str = Field(min_length=15, max_length=2200)


@dataclass(frozen=True)
class Analysis:
    brief: EssenceBrief
    evidence: dict[str, Any]


class VisualAnalysisProvider(Protocol):
    def connection(self) -> dict[str, Any]: ...
    def model(self) -> dict[str, Any]: ...
    def analyze(self, entry: Essence, image: bytes) -> Analysis: ...
    def residency(self) -> list[dict[str, Any]]: ...
    def release(self) -> None: ...
