from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, HttpUrl

from art_studio.domain.models import Category, Review, Rights

Slug = Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[a-z0-9][a-z0-9_-]*$")]
Label = Annotated[str, Field(min_length=1, max_length=120)]
ExternalId = Annotated[str, Field(min_length=1, max_length=160)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class NewProject(Input):
    id: Slug
    title: Label


class NewCollection(Input):
    project_id: Slug = "studio"
    category: Category
    name: Label


class NewExternalReference(Input):
    project_id: Slug = "studio"
    title: Label
    source_url: HttpUrl
    provenance: Annotated[str, Field(min_length=1, max_length=3000)]
    source_entity_id: ExternalId | None = None
    region: Slug = "global"
    usage_notes: str | None = Field(None, max_length=3000)


class AssetEdit(Input):
    title: Label | None = None
    description: Annotated[str, Field(max_length=4000)] | None = None
    tags: list[Annotated[str, Field(min_length=1, max_length=60)]] | None = Field(None, max_length=40)
    collection_id: str | None = Field(None, max_length=36)
    favorite: bool | None = None
    preferred_revision: int | None = Field(None, ge=1)
    source_entity_id: ExternalId | None = None
    region: Slug | None = None


class ReviewEdit(Input):
    state: Review
    note: str | None = Field(None, max_length=2000)


class RightsEdit(Input):
    rights: Rights
    evidence: str | None = Field(None, max_length=3000)


class PublicationEdit(Input):
    publish: bool


class NewAssignment(Input):
    consumer_id: Slug
    entity_type: Slug
    entity_id: ExternalId
    region: Slug = "global"
    purpose: Slug
    edition: Slug = "default"
    revision_id: str = Field(min_length=36, max_length=36)
    priority: int = Field(0, ge=-100, le=100)


class AssignmentEdit(Input):
    active: bool
