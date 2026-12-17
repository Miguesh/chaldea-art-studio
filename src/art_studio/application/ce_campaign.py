import hashlib
import json
import secrets
import time
from collections import Counter
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from art_studio.application.assets import Conflict, Missing
from art_studio.application.ce_profile import CEProfile, seal_text_graph, verify_execution
from art_studio.application.essences import (
    EDITION,
    INSTRUCTION_VERSION,
    PILOT_SIZE,
    PROFILE,
    PURPOSE,
    CraftEssenceSource,
    Essence,
    EssenceBrief,
    SourceError,
    VisionError,
    VisualAnalysisProvider,
)
from art_studio.application.generation import MAX_SEED, ProviderRejected, ProviderUnavailable
from art_studio.domain.models import JobState, Review
from art_studio.infrastructure.imaging.ce_cache import EssenceCache
from art_studio.infrastructure.persistence.ce_models import CEAttempt, CEBriefRevision, CECampaign, CEEntry
from art_studio.infrastructure.persistence.db import (
    ROOT,
    Asset,
    Assignment,
    Job,
    Media,
    Project,
    Revision,
    utcnow,
)
from art_studio.infrastructure.storage.providers import StorageError

if TYPE_CHECKING:
    from art_studio.application.jobs import Production

CAMPAIGN_ID = "na-craft-essences"
ACTIVE_PHASES = {"analyzing", "generating"}
REANALYSIS_PENDING = {"reanalysis_queued", "reanalyzing"}
ANALYSIS_PENDING = {"analysis_queued", "analyzing"} | REANALYSIS_PENDING
ERROR_STAGES = {
    "analysis_failed",
    "reanalysis_failed",
    "generation_failed",
    "generation_unknown",
    "sync_failed",
}


