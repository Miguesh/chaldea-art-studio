from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from art_studio import __version__
from art_studio.application.assets import AssetLibrary, Conflict, Missing, require
from art_studio.application.generation import GenerationRequest, ProviderRejected, ProviderUnavailable
from art_studio.application.jobs import Production
from art_studio.domain.models import Category, Review, Source
from art_studio.infrastructure.generation.workflows import read_json
from art_studio.infrastructure.persistence.db import (
    ROOT,
    Asset,
    Assignment,
    Collection,
    ExternalReference,
    Job,
    Media,
    Project,
    Revision,
)
from art_studio.integrations.chaldeai.contract import resolve_assignments
from art_studio.interfaces.api.schemas import (
    AssetEdit,
    AssignmentEdit,
    ExternalId,
    NewAssignment,
    NewCollection,
    NewExternalReference,
    NewProject,
    PublicationEdit,
    ReviewEdit,
    RightsEdit,
    Slug,
)
from art_studio.interfaces.api.serializers import asset_view, job_view, media_view, revision_view, stamp

studio = APIRouter(prefix="/api/v1/studio")
consumers = APIRouter(prefix="/api/v1/consumers")


def session_for(request: Request):
    with request.app.state.db.sessions() as session:
        yield session


DB = Annotated[Session, Depends(session_for)]


def production(request: Request) -> Production:
    return request.app.state.production


def library(request: Request) -> AssetLibrary:
    return request.app.state.library


def commit(session: Session) -> None:
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise Conflict("A record with these identifiers already exists") from exc


@studio.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


@studio.get("/settings")
def settings(request: Request) -> dict[str, Any]:
    runner = production(request)
    assets = library(request)
    config = runner.settings
    system: dict[str, Any]
    models, samplers, schedulers = [], [], []
    try:
        status = runner.provider.stats()
        system = {
            "status": "online",
            "version": status["system"].get("comfyui_version"),
            "devices": [
                {"name": item["name"], "vram_total": item.get("vram_total")}
                for item in status.get("devices", [])
            ],
        }
        try:
            defs = runner.provider.node_info({"CheckpointLoaderSimple", "KSampler"})
            models = defs["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"][0]
            samplers = defs["KSampler"]["input"]["required"]["sampler_name"][0]
            schedulers = defs["KSampler"]["input"]["required"]["scheduler"][0]
        except (KeyError, ProviderUnavailable, ProviderRejected):
            system["discovery_error"] = "ComfyUI model or sampler discovery unavailable"
    except (KeyError, ProviderUnavailable, ProviderRejected):
        system = {"status": "offline", "error": "ComfyUI did not respond to the configured endpoint"}
    with assets.cache_lock:
        cached = assets.usage(assets.cache.root)
    workflows: list[dict[str, Any]] = []
    historical_workflows: list[dict[str, Any]] = []
    for _, template in sorted(runner.registry.templates.items()):
        spec = template.definition
        catalog = historical_workflows if spec.historical else workflows
        catalog.append(
            spec.model_dump(
                include={
                    "id",
                    "version",
                    "title",
                    "family",
                    "category",
                    "graph",
                    "requires_reference",
                    "defaults",
                },
                mode="json",
            )
        )
    return {
        "comfyui": {**system, "url": config.comfyui_base_url},
        "models": models,
        "samplers": samplers,
        "schedulers": schedulers,
        "workflows": workflows,
        "historical_workflows": historical_workflows,
        "profiles": read_json(ROOT / "config" / "model-profiles.json")["profiles"],
        "workflow_families": read_json(ROOT / "config" / "workflow-families.json")["families"],
        "storage": {
            "mode": config.storage_provider,
            "master_and_derivative_bytes": assets.usage(assets.local.root),
            "cache_bytes": cached,
            "cache_budget_bytes": config.cache_budget_mb * 1024 * 1024,
            "private_remote_configured": bool(config.storage_provider == "s3" and config.s3_bucket),
            "publishing_configured": bool(config.publication_bucket),
        },
        "security": {"loopback_only": True, "trusted_workflows_only": True, "worker_concurrency": 1},
    }


@studio.get("/projects")
def projects(session: DB) -> list[dict[str, str]]:
    return [
        {"id": item.id, "title": item.title}
        for item in session.scalars(select(Project).order_by(Project.title))
    ]


