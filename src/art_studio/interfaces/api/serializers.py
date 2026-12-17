from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from art_studio.application.assets import preferred
from art_studio.application.jobs import seconds
from art_studio.infrastructure.persistence.db import Asset, Job, Media, ReviewDecision, Revision


def stamp(value: datetime | None) -> str | None:
    return value.replace(tzinfo=UTC).isoformat() if value is not None else None


def media_view(media: Media) -> dict[str, Any]:
    return {
        "id": media.id,
        "role": media.role,
        "url": f"/api/v1/studio/media/{media.id}",
        "width": media.width,
        "height": media.height,
        "bytes": media.bytes,
        "sha256": media.sha256,
        "mime": media.mime,
        "alpha": media.alpha,
        "processing": media.processing,
        "local": media.local,
        "remote_verified": media.remote_verified,
        "sync_error": media.sync_error,
    }


def revision_view(session: Session, revision: Revision, detailed: bool = False) -> dict[str, Any]:
    media = list(
        session.scalars(
            select(Media).where(Media.revision_id == revision.id).order_by(Media.width.desc(), Media.role)
        )
    )
    data = {
        "id": revision.id,
        "number": revision.number,
        "job_id": revision.job_id,
        "review": revision.review,
        "rights": revision.rights,
        "publication": revision.publication,
        "sha256": revision.sha256,
        "created_at": stamp(revision.created_at),
        "provenance": revision.provenance,
        "media": [media_view(item) for item in media],
    }
    if detailed:
        siblings = list(
            session.scalars(
                select(Revision.asset_id)
                .where(Revision.sha256 == revision.sha256, Revision.id != revision.id)
                .distinct()
            )
        )
        decisions = session.scalars(
            select(ReviewDecision)
            .where(ReviewDecision.revision_id == revision.id)
            .order_by(ReviewDecision.created_at)
        )
        data.update(
            rights_evidence=revision.rights_evidence,
            duplicate_asset_ids=siblings,
            decisions=[
                {"state": item.state, "note": item.note, "created_at": stamp(item.created_at)}
                for item in decisions
            ],
        )
    return data


def asset_view(session: Session, asset: Asset, detailed: bool = False) -> dict[str, Any]:
    revisions = (
        list(
            session.scalars(
                select(Revision).where(Revision.asset_id == asset.id).order_by(Revision.number.desc())
            )
        )
        if detailed
        else [preferred(session, asset)]
    )
    return {
        "id": asset.id,
        "title": asset.title,
        "description": asset.description,
        "tags": asset.tags,
        "project_id": asset.project_id,
        "collection_id": asset.collection_id,
        "category": asset.category,
        "source_type": asset.source_type,
        "source_entity_id": asset.source_entity_id,
        "region": asset.region,
        "favorite": asset.favorite,
        "preferred_revision": asset.preferred_revision,
        "created_at": stamp(asset.created_at),
        "revisions": [revision_view(session, revision, detailed) for revision in revisions],
    }


def job_view(session: Session, job: Job, detailed: bool = False) -> dict[str, Any]:
    asset_id = session.scalar(select(Revision.asset_id).where(Revision.job_id == job.id))
    data = {
        "id": job.id,
        "batch_id": job.batch_id,
        "state": job.state,
        "request": job.request,
        "workflow_id": job.workflow_id,
        "workflow_version": job.workflow_version,
        "external_id": job.external_id,
        "error": job.error,
        "attempts": job.attempts,
        "priority": job.priority,
        "asset_id": asset_id,
        "parent_id": job.parent_id,
        "current_step": job.current_step,
        "total_steps": job.total_steps,
        "cancel_requested": job.cancel_requested,
        "created_at": stamp(job.created_at),
        "submitted_at": stamp(job.submitted_at),
        "started_at": stamp(job.started_at),
        "finished_at": stamp(job.finished_at),
        "seconds": seconds(job.started_at, job.finished_at),
        "submitted_to_finished_seconds": seconds(job.submitted_at, job.finished_at),
    }
    if detailed:
        data["snapshot"] = job.snapshot
    return data