class CECampaignService:
    def __init__(
        self,
        production: "Production",
        source: CraftEssenceSource,
        vision: VisualAnalysisProvider,
        cache: EssenceCache,
    ):
        self.runner = production
        self.source = source
        self.vision = vision
        self.cache = cache
        self.profile = CEProfile.model_validate_json(
            (ROOT / "config" / "craft-essence-environment-v1.json").read_bytes()
        )

    def campaign(self, db: Session) -> CECampaign:
        campaign = db.get(CECampaign, CAMPAIGN_ID)
        if not campaign:
            raise Missing("Discover the CHALDE.AI inventory first")
        return campaign

    def entries(self, db: Session, selected: bool = False) -> list[CEEntry]:
        query = select(CEEntry).where(CEEntry.campaign_id == CAMPAIGN_ID)
        if selected:
            query = query.where(CEEntry.slot.is_not(None)).order_by(CEEntry.slot)
        else:
            query = query.order_by(CEEntry.catalog_id)
        return list(db.scalars(query))

    def discover(self, db: Session) -> dict[str, Any]:
        campaign = db.get(CECampaign, CAMPAIGN_ID)
        if campaign and campaign.phase in ACTIVE_PHASES:
            raise Conflict("Pause production before refreshing the source inventory")
        inventory = self.source.inventory(self.runner.settings.ce_source_profile)
        if not campaign:
            campaign = CECampaign(id=CAMPAIGN_ID, phase="prepared")
            db.add(campaign)
            db.flush()
        campaign.copies = inventory.copies
        old = {entry.catalog_id: entry for entry in self.entries(db)}
        current = {item.catalog_id: item for item in inventory.entries}
        for item in inventory.entries:
            entry = old.get(item.catalog_id)
            if not entry:
                db.add(
                    CEEntry(
                        campaign_id=CAMPAIGN_ID,
                        region=item.region,
                        catalog_id=item.catalog_id,
                        source=item.model_dump(mode="json"),
                        stage="available" if not item.reason else "blocked",
                    )
                )
            elif entry.slot is None:
                entry.source = item.model_dump(mode="json")
                entry.stage = "available" if not item.reason else "blocked"
            elif entry.source["catalog_revision"] != item.catalog_revision or item.reason:
                entry.error = "A source change was detected; this entry keeps its pinned revision"
        for ce_id, entry in old.items():
            if ce_id not in current and entry.slot is None:
                entry.source = {**entry.source, "reason": "excluded:not present in current owned inventory"}
                entry.stage = "blocked"
        for ident, title in (("craft_essences", "Craft Essence environments"), ("chalde-ai", "CHALDE.AI")):
            if not db.get(Project, ident):
                db.add(Project(id=ident, title=title))
        db.commit()
        return self.summary(db)

    def select_pilot(self, db: Session, ids: list[int]) -> None:
        campaign = self.campaign(db)
        if campaign.phase in ACTIVE_PHASES or self.entries(db, selected=True):
            raise Conflict("The pilot is already selected")
        if len(ids) != PILOT_SIZE or len(set(ids)) != PILOT_SIZE:
            raise Conflict("Select exactly ten distinct Craft Essences")
        rows = {entry.catalog_id: entry for entry in self.entries(db)}
        if any(ce_id not in rows or rows[ce_id].stage != "available" for ce_id in ids):
            raise Conflict("The pilot can only contain eligible owned identities with full artwork")
        for index, ce_id in enumerate(ids, 1):
            rows[ce_id].slot = index
            rows[ce_id].stage = "analysis_queued"

    def prepare_expansion(
        self, db: Session, ids: list[int], confirmed: bool, allow_pending_review: bool = False
    ) -> None:
        campaign = self.campaign(db)
        selected = self.entries(db, selected=True)
        pilot = [row for row in selected if row.slot is not None and row.slot <= PILOT_SIZE]
        if not confirmed or len(pilot) != PILOT_SIZE or any(row.stage != "approved" for row in pilot):
            raise Conflict("Expansion requires all ten pilot approvals and explicit authorization")
        closed = {"approved", "rejected", "skipped"}
        if allow_pending_review:
            closed.add("review")
        if campaign.phase != "review" or any(row.stage not in closed for row in selected):
            raise Conflict("Finish reviewing the prior batch before staging another")
        if not 1 <= len(ids) <= 50 or len(set(ids)) != len(ids):
            raise Conflict("An authorized expansion can stage at most fifty distinct identities")
        available = {
            row.catalog_id: row for row in self.entries(db) if row.stage == "available" and row.slot is None
        }
        if any(ce_id not in available for ce_id in ids):
            raise Conflict("Expansion identities must be available and unprocessed")
        for number, ce_id in enumerate(ids, max(row.slot or 0 for row in selected) + 1):
            available[ce_id].slot = number
            available[ce_id].stage = "analysis_queued"
        campaign.phase = "prepared"

    def control(self, db: Session, action: str) -> None:
        campaign = self.campaign(db)
        entries = self.entries(db, selected=True)
        if action == "pause":
            campaign.phase = "paused"
            return
        if not entries:
            raise Conflict("Select the ten-entry pilot first")
        if any(entry.stage in ERROR_STAGES for entry in entries):
            raise Conflict("Resolve or explicitly skip the failed stage before resuming")
        campaign.error = None
        if any(entry.stage in ANALYSIS_PENDING for entry in entries):
            campaign.phase = "analyzing"
        elif any(entry.stage in {"brief_ready", "generating", "sync"} for entry in entries):
            campaign.phase = "generating"
        else:
            campaign.phase = "review"

    @staticmethod
    def latest_brief(db: Session, entry: CEEntry) -> CEBriefRevision | None:
        return db.scalar(
            select(CEBriefRevision)
            .where(CEBriefRevision.entry_id == entry.id)
            .order_by(CEBriefRevision.number.desc())
            .limit(1)
        )

    @staticmethod
    def latest_attempt(db: Session, entry: CEEntry) -> CEAttempt | None:
        return db.scalar(
            select(CEAttempt)
            .where(CEAttempt.entry_id == entry.id)
            .order_by(CEAttempt.created_at.desc(), CEAttempt.id.desc())
            .limit(1)
        )

    def save_brief(
        self, db: Session, entry: CEEntry, brief: EssenceBrief, provenance: dict[str, Any]
    ) -> CEBriefRevision:
        old = self.latest_brief(db, entry)
        row = CEBriefRevision(
            entry_id=entry.id,
            number=old.number + 1 if old else 1,
            brief=brief.model_dump(mode="json"),
            provenance=provenance,
        )
        db.add(row)
        db.flush()
        return row

    def edit_brief(self, db: Session, entry: CEEntry, brief: EssenceBrief) -> None:
        old = self.latest_brief(db, entry)
        if not old or entry.stage in ANALYSIS_PENDING | {"generating", "sync"}:
            raise Conflict("Brief editing is unavailable at this stage")
        self.save_brief(db, entry, brief, {**old.provenance, "edited": True, "previous_revision": old.id})

    def analyze(self, db: Session, entry: CEEntry) -> None:
        started = time.perf_counter()
        current = Essence.model_validate(entry.source)
        latest = self.latest_brief(db, entry)
        reanalysis_only = entry.stage in REANALYSIS_PENDING
        facts = self.source.details(current)
        image, _mime = self.cache.image(self.source, facts)
        digest = hashlib.sha256(image).hexdigest()
        model = self.vision.model()
        if (
            latest
            and not reanalysis_only
            and latest.provenance.get("source_sha256") == digest
            and (
                latest.provenance.get("source_revision") == facts.catalog_revision
                and latest.provenance.get("instruction") == INSTRUCTION_VERSION
                and latest.provenance.get("model", {}).get("digest") == model.get("digest")
                and latest.provenance.get("requested_side") == self.runner.settings.ce_vision_side
                and latest.provenance.get("parameters", {}).get("num_ctx")
                == self.runner.settings.ce_vision_context
            )
        ):
            entry.stage = "brief_ready"
            entry.error = None
            return
        entry.stage = "reanalyzing" if reanalysis_only else "analyzing"
        db.commit()
        result = self.vision.analyze(facts, image)
        width, height = result.evidence["preprocessing"]["original_dimensions"]
        entry.source = {
            **facts.model_dump(mode="json"),
            "artwork_sha256": digest,
            "artwork_width": width,
            "artwork_height": height,
        }
        self.save_brief(
            db,
            entry,
            result.brief,
            {
                **result.evidence,
                "source_sha256": digest,
                "source_revision": facts.catalog_revision,
                "source_artwork": facts.artwork,
                "requested_side": self.runner.settings.ce_vision_side,
                "analysis_stage_seconds": round(time.perf_counter() - started, 3),
            },
        )
        entry.stage = "brief_ready"
        if reanalysis_only:
            attempt = self.latest_attempt(db, entry)
            revision = db.get(Revision, attempt.revision_id) if attempt and attempt.revision_id else None
            if revision and revision.review == Review.REJECTED:
                entry.stage = "rejected"
            elif revision and attempt and attempt.storage.get("verified"):
                entry.stage = "review"
            else:
                entry.stage = "brief_held"
        entry.error = None

    def dispatch(self, db: Session, entry: CEEntry) -> None:
        brief = self.latest_brief(db, entry)
        if not brief:
            raise Conflict("A validated visual brief is required")
        last = self.latest_attempt(db, entry)
        if entry.error == "replay" and last and last.brief_id == brief.id:
            original = db.get(Job, last.job_id)
            if not original:
                raise Conflict("The previous attempt is missing")
            job = self.runner.retry(db, original)
            job.request = {
                **job.request,
                "craft_essence": {
                    **job.request["craft_essence"],
                    "graph_sha256": seal_text_graph(job.snapshot),
                },
            }
        else:
            seed = secrets.randbelow(MAX_SEED)
            if last:
                prior_seeds = {
                    row.request.get("seed")
                    for row in db.scalars(
                        select(Job)
                        .join(CEAttempt, CEAttempt.job_id == Job.id)
                        .where(CEAttempt.entry_id == entry.id)
                    )
                }
                while seed in prior_seeds:
                    seed = secrets.randbelow(MAX_SEED)
            baseline = self.runner.registry.get("environment", 1)
            request = self.profile.request(
                entry.source["name"],
                EssenceBrief.model_validate(brief.brief),
                baseline.definition.defaults["negative"],
                seed,
            )
            target = None
            if last and last.revision_id:
                revision = db.get(Revision, last.revision_id)
                target = db.get(Asset, revision.asset_id) if revision else None
            if (
                baseline.definition.requires_reference
                or request.reference_revision_id
                or request.reference_weight
            ):
                raise Conflict("A reference input cannot enter the CE production pipeline")
            job = self.runner.enqueue(db, request, target=target)[0]
            job.request = {
                **job.request,
                "craft_essence": {
                    "profile": PROFILE,
                    "profile_version": self.profile.version,
                    "region": entry.region,
                    "catalog_id": entry.catalog_id,
                    "source_revision": entry.source["catalog_revision"],
                    "source_sha256": brief.provenance["source_sha256"],
                    "brief_id": brief.id,
                    "visual_model": brief.provenance.get("model"),
                    "image_conditioning": False,
                    "graph_sha256": seal_text_graph(job.snapshot),
                },
            }
        db.flush()
        db.add(CEAttempt(entry_id=entry.id, brief_id=brief.id, job_id=job.id))
        entry.stage = "generating"
        entry.error = None

    def synchronize(self, db: Session, entry: CEEntry, attempt: CEAttempt) -> None:
        media = list(db.scalars(select(Media).where(Media.revision_id == attempt.revision_id)))
        if len(media) < 2 or not any(
            item.role == "master"
            and item.mime == "image/png"
            and (item.width, item.height) == (self.profile.width, self.profile.height)
            for item in media
        ):
            raise Conflict("The generated revision has no PNG master and responsive derivatives")
        started = time.perf_counter()
        library = self.runner.library
        if self.runner.settings.storage_provider == "local":
            valid = sum(
                item.local and (info := library.local.head(item.key)) is not None
                and info.bytes == item.bytes and info.sha256 == item.sha256
                for item in media
            )
            attempt.storage = {
                "verified": valid == len(media),
                "provider": "local",
                "verified_files": valid,
                "files": len(media),
                "bytes": sum(item.bytes for item in media),
                "seconds": round(time.perf_counter() - started, 3),
                "verified_at": utcnow().isoformat() + "+00:00" if valid == len(media) else None,
            }
            entry.stage = "review" if valid == len(media) else "sync_failed"
            entry.error = None if valid == len(media) else "Local media failed integrity verification"
            return
        remote = library.private_remote()
        verified = 0
        for item in media:
            if not item.remote_verified:
                self.runner.library.sync(db, item)
            if item.remote_verified:
                info = remote.head(item.key)
                if not info or info.sha256 != item.sha256 or info.bytes != item.bytes:
                    item.sync_error = "Remote object metadata failed integrity verification"
                    item.remote_verified = False
                else:
                    verified += 1
            db.commit()
        if entry.slot == 1 and verified == len(media):
            for item in media:
                recovered = remote.read(item.key, item.sha256, item.bytes)
                remote.put(item.key, recovered, item.mime)
        attempt.storage = {
            "verified": verified == len(media),
            "provider": "s3",
            "verified_files": verified,
            "files": len(media),
            "bytes": sum(item.bytes for item in media),
            "seconds": round(time.perf_counter() - started, 3),
            "verified_at": utcnow().isoformat() + "+00:00" if verified == len(media) else None,
            "first_asset_uncached_read_and_resync": entry.slot == 1 and verified == len(media),
        }
        entry.stage = "review" if verified == len(media) else "sync_failed"
        entry.error = (
            None if verified == len(media) else "Private synchronization failed; local files retained"
        )

    def can_dispatch(self, db: Session, job: Job) -> bool:
        if "craft_essence" not in job.request:
            return True
        campaign = db.get(CECampaign, CAMPAIGN_ID)
        return campaign is not None and campaign.phase == "generating"

    def advance(self) -> bool:
        with self.runner.db.sessions() as db:
            campaign = db.get(CECampaign, CAMPAIGN_ID)
            if not campaign or campaign.phase not in ACTIVE_PHASES:
                return False
            entries = self.entries(db, selected=True)
            entry = None
            fallback = "analysis_failed" if campaign.phase == "analyzing" else "generation_failed"
            try:
                if campaign.phase == "analyzing":
                    entry = next((item for item in entries if item.stage in ANALYSIS_PENDING), None)
                    if entry:
                        if entry.stage in REANALYSIS_PENDING:
                            fallback = "reanalysis_failed"
                        running, pending = self.runner.provider.queue()
                        if running or pending:
                            return False
                        self.analyze(db, entry)
                    else:
                        self.vision.release()
                        campaign.phase = "generating"
                else:
                    entry = next((item for item in entries if item.stage in {"generating", "sync"}), None)
                    if entry:
                        attempt = self.latest_attempt(db, entry)
                        job = db.get(Job, attempt.job_id) if attempt else None
                        if not attempt or not job:
                            raise Conflict("The persisted generation attempt is missing")
                        if job.state == JobState.QUEUED:
                            return False
                        if job.state == JobState.SUCCEEDED:
                            revision = db.scalar(select(Revision).where(Revision.job_id == job.id))
                            if not revision:
                                raise Conflict("Generated revision is missing")
                            attempt.revision_id = revision.id
                            entry.stage = "sync"
                            db.commit()
                            fallback = "sync_failed"
                            self.synchronize(db, entry, attempt)
                        elif job.state == JobState.UNKNOWN:
                            entry.stage = "generation_unknown"
                            entry.error = job.error or "Generation outcome is unknown"
                        else:
                            entry.stage = "generation_failed"
                            entry.error = job.error or f"Generation {job.state}"
                        if entry.stage in ERROR_STAGES:
                            campaign.phase = "paused"
                            campaign.error = entry.error
                    else:
                        entry = next((item for item in entries if item.stage == "brief_ready"), None)
                        if entry:
                            self.vision.release()
                            self.dispatch(db, entry)
                        else:
                            campaign.phase = "review"
            except (
                Conflict,
                OSError,
                ProviderRejected,
                ProviderUnavailable,
                SourceError,
                StorageError,
                VisionError,
            ) as exc:
                if entry:
                    entry.stage = fallback
                    entry.error = str(exc) if not isinstance(exc, OSError) else "Local I/O failed"
                campaign.phase = "paused"
                campaign.error = str(exc) if not isinstance(exc, OSError) else "Local I/O failed"
            db.commit()
            return True

    def act(
        self, db: Session, entry: CEEntry, action: str, note: str | None = None, attempt_id: str | None = None
    ) -> None:
        campaign = self.campaign(db)
        if entry.slot is None:
            raise Conflict("Choose this identity in the pilot before making an editorial decision")
        if action in {"approve", "reject"}:
            self.decide(db, entry, action, note, attempt_id)
            return
        if campaign.phase in ACTIVE_PHASES:
            raise Conflict("Pause the campaign before changing a production stage")
        attempt = self.latest_attempt(db, entry)
        if action == "reconcile" and entry.stage == "generation_unknown" and attempt:
            job = db.get(Job, attempt.job_id)
            if not job:
                raise Conflict("Persisted job is missing")
            self.runner.reconcile(job)
            entry.stage = "generating"
        elif action == "recover_output" and entry.stage == "generation_failed" and attempt:
            job = db.get(Job, attempt.job_id)
            if not job or not job.external_id:
                raise Conflict("No external generation ID is available for recovery")
            history = self.runner.provider.history(job.external_id)
            if history.get("status", {}).get("status_str") != "success":
                raise Conflict("ComfyUI has no completed result for this attempt")
            verify_execution(job.snapshot, job.request["craft_essence"], history)
            job.state, job.error, job.finished_at = JobState.SUBMITTED, None, None
            job.submitted_at = job.submitted_at or utcnow()
            entry.stage, entry.error = "generating", None
        elif action == "retry" and entry.stage in {
            "analysis_failed",
            "reanalysis_failed",
            "generation_failed",
            "sync_failed",
        }:
            previous = entry.stage
            entry.stage = {
                "analysis_failed": "analysis_queued",
                "reanalysis_failed": "reanalysis_queued",
                "generation_failed": "brief_ready",
                "sync_failed": "sync",
            }[previous]
            entry.error = "replay" if previous == "generation_failed" and attempt else None
        elif action == "reanalyze" and entry.stage in {"brief_ready", "brief_held", "review", "rejected"}:
            entry.stage, entry.error = "reanalysis_queued", None
            campaign.phase = "paused"
        elif action == "regenerate" and entry.stage in {"rejected", "brief_held", "approved"}:
            entry.stage, entry.error = "brief_ready", None
            campaign.phase = "paused"
        elif action == "skip" and entry.stage in ERROR_STAGES - {"generation_unknown"} and note:
            entry.stage, entry.error = "skipped", note
        else:
            raise Conflict("The requested action is unavailable at this stage")

    def decide(
        self, db: Session, entry: CEEntry, action: str, note: str | None, attempt_id: str | None = None
    ) -> None:
        attempt = self.latest_attempt(db, entry)
        if (
            entry.stage != "review"
            or not attempt
            or not attempt.storage.get("verified")
            or (self.runner.settings.storage_provider == "s3" and attempt.storage.get("provider") == "local")
            or not attempt.revision_id
        ):
            raise Conflict("A private revision verified in the configured storage is required")
        if attempt_id and attempt.id != attempt_id:
            raise Conflict("The reviewable revision changed. Reload it before making a decision.")
        revision = db.get(Revision, attempt.revision_id)
        if not revision:
            raise Missing("Review revision unavailable")
        if action == "reject" and not note:
            raise Conflict("Record a rejection reason")
        decision = Review.APPROVED if action == "approve" else Review.REJECTED
        if revision.review != decision:
            self.runner.library.review(db, revision, decision, note)
        if decision == Review.APPROVED:
            rows = list(
                db.scalars(
                    select(Assignment).where(
                        Assignment.consumer_id == "chalde-ai",
                        Assignment.entity_type == "craft_essence",
                        Assignment.entity_id == str(entry.catalog_id),
                        Assignment.region == entry.region,
                        Assignment.purpose == PURPOSE,
                        Assignment.edition == EDITION,
                    )
                )
            )
            for row in rows:
                row.active = row.revision_id == revision.id
            if all(row.revision_id != revision.id for row in rows):
                db.add(
                    Assignment(
                        consumer_id="chalde-ai",
                        entity_type="craft_essence",
                        entity_id=str(entry.catalog_id),
                        region=entry.region,
                        purpose=PURPOSE,
                        edition=EDITION,
                        revision_id=revision.id,
                        priority=100,
                    )
                )
            asset = db.get(Asset, revision.asset_id)
            if asset:
                asset.preferred_revision = revision.number
        entry.stage = decision.value

    def summary(self, db: Session) -> dict[str, Any]:
        rows = self.entries(db)
        states = Counter(row.stage for row in rows if row.slot is not None)
        pilot = [row for row in rows if row.slot is not None and row.slot <= PILOT_SIZE]
        reasons = Counter(row.source.get("reason") or "eligible" for row in rows)
        storage = sum(item.storage.get("bytes", 0) for item in db.scalars(select(CEAttempt)))
        settings = self.runner.settings
        campaign = db.get(CECampaign, CAMPAIGN_ID)
        return {
            "id": CAMPAIGN_ID,
            "phase": campaign.phase if campaign else "undiscovered",
            "copies": campaign.copies if campaign else None,
            "identities": len(rows),
            "inventory": dict(reasons),
            "pilot": dict(states),
            "pilot_limit": PILOT_SIZE,
            "remaining": sum(row.stage == "available" and row.slot is None for row in rows),
            "full_production_locked": len(pilot) != PILOT_SIZE
            or any(row.stage != "approved" for row in pilot),
            "production_bytes": storage,
            "storage_warning_gb": [settings.ce_storage_warn_gb, settings.ce_storage_high_gb],
            "storage_warning": storage >= settings.ce_storage_warn_gb * 10**9,
            "error": campaign.error if campaign else None,
            "profile": json.loads(self.profile.model_dump_json()),
        }
