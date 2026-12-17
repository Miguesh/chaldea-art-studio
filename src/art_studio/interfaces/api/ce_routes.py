import hashlib
import json
from typing import Any, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text

from art_studio.application.assets import Conflict, Missing
from art_studio.application.ce_campaign import CECampaignService
from art_studio.application.essences import EDITION, PURPOSE, Essence, EssenceBrief, VisionError
from art_studio.domain.models import Review
from art_studio.infrastructure.persistence.ce_models import CEAttempt, CEBriefRevision, CEEntry
from art_studio.infrastructure.persistence.db import Asset, Assignment, Job, Media, Revision
from art_studio.integrations.chaldeai.contract import resolve_assignments
from art_studio.interfaces.api.routes import DB
from art_studio.interfaces.api.serializers import job_view, media_view, stamp

ce = APIRouter(prefix="/api/v1/studio/craft-essences")
ce_consumer = APIRouter(prefix="/api/v1/consumers/chalde-ai")


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    catalog_ids: list[int] = Field(min_length=10, max_length=10)


class EntryAction(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal[
        "approve", "reject", "retry", "reconcile", "recover_output", "reanalyze", "regenerate", "skip"
    ]
    note: str | None = Field(None, max_length=1200)
    attempt_id: str | None = Field(None, min_length=1, max_length=80)


class Expansion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    catalog_ids: list[int] = Field(min_length=1, max_length=50)
    confirm_user_approval: bool
    allow_pending_review: bool = False


class BulkReview(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    entries: list[str] = Field(min_length=1, max_length=10)
    action: Literal["approve", "reject"]
    note: str | None = Field(None, max_length=1200)


def service(request: Request) -> CECampaignService:
    return request.app.state.ce_campaign


def get_entry(db: DB, entry_id: str) -> CEEntry:
    entry = db.get(CEEntry, entry_id)
    if entry is None:
        raise Missing("Craft Essence entry not found")
    return entry


def overview(entry: CEEntry) -> dict[str, Any]:
    return {
        "id": entry.id,
        "catalog": entry.source,
        "stage": entry.stage,
        "slot": entry.slot,
        "error": entry.error,
        "updated_at": stamp(entry.updated_at),
    }


@ce.get("")
def status(request: Request, db: DB) -> dict[str, Any]:
    return service(request).summary(db)


@ce.get("/diagnostics")
def diagnostics(request: Request, db: DB) -> dict[str, Any]:
    vision = service(request).vision
    result: dict[str, Any] = {}
    for name, check in (
        ("connection", vision.connection),
        ("model", vision.model),
        ("residency", vision.residency),
    ):
        try:
            result[name] = {"status": "ok", "data": check()}
        except VisionError as exc:
            result[name] = {"status": "unavailable", "error": str(exc)}
    statement = select(CEBriefRevision).order_by(CEBriefRevision.created_at.desc())
    evidence = next((row for row in db.scalars(statement) if not row.provenance.get("edited")), None)
    result["inference"] = (
        {
            "status": "verified",
            "brief_id": evidence.id,
            "recorded_at": stamp(evidence.created_at),
            "provenance": evidence.provenance,
        }
        if evidence
        else {"status": "not_run"}
    )
    return result


@ce.post("/inventory")
def inventory(request: Request, db: DB) -> dict[str, Any]:
    return service(request).discover(db)


@ce.get("/entries")
def entries(
    request: Request,
    db: DB,
    pilot: bool = True,
    stage: str | None = None,
    limit: int = Query(default=600, ge=1, le=1000),
) -> list[dict[str, Any]]:
    rows = service(request).entries(db, selected=pilot)
    return [overview(entry) for entry in rows if not stage or entry.stage == stage][:limit]


@ce.post("/pilot")
def select_pilot(body: Selection, request: Request, db: DB) -> dict[str, Any]:
    service(request).select_pilot(db, body.catalog_ids)
    db.commit()
    return service(request).summary(db)


@ce.post("/run/{action}")
def run(action: Literal["resume", "pause"], request: Request, db: DB) -> dict[str, Any]:
    service(request).control(db, action)
    db.commit()
    return service(request).summary(db)


@ce.post("/expansion")
def expansion(body: Expansion, request: Request, db: DB) -> dict[str, Any]:
    with service(request).runner.library.lock:
        service(request).prepare_expansion(
            db, body.catalog_ids, body.confirm_user_approval, body.allow_pending_review
        )
        db.commit()
    return service(request).summary(db)


@ce.get("/entries/{entry_id}")
def entry_detail(entry_id: str, request: Request, db: DB) -> dict[str, Any]:
    entry = get_entry(db, entry_id)
    brief = service(request).latest_brief(db, entry)
    attempts = list(
        db.scalars(
            select(CEAttempt).where(CEAttempt.entry_id == entry.id).order_by(CEAttempt.created_at.desc())
        )
    )
    history = []
    for attempt in attempts:
        job = db.get(Job, attempt.job_id)
        revision = db.get(Revision, attempt.revision_id) if attempt.revision_id else None
        media = list(db.scalars(select(Media).where(Media.revision_id == revision.id))) if revision else []
        asset = db.get(Asset, revision.asset_id) if revision else None
        history.append(
            {
                "id": attempt.id,
                "job": job_view(db, job) if job else None,
                "revision_id": revision.id if revision else None,
                "asset_id": asset.id if asset else None,
                "review": revision.review if revision else None,
                "publication": revision.publication if revision else None,
                "rights": revision.rights if revision else None,
                "storage": attempt.storage,
                "media": [media_view(item) for item in media],
            }
        )
    return {
        **overview(entry),
        "original_url": f"/api/v1/studio/craft-essences/entries/{entry.id}/original",
        "brief": {"id": brief.id, "number": brief.number, "body": brief.brief, "provenance": brief.provenance}
        if brief
        else None,
        "attempts": history,
    }


@ce.get("/entries/{entry_id}/original")
def original(entry_id: str, request: Request, db: DB) -> Response:
    entry = get_entry(db, entry_id)
    if entry.slot is None:
        raise Missing("Select the identity before loading its original artwork")
    campaign = service(request)
    data, mime = campaign.cache.image(campaign.source, Essence.model_validate(entry.source))
    return Response(data, media_type=mime, headers={"Cache-Control": "private, no-store"})


@ce.put("/entries/{entry_id}/brief")
def edit_brief(entry_id: str, body: EssenceBrief, request: Request, db: DB) -> dict[str, Any]:
    service(request).edit_brief(db, get_entry(db, entry_id), body)
    db.commit()
    return entry_detail(entry_id, request, db)


@ce.post("/entries/{entry_id}/action")
def action(entry_id: str, body: EntryAction, request: Request, db: DB) -> dict[str, Any]:
    with service(request).runner.library.lock:
        service(request).act(db, get_entry(db, entry_id), body.action, body.note, body.attempt_id)
        db.commit()
    return entry_detail(entry_id, request, db)


@ce.post("/review")
def batch_review(body: BulkReview, request: Request, db: DB) -> dict[str, int]:
    unique = set(body.entries)
    with service(request).runner.library.lock:
        for entry_id in unique:
            service(request).act(db, get_entry(db, entry_id), body.action, body.note)
        db.commit()
    return {"reviewed": len(unique)}


@ce_consumer.get("/craft-essence-environments")
def manifest(request: Request, db: DB, public: bool = False, index: bool = False) -> dict[str, Any]:
    if public and index:
        raise Conflict("The coverage index is available for private delivery only")
    if index:
        # The projection, authoritative assignments and inventory must reflect the same read.
        db.execute(text("BEGIN"))
    library = request.app.state.library
    result = resolve_assignments(db, library, "chalde-ai", purpose=PURPOSE, edition=EDITION, published=public)
    assets = [
        item
        for item in result["assets"]
        if item["entity_type"] == "craft_essence" and item["edition"] == EDITION and item["region"] == "NA"
    ]
    for item in assets:
        rows = list(db.scalars(select(Media).where(Media.revision_id == item["revision_id"])))
        sources = {row.sha256 if public else row.id: row for row in rows}
        for variant in item["media"]:
            row = sources[variant["sha256"] if public else variant["url"].rsplit("/", 1)[-1]]
            variant["availability"] = {
                "local": row.local,
                "private_remote_verified": row.remote_verified,
                "published": public,
            }
            if index:
                variant.update(media_id=row.id, role=row.role)
    result = {
        "version": "1.1" if index else "1.0",
        "consumer_id": "chalde-ai",
        "purpose": PURPOSE,
        "edition": EDITION,
        "delivery": "published" if public else "studio-private",
        "assets": assets,
    }
    if index:
        add_coverage(db, service(request), result)
    return result


def add_coverage(db: DB, campaign: CECampaignService, result: dict[str, Any]) -> None:
    campaign.campaign(db)
    inventory = {
        str(entry.catalog_id)
        for entry in campaign.entries(db, selected=True)
        if entry.region == "NA"
        and not entry.source.get("reason")
        and entry.source.get("category") != "experience"
    }
    authoritative = list(
        db.execute(
            select(Assignment.entity_id, Assignment.id, Revision.id)
            .join(Revision, Revision.id == Assignment.revision_id)
            .where(
                Assignment.consumer_id == "chalde-ai",
                Assignment.region == "NA",
                Assignment.entity_type == "craft_essence",
                Assignment.purpose == PURPOSE,
                Assignment.edition == EDITION,
                Assignment.active.is_(True),
                Revision.review == Review.APPROVED,
            )
        ).tuples()
    )
    projected = {(row["entity_id"], row["assignment_id"], row["revision_id"]) for row in result["assets"]}
    assigned = {row[0] for row in authoritative}
    if (
        len(assigned) != len(authoritative)
        or not assigned <= inventory
        or projected != set(authoritative)
        or len(projected) != len(result["assets"])
    ):
        raise Conflict("Private exhibition assignments do not form a complete unique index")
    result["coverage"] = {
        "region": "NA",
        "entity_type": "craft_essence",
        "inventory_count": len(inventory),
        "assigned_count": len(assigned),
        "unassigned": sorted(inventory - assigned),
    }
    encoded = json.dumps(result, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()
    result["digest"] = hashlib.sha256(encoded).hexdigest()