@studio.post("/projects", status_code=201)
def create_project(data: NewProject, session: DB) -> dict[str, str]:
    session.add(Project(**data.model_dump()))
    commit(session)
    return data.model_dump()


@studio.get("/collections")
def collections(session: DB) -> list[dict[str, str]]:
    return [
        {"id": item.id, "project_id": item.project_id, "name": item.name, "category": item.category}
        for item in session.scalars(select(Collection).order_by(Collection.name))
    ]


@studio.post("/collections", status_code=201)
def create_collection(data: NewCollection, session: DB) -> dict[str, str]:
    require(session, Project, data.project_id)
    item = Collection(**data.model_dump())
    session.add(item)
    commit(session)
    return {"id": item.id, **data.model_dump()}


def reference_view(item: ExternalReference) -> dict[str, Any]:
    return {
        "id": item.id,
        "category": Category.OFFICIAL,
        "title": item.title,
        "project_id": item.project_id,
        "source_url": item.source_url,
        "provenance": item.provenance,
        "region": item.region,
        "source_entity_id": item.source_entity_id,
        "usage_notes": item.usage_notes,
        "created_at": stamp(item.created_at),
    }


@studio.get("/official-references")
def references(
    session: DB, project_id: Slug | None = None, limit: Annotated[int, Query(ge=1, le=200)] = 100
) -> list[dict[str, Any]]:
    query = select(ExternalReference).order_by(ExternalReference.created_at.desc()).limit(limit)
    if project_id:
        query = query.where(ExternalReference.project_id == project_id)
    return [reference_view(row) for row in session.scalars(query)]


@studio.post("/official-references", status_code=201)
def add_reference(data: NewExternalReference, session: DB) -> dict[str, Any]:
    if data.source_url.username or data.source_url.password:
        raise Conflict("Reference URLs must not contain credentials")
    require(session, Project, data.project_id)
    item = ExternalReference(**data.model_dump(mode="json"))
    session.add(item)
    commit(session)
    return reference_view(item)


@studio.post("/jobs/estimate")
def estimate(data: GenerationRequest, request: Request, session: DB) -> dict[str, Any]:
    return production(request).estimate(session, data)


@studio.get("/jobs")
def jobs(session: DB, limit: Annotated[int, Query(ge=1, le=200)] = 60) -> list[dict[str, Any]]:
    records = session.scalars(select(Job).order_by(Job.created_at.desc()).limit(limit))
    return [job_view(session, item) for item in records]


@studio.post("/jobs", status_code=202)
def create_jobs(data: GenerationRequest, request: Request, session: DB) -> list[dict[str, Any]]:
    queued = production(request).enqueue(session, data)
    commit(session)
    return [job_view(session, item) for item in queued]


@studio.get("/jobs/{job_id}")
def job_detail(job_id: str, session: DB) -> dict[str, Any]:
    return job_view(session, require(session, Job, job_id), True)


@studio.post("/jobs/{job_id}/{action}")
def job_action(job_id: str, action: str, request: Request, session: DB) -> dict[str, Any]:
    runner = production(request)
    with runner.library.lock:
        job = require(session, Job, job_id)
        if action in {"retry", "reconcile"} and "craft_essence" in job.request:
            raise Conflict("Manage retries and reconciliation in the Craft Essence campaign")
        if action == "retry":
            job = runner.retry(session, job)
        elif action == "cancel":
            runner.cancel(job)
        elif action == "reconcile":
            runner.reconcile(job)
        else:
            raise Missing("Unknown job action")
        commit(session)
    return job_view(session, job)


@studio.get("/assets")
def assets(
    session: DB,
    category: Category | None = None,
    review: Review | None = None,
    q: Annotated[str, Query(max_length=180)] = "",
    tag: Annotated[str, Query(max_length=60)] = "",
    favorites: bool = False,
    collection_id: str | None = None,
    project_id: Slug | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 60,
) -> list[dict[str, Any]]:
    query = select(Asset).order_by(Asset.created_at.desc(), Asset.id)
    if category:
        query = query.where(Asset.category == category)
    if favorites:
        query = query.where(Asset.favorite.is_(True))
    if collection_id:
        query = query.where(Asset.collection_id == collection_id)
    if project_id:
        query = query.where(Asset.project_id == project_id)
    if review:
        query = (
            query.join(Revision, Asset.id == Revision.asset_id).where(Revision.review == review).distinct()
        )
    records = session.scalars(query)
    selected = []
    matches = 0
    for item in records:
        haystack = " ".join(
            [item.title, item.description, item.source_entity_id or "", *item.tags]
        ).casefold()
        if (
            q.casefold() not in haystack
            or tag
            and tag.casefold() not in {value.casefold() for value in item.tags}
        ):
            continue
        matches += 1
        if matches <= offset:
            continue
        item_data = asset_view(session, item, detailed=review is not None)
        if review:
            item_data["revisions"] = [rev for rev in item_data["revisions"] if rev["review"] == review]
        selected.append(item_data)
        if len(selected) == limit:
            break
    return selected


