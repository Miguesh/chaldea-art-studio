from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from art_studio.application.assets import AssetLibrary
from art_studio.domain.models import Publication, Review, Rights, Source
from art_studio.infrastructure.persistence.db import Asset, Assignment, Media, Revision

CONTRACT_VERSION = "1.0"


def resolve_assignments(
    session: Session,
    library: AssetLibrary,
    consumer_id: str,
    *,
    entity_type: str | None = None,
    entity_id: str | None = None,
    region: str = "global",
    purpose: str | None = None,
    edition: str | None = None,
    published: bool = False,
) -> dict[str, Any]:
    query = (
        select(Assignment, Revision, Asset)
        .join(Revision, Revision.id == Assignment.revision_id)
        .join(Asset, Asset.id == Revision.asset_id)
        .where(
            Assignment.consumer_id == consumer_id,
            Assignment.active.is_(True),
            Revision.review == Review.APPROVED,
        )
    )
    if published:
        query = query.where(
            Revision.publication == Publication.PUBLISHED, Revision.rights == Rights.DISTRIBUTION
        )
    if entity_type:
        query = query.where(
            Assignment.entity_type == entity_type,
            Assignment.entity_id == entity_id,
            Assignment.region.in_({region, "global"}),
        )
    if purpose:
        query = query.where(Assignment.purpose == purpose)
    if edition:
        query = query.where(
            (Assignment.edition == edition)
            | ((Asset.source_type == Source.OFFICIAL) & (Assignment.edition == "default"))
        )
    rows = list(session.execute(query.order_by(Assignment.priority.desc(), Assignment.id)))
    if entity_type and edition:
        existing = {(a.purpose, a.entity_id) for a, _, _ in rows if a.edition == edition}
        rows = [
            row
            for row in rows
            if row[0].edition == edition or (row[0].purpose, row[0].entity_id) not in existing
        ]
    if entity_type:
        rows.sort(key=lambda row: row[0].region != region)
    manifest_assets = []
    for assignment, revision, asset in rows:
        media = list(
            session.scalars(
                select(Media).where(Media.revision_id == revision.id).order_by(Media.width, Media.role)
            )
        )
        delivery = []
        for item in media:
            # Approved private consumers may resolve derivatives only. References never leak raw paths.
            if item.role == "master":
                continue
            url = (
                library.published_url(item)
                if published
                else f"/api/v1/consumers/{consumer_id}/media/{item.id}"
            )
            if url:
                delivery.append(
                    {
                        "width": item.width,
                        "height": item.height,
                        "mime": item.mime,
                        "url": url,
                        "bytes": item.bytes,
                        "sha256": item.sha256,
                    }
                )
        if not delivery:
            continue
        provenance = {
            key: revision.provenance[key]
            for key in ("provider", "source_url", "workflow_id", "workflow_version")
            if key in revision.provenance
        }
        manifest_assets.append(
            {
                "asset_id": asset.id,
                "revision_id": revision.id,
                "revision": revision.number,
                "title": asset.title,
                "library": asset.category,
                "official": asset.source_type == Source.OFFICIAL,
                "source_type": asset.source_type,
                "provenance": provenance,
                "rights": revision.rights,
                "assignment_id": assignment.id,
                "entity_type": assignment.entity_type,
                "entity_id": assignment.entity_id,
                "region": assignment.region,
                "purpose": assignment.purpose,
                "edition": assignment.edition,
                "priority": assignment.priority,
                "collection_id": asset.collection_id,
                "media": delivery,
            }
        )
    return {
        "version": CONTRACT_VERSION,
        "consumer_id": consumer_id,
        "editions": sorted({item["edition"] for item in manifest_assets}),
        "assets": manifest_assets,
    }
