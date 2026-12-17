"""Preflight and apply the authorized private NA exhibition approval by exact revision."""

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from art_studio.application.ce_campaign import ACTIVE_PHASES, CAMPAIGN_ID, CECampaignService
from art_studio.application.essences import EDITION, PROFILE, PURPOSE
from art_studio.config import Settings
from art_studio.domain.models import Category, JobState, Publication, Review, Rights, Source
from art_studio.infrastructure.persistence.ce_models import CEEntry
from art_studio.infrastructure.persistence.db import Asset, Assignment, Database, Job, Media, Revision
from art_studio.interfaces.api.app import create_app

NOTE = "User-authorized bulk editorial approval for the private NA Craft Essence exhibition-v1 campaign."
MEDIA = {
    "master": (1536, 864, "image/png"),
    "web-1536": (1536, 864, "image/webp"),
    "web-1080": (1080, 608, "image/webp"),
    "web-320": (320, 180, "image/webp"),
}


def figure_checks(root: Path) -> dict[str, list[dict[str, Any]]]:
    checks: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for journal in sorted((root / "ce-evidence").rglob("control-figuras.jsonl")):
        for line in journal.read_text(encoding="utf-8-sig").splitlines():
            row = json.loads(line)
            checks[row["revision_id"]].append(
                {key: row[key] for key in ("catalog_id", "at", "image_sha256", "result")}
                | {"journal": journal.relative_to(root).as_posix()}
            )
    return checks


def assess(
    db: Session, service: CECampaignService, entry: CEEntry, checks: dict[str, list[dict[str, Any]]]
) -> dict[str, Any]:
    attempt = service.latest_attempt(db, entry)
    revision = db.get(Revision, attempt.revision_id) if attempt and attempt.revision_id else None
    asset = db.get(Asset, revision.asset_id) if revision else None
    job = db.get(Job, attempt.job_id) if attempt else None
    media = (
        {
            item.role: item
            for item in db.scalars(select(Media).where(Media.revision_id == revision.id).order_by(Media.role))
        }
        if revision
        else {}
    )
    active = list(
        db.scalars(
            select(Assignment)
            .where(
                Assignment.consumer_id == "chalde-ai",
                Assignment.entity_type == "craft_essence",
                Assignment.entity_id == str(entry.catalog_id),
                Assignment.region == "NA",
                Assignment.purpose == PURPOSE,
                Assignment.edition == EDITION,
                Assignment.active.is_(True),
            )
            .order_by(Assignment.id)
        )
    )
    issues = []
    if entry.region != "NA" or entry.source.get("reason") or entry.source.get("category") == "experience":
        issues.append("out-of-scope inventory")
    if entry.stage not in {"review", "approved"} or entry.error:
        issues.append("no reviewable current stage")
    provenance = job.request.get("craft_essence", {}) if job else {}
    if (
        not job
        or not attempt
        or job.state != JobState.SUCCEEDED
        or not job.external_id
        or not revision
        or revision.job_id != job.id
        or not asset
        or asset.source_type != Source.GENERATED
        or asset.category != Category.ENVIRONMENT
        or provenance.get("profile") != PROFILE
        or provenance.get("region") != entry.region
        or provenance.get("catalog_id") != entry.catalog_id
        or provenance.get("brief_id") != attempt.brief_id
    ):
        issues.append("generation or provenance does not match current identity")
    expected = Review.PENDING if entry.stage == "review" else Review.APPROVED
    if (
        not revision
        or revision.review != expected
        or revision.publication != Publication.PRIVATE
        or revision.rights not in {Rights.UNKNOWN, Rights.PRIVATE, Rights.DISTRIBUTION}
    ):
        issues.append("review or rights/publication state conflicts with private approval")
    if len(active) > 1 or (
        entry.stage == "approved"
        and (
            not revision
            or not asset
            or not active
            or active[0].revision_id != revision.id
            or asset.preferred_revision != revision.number
        )
    ):
        issues.append("conflicting preferred private assignment")
    if entry.stage == "review" and revision and any(row.revision_id == revision.id for row in active):
        issues.append("pending revision already assigned")
    storage = attempt.storage if attempt else {}
    if (
        storage.get("verified") is not True
        or storage.get("verified_files") != len(MEDIA)
        or storage.get("files") != len(MEDIA)
        or storage.get("bytes") != sum(item.bytes for item in media.values())
        or set(media) != MEDIA.keys()
    ):
        issues.append("required media were not recorded as synchronized")
    for role, item in media.items():
        if (
            (item.width, item.height, item.mime) != MEDIA.get(role)
            or item.bytes <= 0
            or not re.fullmatch(r"[0-9a-f]{64}", item.sha256)
            or not item.remote_verified
            or item.sync_error
            or item.publication_key
            or (role == "master" and revision and item.sha256 != revision.sha256)
        ):
            issues.append(f"invalid recorded integrity for {role}")
        if item.local:
            path = service.runner.library.local.path(item.key)
            if not path.is_file() or path.stat().st_size != item.bytes:
                issues.append(f"local size mismatch for {role}")
    visual = sorted(checks.get(revision.id, []), key=lambda row: row["at"]) if revision else []
    if visual and (
        "web-1080" not in media
        or visual[-1]["catalog_id"] != entry.catalog_id
        or visual[-1]["image_sha256"] != media["web-1080"].sha256
        or visual[-1]["result"] != "clear"
    ):
        issues.append("latest recorded automated figure control does not clear this derivative")
    return {
        "entry": entry.id,
        "catalog_id": entry.catalog_id,
        "region": entry.region,
        "name": entry.source.get("name"),
        "stage": entry.stage,
        "issues": issues,
        "attempt": attempt.id if attempt else None,
        "job": job.id if job else None,
        "job_state": job.state if job else None,
        "storage": storage,
        "asset": asset.id if asset else None,
        "previous_preferred": asset.preferred_revision if asset else None,
        "revision": revision.id if revision else None,
        "revision_number": revision.number if revision else None,
        "review": revision.review if revision else None,
        "rights": revision.rights if revision else None,
        "publication": revision.publication if revision else None,
        "active": [{"id": row.id, "revision": row.revision_id, "priority": row.priority} for row in active],
        "media": [
            {
                "id": item.id,
                "role": item.role,
                "sha256": item.sha256,
                "bytes": item.bytes,
                "width": item.width,
                "height": item.height,
                "mime": item.mime,
                "local": item.local,
                "remote_verified": item.remote_verified,
            }
            for item in media.values()
        ],
        "automated_figure_control": visual,
    }