@studio.post("/assets/import", status_code=201)
def import_asset(
    request: Request,
    session: DB,
    image: Annotated[UploadFile, File()],
    title: Annotated[str, Form(min_length=1, max_length=160)],
    category: Annotated[Category, Form()],
    source: Annotated[Source, Form()],
    project_id: Annotated[Slug, Form()] = "studio",
    origin: Annotated[str, Form(max_length=3000)] = "",
    source_url: Annotated[str | None, Form(max_length=500, pattern=r"^https?://[^\s]+$")] = None,
    entity_id: Annotated[ExternalId | None, Form()] = None,
    region: Annotated[Slug | None, Form()] = None,
    replacement_id: Annotated[str | None, Form(max_length=36)] = None,
    require_alpha: Annotated[bool, Form()] = False,
) -> dict[str, Any]:
    assets = library(request)
    if source == Source.GENERATED or not title.strip() or (source == Source.OFFICIAL and not origin.strip()):
        raise Conflict("Supply an import title and document the provenance for official artwork")
    payload = image.file.read(assets.settings.max_image_bytes + 1)
    with assets.lock:
        require(session, Project, project_id)
        target = require(session, Asset, replacement_id) if replacement_id else None
        asset, _revision = assets.ingest(
            session,
            payload,
            project_id=project_id,
            category=category,
            title=title.strip(),
            source=source,
            provenance={"origin": origin.strip() or None, "source_url": source_url},
            target=target,
            source_entity_id=entity_id,
            region=region,
            require_alpha=require_alpha,
        )
        commit(session)
    return asset_view(session, asset, True)


@studio.get("/assets/{asset_id}")
def asset_detail(asset_id: str, session: DB) -> dict[str, Any]:
    return asset_view(session, require(session, Asset, asset_id), True)


@studio.patch("/assets/{asset_id}")
def edit_asset(asset_id: str, data: AssetEdit, request: Request, session: DB) -> dict[str, Any]:
    assets = library(request)
    with assets.lock:
        asset = require(session, Asset, asset_id)
        fields = data.model_dump(exclude_unset=True)
        if "collection_id" in fields:
            assets.set_collection(session, asset, fields.pop("collection_id"))
        if data.preferred_revision is not None and not session.scalar(
            select(Revision).where(
                Revision.asset_id == asset_id,
                Revision.number == data.preferred_revision,
            )
        ):
            raise Missing("Revision not found")
        for key, value in fields.items():
            if value is not None or key in {"region", "source_entity_id"}:
                setattr(asset, key, value)
        commit(session)
    return asset_view(session, asset, True)


@studio.post("/assets/{asset_id}/regenerate", status_code=202)
def regenerate(asset_id: str, data: GenerationRequest, request: Request, session: DB) -> list[dict[str, Any]]:
    queued = production(request).enqueue(session, data, require(session, Asset, asset_id))
    commit(session)
    return [job_view(session, item) for item in queued]


@studio.post("/revisions/{revision_id}/review")
def review_revision(revision_id: str, data: ReviewEdit, request: Request, session: DB) -> dict[str, Any]:
    assets = library(request)
    with assets.lock:
        revision = require(session, Revision, revision_id)
        assets.review(session, revision, data.state, data.note)
        commit(session)
    return revision_view(session, revision, True)


@studio.post("/revisions/{revision_id}/rights")
def revision_rights(revision_id: str, data: RightsEdit, request: Request, session: DB) -> dict[str, Any]:
    assets = library(request)
    with assets.lock:
        revision = require(session, Revision, revision_id)
        assets.rights(revision, data.rights, data.evidence)
        commit(session)
    return revision_view(session, revision, True)


