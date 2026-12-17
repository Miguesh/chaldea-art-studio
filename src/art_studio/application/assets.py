from pathlib import Path
from threading import RLock
from typing import Any
from urllib.parse import quote

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from art_studio.config import Settings
from art_studio.domain.models import REVIEW_TRANSITIONS, Category, Publication, Review, Rights, Source
from art_studio.infrastructure.imaging.process import process_image
from art_studio.infrastructure.persistence.db import Asset, Collection, Media, ReviewDecision, Revision, ident
from art_studio.infrastructure.storage.providers import (
    LocalStorageProvider,
    S3CompatibleStorageProvider,
    StorageError,
)


class Conflict(ValueError):
    pass


class Missing(ValueError):
    pass


def preferred(session: Session, asset: Asset) -> Revision:
    revision = session.scalar(
        select(Revision).where(Revision.asset_id == asset.id, Revision.number == asset.preferred_revision)
    )
    if revision is None:
        raise Missing("Asset revision unavailable")
    return revision


def require(session: Session, model: type[Any], key: str) -> Any:
    item = session.get(model, key)
    if item is None:
        raise Missing(f"{model.__name__} not found")
    return item


class AssetLibrary:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.local = LocalStorageProvider(settings.data_dir / "objects")
        self.cache = LocalStorageProvider(settings.data_dir / "cache")
        self.remote: S3CompatibleStorageProvider | None = None
        self.public: S3CompatibleStorageProvider | None = None
        self.lock = RLock()
        self.cache_lock = RLock()

    def private_remote(self) -> S3CompatibleStorageProvider:
        if not self.settings.s3_bucket or self.settings.storage_provider != "s3":
            raise Conflict("Private S3 storage is not configured")
        if self.remote is None:
            self.remote = S3CompatibleStorageProvider(self.settings, self.settings.s3_bucket)
        return self.remote

    def ingest(
        self,
        session: Session,
        payload: bytes,
        *,
        project_id: str,
        category: Category,
        title: str,
        source: Source,
        provenance: dict[str, Any],
        job_id: str | None = None,
        target: Asset | None = None,
        source_entity_id: str | None = None,
        region: str | None = None,
        require_alpha: bool = False,
    ) -> tuple[Asset, Revision]:
        if (category == Category.OFFICIAL) != (source == Source.OFFICIAL):
            raise Conflict("Official provenance belongs in the official library")
        if job_id:
            existing = session.scalar(select(Revision).where(Revision.job_id == job_id))
            if existing:
                return require(session, Asset, existing.asset_id), existing
        if target and (
            target.project_id != project_id or target.category != category or target.source_type != source
        ):
            raise Conflict("Replacement must preserve project, category and source type")
        media, palette = process_image(payload, self.settings.max_image_bytes)
        if require_alpha and not media[0].processing["has_transparency"]:
            raise Conflict("This composition layer requires non-opaque pixels")
        asset = target or Asset(
            id=ident(),
            project_id=project_id,
            category=category,
            title=title,
            source_type=source,
            source_entity_id=source_entity_id,
            region=region,
        )
        if not target:
            session.add(asset)
            session.flush()
        number = session.scalar(select(func.max(Revision.number)).where(Revision.asset_id == asset.id)) or 0
        revision = Revision(
            id=ident(),
            asset_id=asset.id,
            number=number + 1,
            job_id=job_id,
            provenance={**provenance, "palette": palette},
            sha256=media[0].sha256,
        )
        session.add(revision)
        session.flush()
        for item in media:
            key = f"{category}/{project_id}/{media[0].sha256}/{item.role}-{item.sha256}.{item.extension}"
            info = self.local.put(key, item.payload, item.mime)
            session.add(
                Media(
                    revision_id=revision.id,
                    role=item.role,
                    key=key,
                    width=item.width,
                    height=item.height,
                    bytes=info.bytes,
                    sha256=info.sha256,
                    mime=item.mime,
                    alpha=item.alpha,
                    processing=item.processing,
                )
            )
        return asset, revision

    def set_collection(self, session: Session, asset: Asset, collection_id: str | None) -> None:
        if collection_id:
            collection: Collection = require(session, Collection, collection_id)
            if collection.project_id != asset.project_id or collection.category != asset.category:
                raise Conflict("Collection belongs to a different project or library")
        asset.collection_id = collection_id

    def review(self, session: Session, revision: Revision, state: Review, note: str | None) -> None:
        if revision.publication == Publication.PUBLISHED:
            raise Conflict("Unpublish the revision before changing its review")
        if state not in REVIEW_TRANSITIONS[Review(revision.review)]:
            raise Conflict("Review transition is not available")
        revision.review = state
        session.add(ReviewDecision(revision_id=revision.id, state=state, note=note))

    def rights(self, revision: Revision, rights: Rights, evidence: str | None) -> None:
        if revision.publication == Publication.PUBLISHED:
            raise Conflict("Unpublish the revision before changing its rights")
        if rights == Rights.DISTRIBUTION and not evidence:
            raise Conflict("Distribution requires explicit rights evidence")
        revision.rights = rights
        revision.rights_evidence = evidence

    def read(self, media: Media) -> bytes:
        local_file = self.local.path(media.key)
        if media.local and local_file.is_file():
            return self.local.read(media.key, media.sha256, media.bytes)
        if not media.remote_verified:
            raise StorageError("Image object unavailable")
        with self.cache_lock:
            cached = self.cache.path(media.key)
            if cached.is_file():
                try:
                    payload = self.cache.read(media.key, media.sha256, media.bytes)
                    cached.touch()
                    return payload
                except StorageError:
                    cached.unlink(missing_ok=True)
            payload = self.private_remote().read(media.key, media.sha256, media.bytes)
            budget = self.settings.cache_budget_mb * 1024 * 1024
            if media.bytes <= budget:
                self.cache.put(media.key, payload, media.mime)
                files = [(file.stat(), file) for file in self.cache.root.rglob("*") if file.is_file()]
                total = sum(stat.st_size for stat, _ in files)
                for stat, path in sorted(files, key=lambda item: item[0].st_mtime):
                    if total <= budget:
                        break
                    path.unlink(missing_ok=True)
                    total -= stat.st_size
            return payload

    def sync(self, session: Session, media: Media) -> None:
        remote = self.private_remote()
        try:
            remote.put(media.key, self.read(media), media.mime)
        except (OSError, StorageError):
            media.sync_error = "Private transfer failed. Retry to resume at the object boundary."
        else:
            for shared in session.scalars(select(Media).where(Media.key == media.key)):
                shared.remote_verified = True
                shared.sync_error = None

    def evict(self, session: Session, media: Media) -> None:
        shared = list(session.scalars(select(Media).where(Media.key == media.key)))
        if any(item.role == "master" or not item.remote_verified for item in shared):
            raise Conflict("Eviction requires all references to be verified remote derivatives")
        self.private_remote().read(media.key, media.sha256, media.bytes)
        self.local.path(media.key).unlink(missing_ok=True)
        for item in shared:
            item.local = False

    def set_publication(self, session: Session, revision: Revision, publish: bool) -> None:
        if publish and (
            revision.review != Review.APPROVED
            or revision.rights != Rights.DISTRIBUTION
            or not revision.rights_evidence
        ):
            raise Conflict("Publication requires approval and verified distribution rights")
        if revision.publication == (Publication.PUBLISHED if publish else Publication.PRIVATE):
            return
        bucket = self.settings.publication_bucket
        if not bucket:
            raise Conflict("A separate publication bucket and CDN must be configured")
        if self.public is None:
            self.public = S3CompatibleStorageProvider(self.settings, bucket, "public, max-age=300")
        derivatives = list(
            session.scalars(select(Media).where(Media.revision_id == revision.id, Media.role != "master"))
        )
        if not derivatives:
            raise Conflict("Publication requires an optimized derivative")
        if publish:
            for media in derivatives:
                if media.remote_verified:
                    self.private_remote().read(media.key, media.sha256, media.bytes)
                else:
                    self.sync(session, media)
                if not media.remote_verified:
                    raise StorageError("Private copy must be verified before publication")
            for media in derivatives:
                key = f"published/{revision.id}/{media.role}-{media.sha256}.webp"
                self.public.put(key, self.read(media), media.mime)
                media.publication_key = key
        else:
            for media in derivatives:
                if media.publication_key:
                    self.public.remove(media.publication_key)
                    media.publication_key = None
        revision.publication = Publication.PUBLISHED if publish else Publication.PRIVATE

    def published_url(self, media: Media) -> str | None:
        if media.publication_key and self.settings.cdn_base_url:
            return f"{self.settings.cdn_base_url}/{quote(media.publication_key)}"
        return None

    @staticmethod
    def usage(path: Path) -> int:
        return sum(
            file.stat().st_size for file in LocalStorageProvider.io_path(path).rglob("*") if file.is_file()
        )