def write_new(path: Path, data: dict[str, Any]) -> None:
    with path.open("x", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", type=Path, required=True, help="New file in a private directory")
    parser.add_argument("--apply", metavar="PREFLIGHT_SHA256", help="Apply only this unchanged preflight")
    args = parser.parse_args()
    settings = Settings()
    if not (settings.data_dir / "studio.sqlite3").is_file():
        raise SystemExit("Existing Studio database required")
    app = create_app(settings, worker=False)
    database: Database = app.state.db
    service: CECampaignService = app.state.ce_campaign
    checks = figure_checks(settings.data_dir)
    with database.sessions.begin() as db:
        # Reserve the SQLite writer before reading the plan on apply, across Studio processes.
        db.execute(text("BEGIN IMMEDIATE" if args.apply else "BEGIN"))
        campaign = service.campaign(db)
        if campaign.phase in ACTIVE_PHASES:
            raise SystemExit("Campaign production is active")
        entries = service.entries(db, selected=True)
        rows = [assess(db, service, entry, checks) for entry in entries]
        identities = {(row["region"], row["catalog_id"]) for row in rows}
        if not rows or len(identities) != len(rows):
            raise SystemExit("Campaign has an empty or ambiguous selection")
        summary = Counter("exception" if row["issues"] else row["stage"] for row in rows)
        digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
        audit = {
            "campaign": CAMPAIGN_ID,
            "consumer": "chalde-ai",
            "type": "craft_essence",
            "region": "NA",
            "edition": EDITION,
            "purpose": PURPOSE,
            "approval_source": NOTE,
            "plan_sha256": digest,
            "prepared_at": datetime.now(UTC).isoformat(),
            "mode": "apply" if args.apply else "preflight",
            "summary": dict(summary),
            "rows": rows,
        }
        if args.apply and args.apply != digest:
            raise SystemExit("Preflight changed. Capture and inspect a fresh report.")
        write_new(args.audit, audit)
        if args.apply:
            for entry, row in zip(entries, rows, strict=True):
                if not row["issues"] and row["stage"] == "review":
                    service.act(db, entry, "approve", f"{NOTE} Preflight SHA-256 {digest}", row["attempt"])
    print(json.dumps({"plan_sha256": digest, "summary": summary, "mode": audit["mode"]}))


if __name__ == "__main__":
    main()
