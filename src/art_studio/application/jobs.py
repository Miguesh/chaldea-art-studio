import logging
import secrets
from datetime import datetime
from threading import Event, Thread
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from art_studio.application.assets import AssetLibrary, Conflict, require
from art_studio.application.ce_profile import seal_text_graph, verify_execution
from art_studio.application.generation import (
    MAX_SEED,
    REFERENCE_DIR,
    REFERENCE_EXTENSIONS,
    GenerationProvider,
    GenerationRequest,
    ProgressStream,
    ProviderRejected,
    ProviderUnavailable,
)
from art_studio.config import Settings
from art_studio.domain.models import Category, JobState, Source
from art_studio.infrastructure.generation.workflows import Registry, WorkflowError, validate
from art_studio.infrastructure.imaging.process import ImageError
from art_studio.infrastructure.persistence.db import (
    Asset,
    Database,
    Job,
    Media,
    Project,
    Revision,
    ident,
    utcnow,
)
from art_studio.infrastructure.storage.providers import StorageError

LOG = logging.getLogger(__name__)
if TYPE_CHECKING:
    from art_studio.application.ce_campaign import CECampaignService
ACTIVE = (JobState.SUBMITTED, JobState.RUNNING)
RETRYABLE = (JobState.FAILED, JobState.CANCELLED, JobState.INTERRUPTED)


def seconds(start: datetime | None, end: datetime | None) -> float | None:
    return round((end - start).total_seconds(), 3) if start is not None and end is not None else None


