from datetime import datetime
from typing import Any

from sqlalchemy import JSON, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from art_studio.infrastructure.persistence.db import Base, ident, utcnow


class CECampaign(Base):
    __tablename__ = "ce_campaigns"
    id: Mapped[str] = mapped_column(primary_key=True)
    phase: Mapped[str]
    copies: Mapped[int | None]
    error: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class CEEntry(Base):
    __tablename__ = "ce_entries"
    __table_args__ = (UniqueConstraint("campaign_id", "region", "catalog_id"),)
    id: Mapped[str] = mapped_column(primary_key=True, default=ident)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("ce_campaigns.id"), index=True)
    region: Mapped[str]
    catalog_id: Mapped[int]
    source: Mapped[dict[str, Any]] = mapped_column(JSON)
    stage: Mapped[str] = mapped_column(index=True)
    slot: Mapped[int | None]
    error: Mapped[str | None]
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class CEBriefRevision(Base):
    __tablename__ = "ce_briefs"
    __table_args__ = (UniqueConstraint("entry_id", "number"),)
    id: Mapped[str] = mapped_column(primary_key=True, default=ident)
    entry_id: Mapped[str] = mapped_column(ForeignKey("ce_entries.id"), index=True)
    number: Mapped[int]
    brief: Mapped[dict[str, Any]] = mapped_column(JSON)
    provenance: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class CEAttempt(Base):
    __tablename__ = "ce_attempts"
    id: Mapped[str] = mapped_column(primary_key=True, default=ident)
    entry_id: Mapped[str] = mapped_column(ForeignKey("ce_entries.id"), index=True)
    brief_id: Mapped[str] = mapped_column(ForeignKey("ce_briefs.id"))
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), unique=True)
    revision_id: Mapped[str | None] = mapped_column(ForeignKey("revisions.id"))
    storage: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


metadata = Base.metadata