@studio.post("/revisions/{revision_id}/publication")
def publication(revision_id: str, data: PublicationEdit, request: Request, session: DB) -> dict[str, Any]:
    assets = library(request)
    with assets.lock:
        revision = require(session, Revision, revision_id)
        assets.set_publication(session, revision, data.publish)
        commit(session)
    return revision_view(session, revision, True)


def media_response(assets: AssetLibrary, media: Media) -> Response:
    headers = {"Cache-Control": "private, no-store", "ETag": f'"{media.sha256}"'}
    path = assets.local.path(media.key)
    if media.local and path.is_file():
        return FileResponse(path, media_type=media.mime, headers=headers)
    return Response(assets.read(media), media_type=media.mime, headers=headers)


@studio.get("/media/{media_id}")
def studio_media(media_id: str, request: Request, session: DB) -> Response:
    return media_response(library(request), require(session, Media, media_id))


@studio.post("/media/{media_id}/{action}")
def storage_action(media_id: str, action: str, request: Request, session: DB) -> dict[str, Any]:
    assets = library(request)
    with assets.lock:
        media = require(session, Media, media_id)
        if action == "sync":
            assets.sync(session, media)
        elif action == "evict":
            assets.evict(session, media)
        elif action == "presign" and media.remote_verified:
            return {"url": assets.private_remote().presign(media.key)}
        else:
            raise Conflict("Storage action is unavailable")
        commit(session)
    return media_view(media)


def assignment_view(item: Assignment) -> dict[str, Any]:
    return {column.name: getattr(item, column.name) for column in Assignment.__table__.columns}


@studio.get("/assignments")
def assignments(session: DB) -> list[dict[str, Any]]:
    return [assignment_view(item) for item in session.scalars(select(Assignment).order_by(Assignment.id))]


@studio.post("/assignments", status_code=201)
def create_assignment(data: NewAssignment, request: Request, session: DB) -> dict[str, Any]:
    with library(request).lock:
        require(session, Project, data.consumer_id)
        revision = require(session, Revision, data.revision_id)
        if revision.review != Review.APPROVED:
            raise Conflict("Only approved revisions are eligible for assignment")
        item = Assignment(**data.model_dump())
        session.add(item)
        commit(session)
    return assignment_view(item)


@studio.patch("/assignments/{assignment_id}")
def edit_assignment(
    assignment_id: str, data: AssignmentEdit, request: Request, session: DB
) -> dict[str, Any]:
    with library(request).lock:
        item = require(session, Assignment, assignment_id)
        if data.active and require(session, Revision, item.revision_id).review != Review.APPROVED:
            raise Conflict("Only approved revisions are eligible for active assignments")
        item.active = data.active
        commit(session)
    return assignment_view(item)


@consumers.get("/{consumer_id}/assets")
def consumer_assets(
    consumer_id: Slug,
    request: Request,
    session: DB,
    entity_type: Slug | None = None,
    entity_id: ExternalId | None = None,
    region: Slug = "global",
    purpose: Slug | None = None,
    edition: Slug | None = None,
) -> dict[str, Any]:
    require(session, Project, consumer_id)
    if bool(entity_type) != bool(entity_id):
        raise Conflict("Specify both entity_type and entity_id")
    return resolve_assignments(
        session,
        library(request),
        consumer_id,
        entity_type=entity_type,
        entity_id=entity_id,
        region=region,
        purpose=purpose,
        edition=edition,
    )


@consumers.get("/{consumer_id}/manifest")
def manifest(consumer_id: Slug, request: Request, session: DB) -> dict[str, Any]:
    require(session, Project, consumer_id)
    return resolve_assignments(session, library(request), consumer_id, published=True)


@consumers.get("/{consumer_id}/media/{media_id}")
def consumer_media(consumer_id: Slug, media_id: str, request: Request, session: DB) -> Response:
    media = require(session, Media, media_id)
    eligible = session.scalar(
        select(Assignment.id)
        .join(Revision, Revision.id == Assignment.revision_id)
        .where(
            Assignment.consumer_id == consumer_id,
            Assignment.revision_id == media.revision_id,
            Assignment.active.is_(True),
            Revision.review == Review.APPROVED,
        )
    )
    if not eligible or media.role == "master":
        raise Missing("Approved derivative not found")
    return media_response(library(request), media)