class Production:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        provider: GenerationProvider,
        registry: Registry,
        library: AssetLibrary,
    ):
        self.settings = settings
        self.ce_campaign: CECampaignService | None = None
        self.db = db
        self.provider = provider
        self.registry = registry
        self.library = library
        self.stop = Event()
        self.thread: Thread | None = None
        self.stream: ProgressStream | None = None
        self.stream_id: str | None = None
        self.last_ws_check: datetime | None = None

    def start(self) -> None:
        self.thread = Thread(target=self.run, daemon=True, name="art-studio-generation")
        self.thread.start()

    def close(self) -> None:
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=45)
        if self.thread and self.thread.is_alive():
            LOG.error("Generation worker did not stop within 45 seconds")
        elif self.stream:
            self.stream.close()

    def estimate(self, session: Session, request: GenerationRequest) -> dict[str, Any]:
        count = len(request.seeds) or request.variants
        recent = list(
            session.scalars(
                select(Job).where(Job.state == JobState.SUCCEEDED).order_by(Job.finished_at.desc()).limit(50)
            )
        )
        comparable = [
            seconds(job.started_at, job.finished_at)
            for job in recent
            if all(
                job.request.get(key) == getattr(request, key)
                for key in (
                    "checkpoint",
                    "width",
                    "height",
                    "steps",
                    "sampler",
                    "scheduler",
                    "workflow_id",
                    "workflow_version",
                    "denoise",
                )
            )
        ]
        durations = [value for value in comparable if value is not None]
        return {
            "images": count,
            "variants": count,
            "max_batch": self.settings.max_batch,
            "confirmation_required": count > 4,
            "duration_seconds": round(count * sum(durations) / len(durations), 1) if durations else None,
            "duration_samples": len(durations),
            "estimated_master_bytes": count * request.width * request.height * 3,
            "storage_basis": "Uncompressed RGB estimate for masters; derivatives excluded",
        }

    def enqueue(self, session: Session, request: GenerationRequest, target: Asset | None = None) -> list[Job]:
        require(session, Project, request.project_id)
        template = self.registry.get(request.workflow_id, request.workflow_version)
        category = template.definition.category
        if target and (
            target.project_id != request.project_id
            or target.category != category
            or target.source_type != Source.GENERATED
        ):
            raise Conflict("Regeneration requires the same project and generated library")
        estimate = self.estimate(session, request)
        count = estimate["images"]
        if count > self.settings.max_batch:
            raise Conflict("Batch exceeds the local production limit")
        if estimate["confirmation_required"] and not request.confirm_batch:
            raise Conflict("Review the batch estimate and confirm submission")
        reference_image = None
        brief_positive, brief_negative = request.brief.prompts(category) if request.brief else ("", "")
        negative = request.negative or brief_negative
        if category == Category.ENVIRONMENT and not negative:
            negative = "person, character, crowd, foreground figure, text, signature, watermark, logo"
        common = request.model_dump(mode="json")
        common.update(positive=request.positive or brief_positive, negative=negative, category=category)
        if template.definition.requires_reference:
            if request.reference_revision_id is None:
                raise Conflict("Select a library revision as the image reference")
            reference = self.pin_reference(session, str(request.reference_revision_id))
            reference_image = reference["provider_path"]
            common.update(
                reference=reference,
                reference_weight=request.reference_weight or template.definition.defaults["reference_weight"],
                denoise=request.denoise or template.definition.defaults["denoise"],
            )
        elif any(
            value is not None
            for value in (request.reference_revision_id, request.reference_weight, request.denoise)
        ):
            raise Conflict("Select a reference workflow to configure image conditioning")
        start = request.seed if request.seed is not None else secrets.randbelow(MAX_SEED - count)
        seeds = request.seeds or [start + offset for offset in range(count)]
        batch_id = ident()
        installed = self.provider.node_info({node["class_type"] for node in template.graph.values()})
        jobs = []
        for seed in seeds:
            job_id = ident()
            data = {**common, "seed": seed}
            graph = template.render(
                {**data, "prefix": f"artstudio/{job_id}/image", "reference_image": reference_image}
            )
            validate(graph, installed)
            job = Job(
                id=job_id,
                batch_id=batch_id,
                project_id=request.project_id,
                priority=request.priority,
                workflow_id=request.workflow_id,
                workflow_version=request.workflow_version,
                request=data,
                snapshot=graph,
                target_asset_id=target.id if target else None,
            )
            session.add(job)
            jobs.append(job)
        return jobs

    @staticmethod
    def pin_reference(session: Session, revision_id: str) -> dict[str, Any]:
        revision: Revision = require(session, Revision, revision_id)
        asset: Asset = require(session, Asset, revision.asset_id)
        media = session.scalar(select(Media).where(Media.revision_id == revision.id, Media.role == "master"))
        if (
            media is None
            or media.mime not in REFERENCE_EXTENSIONS
            or not (media.local or media.remote_verified)
        ):
            raise Conflict("Reference revision has no available master image")
        return {
            "asset_id": asset.id,
            "title": asset.title,
            "revision_id": revision.id,
            "revision": revision.number,
            "media_id": media.id,
            "sha256": media.sha256,
            "width": media.width,
            "height": media.height,
            "mime": media.mime,
            "provider_path": f"{REFERENCE_DIR}/{media.sha256}.{REFERENCE_EXTENSIONS[media.mime]}",
        }

    def stage_reference(self, session: Session, job: Job) -> None:
        paths = [
            node["inputs"]["image"] for node in job.snapshot.values() if node["class_type"] == "LoadImage"
        ]
        if not paths:
            return
        reference = job.request.get("reference")
        if not reference or paths != [reference["provider_path"]]:
            raise WorkflowError("The saved workflow does not match its pinned reference")
        media = session.get(Media, reference["media_id"])
        if (
            media is None
            or media.revision_id != reference["revision_id"]
            or media.role != "master"
            or media.sha256 != reference["sha256"]
            or media.mime != reference["mime"]
        ):
            raise WorkflowError("The pinned reference master is no longer available")
        try:
            payload = self.library.read(media)
        except (OSError, StorageError) as exc:
            raise WorkflowError("Could not read or verify the pinned reference master") from exc
        self.provider.upload_reference(paths[0], payload, media.mime)

    def retry(self, session: Session, job: Job) -> Job:
        if job.state not in RETRYABLE:
            raise Conflict("Retry is available only for confirmed terminal jobs")
        job_id = ident()
        graph = {key: {**node, "inputs": dict(node["inputs"])} for key, node in job.snapshot.items()}
        for node in graph.values():
            if node["class_type"] == "SaveImage":
                node["inputs"]["filename_prefix"] = f"artstudio/{job_id}/image"
        retry = Job(
            id=job_id,
            batch_id=ident(),
            parent_id=job.id,
            project_id=job.project_id,
            target_asset_id=job.target_asset_id,
            priority=job.priority,
            workflow_id=job.workflow_id,
            workflow_version=job.workflow_version,
            request=job.request,
            snapshot=graph,
        )
        session.add(retry)
        return retry

    def cancel(self, job: Job) -> None:
        if job.state == JobState.QUEUED:
            self.finish(job, JobState.CANCELLED)
        elif job.state == JobState.SUBMITTED and job.external_id:
            running, pending = self.provider.queue()
            if job.external_id in running or job.external_id not in pending:
                raise Conflict("Only a pending ComfyUI prompt can be cancelled safely")
            self.provider.cancel_pending(job.external_id)
            job.cancel_requested = True
        else:
            raise Conflict("Only jobs waiting in the local or ComfyUI queue can be cancelled")

    @staticmethod
    def finish(job: Job, state: JobState, error: str | None = None) -> None:
        if job.state != state or job.finished_at is None:
            job.finished_at = utcnow()
        job.state = state
        job.error = error

    def run(self) -> None:
        while not self.stop.is_set():
            try:
                self.tick()
            except Exception:
                # Avoid emitting exception arguments containing paths, prompts or provider internals.
                LOG.error("Generation worker failed a polling cycle")
            self.stop.wait(0.8)

    def tick(self) -> None:
        with self.db.sessions() as session:
            job = session.scalar(select(Job).where(Job.state.in_(ACTIVE)).order_by(Job.created_at))
            if job:
                self.monitor(session, job)
                return
            if self.stream:
                self.stream.close()
                self.stream = None
                self.stream_id = None
            if self.ce_campaign and self.ce_campaign.advance():
                return
            queued = session.scalars(
                select(Job).where(Job.state == JobState.QUEUED).order_by(Job.priority.desc(), Job.created_at)
            )
            job = next(
                (
                    candidate
                    for candidate in queued
                    if not self.ce_campaign or self.ce_campaign.can_dispatch(session, candidate)
                ),
                None,
            )
            if job:
                self.dispatch(session, job)

    def open_progress(self, external_id: str, client_id: str) -> None:
        if self.stream:
            self.stream.close()
        self.stream = self.provider.progress(external_id, client_id)
        self.stream_id = external_id
        self.last_ws_check = utcnow()

    def dispatch(self, session: Session, job: Job) -> None:
        try:
            running, pending = self.provider.queue()
            if running or pending:
                return
            installed = self.provider.node_info({node["class_type"] for node in job.snapshot.values()})
            validate(job.snapshot, installed)
            if job.request.get("craft_essence") and (
                job.workflow_id != "environment"
                or job.workflow_version != 1
                or seal_text_graph(job.snapshot) != job.request["craft_essence"].get("graph_sha256")
            ):
                raise ProviderRejected("Craft Essence snapshot failed the text-only check")
            self.stage_reference(session, job)
        except ProviderUnavailable:
            with self.library.lock:
                session.refresh(job)
                if job.state != JobState.QUEUED:
                    return
                job.attempts += 1
                job.error = "ComfyUI unavailable during preflight"
                if job.attempts >= 3:
                    self.finish(job, JobState.FAILED, job.error)
                session.commit()
            return
        except (WorkflowError, ProviderRejected) as exc:
            with self.library.lock:
                session.refresh(job)
                if job.state == JobState.QUEUED:
                    self.finish(job, JobState.FAILED, str(exc))
                    session.commit()
            return
        with self.library.lock:
            session.refresh(job)
            if job.state != JobState.QUEUED:
                return
            job.external_id = job.id
            job.state = JobState.SUBMITTED
            job.submitted_at = utcnow()
            job.error = None
            session.commit()
        self.open_progress(job.id, job.id)
        try:
            job.external_id = self.provider.submit(job.snapshot, job.id, job.id)
        except ProviderRejected as exc:
            self.finish(job, JobState.FAILED, str(exc))
        except ProviderUnavailable:
            # The server might have accepted the POST. Reconcile the preassigned prompt ID.
            job.error = "Submission unconfirmed; reconciling with ComfyUI"
        session.commit()

    def monitor(self, session: Session, job: Job) -> None:
        external_id = job.external_id
        if not external_id or not job.submitted_at:
            self.finish(job, JobState.UNKNOWN, "Missing submission information")
            session.commit()
            return
        age = (utcnow() - job.submitted_at).total_seconds()
        try:
            history = self.provider.history(external_id)
            if history:
                self.ingest_history(session, job, history)
                return
            running, pending = self.provider.queue()
            if self.stream_id != external_id:
                self.open_progress(external_id, job.id)
            if self.stream:
                for current, maximum in self.stream:
                    job.current_step, job.total_steps = current, maximum
            if self.last_ws_check is None or (utcnow() - self.last_ws_check).total_seconds() >= 30:
                self.open_progress(external_id, job.id)
            if external_id in running:
                job.state = JobState.RUNNING
                job.started_at = job.started_at or utcnow()
                job.error = None
                job.cancel_requested = False
            elif job.cancel_requested and external_id not in pending and job.state == JobState.SUBMITTED:
                # The history lookup precedes the queue snapshot. Check again before finalizing.
                history = self.provider.history(external_id)
                if history:
                    self.ingest_history(session, job, history)
                    return
                self.finish(job, JobState.CANCELLED)
            elif external_id not in pending and age > 30:
                self.finish(
                    job, JobState.UNKNOWN, "Prompt absent from queue and history; reconcile before retrying"
                )
            if job.state in ACTIVE and age > self.settings.job_timeout_seconds:
                self.finish(job, JobState.UNKNOWN, "Monitoring timed out; ComfyUI may still be generating")
        except ProviderUnavailable:
            job.error = "Disconnected from ComfyUI; waiting to reconnect"
            if age > self.settings.job_timeout_seconds:
                self.finish(job, JobState.UNKNOWN, job.error)
        except (ImageError, Conflict, OSError, StorageError, ProviderRejected) as exc:
            session.rollback()
            self.finish(
                job,
                JobState.FAILED,
                str(exc)
                if isinstance(exc, (ImageError, Conflict, ProviderRejected))
                else "Image storage failed",
            )
        session.commit()

    def ingest_history(self, session: Session, job: Job, history: dict[str, Any]) -> None:
        status = history.get("status", {})
        outputs = self.provider.results(history)
        if not outputs:
            messages = status.get("messages", [])
            interrupted = any(entry[0] == "execution_interrupted" for entry in messages if entry)
            kinds = [
                entry[1].get("exception_type")
                for entry in messages
                if len(entry) == 2 and entry[0] == "execution_error" and isinstance(entry[1], dict)
            ]
            detail = next((kind for kind in kinds if isinstance(kind, str) and kind.isidentifier()), None)
            self.finish(
                job,
                JobState.INTERRUPTED if interrupted else JobState.FAILED,
                f"ComfyUI produced no image ({detail})" if detail else "ComfyUI produced no image",
            )
            session.commit()
            return
        if len(outputs) != 1 or outputs[0].subfolder.replace("\\", "/") != f"artstudio/{job.id}":
            raise ProviderRejected("ComfyUI output does not match this job")
        output = outputs[0]
        payload = self.provider.fetch(
            type(output)(output.filename, output.subfolder.replace("\\", "/"), output.kind)
        )
        ce_record = job.request.get("craft_essence")
        if ce_record:
            verify_execution(job.snapshot, ce_record, history)
            if not payload.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ProviderRejected("Craft Essence masters must be PNG")
        with self.library.lock:
            target = session.get(Asset, job.target_asset_id) if job.target_asset_id else None
            self.library.ingest(
                session,
                payload,
                project_id=job.project_id,
                category=Category(job.request["category"]),
                title=job.request["title"],
                source=Source.GENERATED,
                job_id=job.id,
                target=target,
                provenance={
                    "provider": "comfyui",
                    "checkpoint_hash": None,
                    "model_license": None,
                    "loras": [],
                    "workflow_id": job.workflow_id,
                    "workflow_version": job.workflow_version,
                    "parameters": job.request,
                    **({"reference": job.request["reference"]} if "reference" in job.request else {}),
                    **(
                        {"craft_essence": {**ce_record, "executed_graph_verified": True}} if ce_record else {}
                    ),
                    "external_prompt_id": job.external_id,
                    "provider_output": output.filename,
                },
            )
            self.finish(job, JobState.SUCCEEDED)
            session.commit()

    def reconcile(self, job: Job) -> None:
        if job.state != JobState.UNKNOWN or not job.external_id:
            raise Conflict("Only an unknown job with an external prompt ID can be reconciled")
        running, pending = self.provider.queue()
        if job.external_id not in running | pending and not self.provider.history(job.external_id):
            raise Conflict("ComfyUI still has no record of this prompt")
        job.state = JobState.SUBMITTED
        job.finished_at = None
        job.error = None
        job.submitted_at = utcnow()
