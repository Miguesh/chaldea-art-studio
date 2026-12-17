from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import JSON, ForeignKey, String, UniqueConstraint, create_engine, event
from sqlalchemy.engine import URL
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from art_studio.domain.models import JobState, Publication, Review, Rights

ROOT = Path(__file__).resolve().parents[4]


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def ident() -> str:
    return str(uuid4())


class Base(DeclarativeBase):
    pass


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    title: Mapped[str]


class Collection(Base):
    __tablename__ = "collections"
    __table_args__ = (UniqueConstraint("project_id", "category", "name"),)
    id: Mapped[str] = mapped_column(primary_key=True, default=ident)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    category: Mapped[str]
    name: Mapped[str]


class ExternalReference(Base):
    __tablename__ = "external_references"
    __table_args__ = (UniqueConstraint("project_id", "source_url", "region"),)
    id: Mapped[str] = mapped_column(primary_key=True, default=ident)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str]
    source_url: Mapped[str]
    provenance: Mapped[str]
    source_entity_id: Mapped[str | None]
    region: Mapped[str]
    usage_notes: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[str] = mapped_column(primary_key=True, default=ident)
    state: Mapped[str] = mapped_column(default=JobState.QUEUED, index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"))
    batch_id: Mapped[str] = mapped_column(index=True)
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id"))
    target_asset_id: Mapped[str | None]
    priority: Mapped[int] = mapped_column(default=0)
    workflow_id: Mapped[str]
    workflow_version: Mapped[int]
    request: Mapped[dict[str, Any]] = mapped_column(JSON)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    external_id: Mapped[str | None] = mapped_column(unique=True)
    current_step: Mapped[int | None]
    total_steps: Mapped[int | None]
    error: Mapped[str | None]
    attempts: Mapped[int] = mapped_column(default=0)
    cancel_requested: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    submitted_at: Mapped[datetime | None]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]


class Asset(Base):
    __tablename__ = "assets"
    id: Mapped[str] = mapped_column(primary_key=True, default=ident)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    collection_id: Mapped[str | None] = mapped_column(ForeignKey("collections.id"))
    category: Mapped[str] = mapped_column(index=True)
    title: Mapped[str]
    description: Mapped[str] = mapped_column(default="")
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    favorite: Mapped[bool] = mapped_column(default=False)
    source_type: Mapped[str]
    source_entity_id: Mapped[str | None]
    region: Mapped[str | None]
    preferred_revision: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Revision(Base):
    __tablename__ = "revisions"
    __table_args__ = (UniqueConstraint("asset_id", "number"),)
    id: Mapped[str] = mapped_column(primary_key=True, default=ident)
    asset_id: Mapped[str] = mapped_column(ForeignKey("assets.id"), index=True)
    number: Mapped[int]
    job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id"), unique=True)
    sha256: Mapped[str] = mapped_column(index=True)
    review: Mapped[str] = mapped_column(default=Review.PENDING, index=True)
    rights: Mapped[str] = mapped_column(default=Rights.UNKNOWN)
    rights_evidence: Mapped[str | None]
    publication: Mapped[str] = mapped_column(default=Publication.PRIVATE)
    provenance: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Media(Base):
    __tablename__ = "media"
    __table_args__ = (UniqueConstraint("revision_id", "role"),)
    id: Mapped[str] = mapped_column(primary_key=True, default=ident)
    revision_id: Mapped[str] = mapped_column(ForeignKey("revisions.id"), index=True)
    role: Mapped[str]
    key: Mapped[str]
    width: Mapped[int]
    height: Mapped[int]
    bytes: Mapped[int]
    sha256: Mapped[str]
    mime: Mapped[str]
    alpha: Mapped[bool]
    processing: Mapped[dict[str, Any]] = mapped_column(JSON)
    local: Mapped[bool] = mapped_column(default=True)
    remote_verified: Mapped[bool] = mapped_column(default=False)
    sync_error: Mapped[str | None]
    publication_key: Mapped[str | None]


class ReviewDecision(Base):
    __tablename__ = "review_decisions"
    id: Mapped[str] = mapped_column(primary_key=True, default=ident)
    revision_id: Mapped[str] = mapped_column(ForeignKey("revisions.id"), index=True)
    state: Mapped[str]
    note: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Assignment(Base):
    __tablename__ = "assignments"
    __table_args__ = (
        UniqueConstraint(
            "consumer_id", "entity_type", "entity_id", "region", "purpose", "edition", "revision_id"
        ),
    )
    id: Mapped[str] = mapped_column(primary_key=True, default=ident)
    consumer_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    entity_type: Mapped[str]
    entity_id: Mapped[str]
    region: Mapped[str]
    purpose: Mapped[str]
    edition: Mapped[str]
    revision_id: Mapped[str] = mapped_column(ForeignKey("revisions.id"), index=True)
    priority: Mapped[int]
    active: Mapped[bool] = mapped_column(default=True)


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(
            URL.create("sqlite", database=str(path.resolve())), connect_args={"timeout": 15}
        )

        @event.listens_for(self.engine, "connect")
        def sqlite_options(connection: Any, _record: Any) -> None:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA journal_mode = WAL")

        self.sessions = sessionmaker(self.engine, expire_on_commit=False)

    def migrate(self) -> None:
        config = Config(str(ROOT / "alembic.ini"))
        config.set_main_option("script_location", str(ROOT / "migrations").replace("%", "%%"))
        with self.engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
