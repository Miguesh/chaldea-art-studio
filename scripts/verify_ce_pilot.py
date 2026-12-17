"""Verify the actual selected CE pilot and read its private R2 files without caches."""

import argparse
import hashlib
import json
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from sqlalchemy import select

from art_studio.application.ce_profile import verify_execution
from art_studio.config import Settings
from art_studio.infrastructure.persistence.db import Database, Media
from art_studio.infrastructure.storage.providers import S3CompatibleStorageProvider

API = "/api/v1/studio/craft-essences"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkpoint", type=Path)
    args = parser.parse_args()
    config = Settings()
    if not config.s3_bucket or not config.s3_endpoint_url or config.storage_provider != "s3":
        raise SystemExit("Configure the existing private R2 provider")
    output = config.data_dir / "ce-evidence"
    output.mkdir(exist_ok=True)
    remote = S3CompatibleStorageProvider(config, config.s3_bucket)
    db = Database(config.data_dir / "studio.sqlite3")
    with (
        closing(
            httpx.Client(base_url=f"http://127.0.0.1:{config.app_port}", trust_env=False, timeout=30)
        ) as studio,
        closing(httpx.Client(base_url=config.comfyui_base_url, trust_env=False, timeout=30)) as comfy,
        db.sessions() as session,
    ):
        status = studio.get(API).raise_for_status().json()
        items = studio.get(f"{API}/entries").raise_for_status().json()
        rows = [item for item in items if item["slot"] <= 10]
        if len(rows) != 10 or any(row["stage"] not in {"review", "approved"} for row in rows):
            raise SystemExit("Expected ten completed, privately synchronized pilot entries")
        evidence: dict[str, Any] = {"status": status, "images": []}
        if args.checkpoint:
            with args.checkpoint.open("rb") as handle:
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
            evidence["checked_checkpoint"] = {
                "filename": args.checkpoint.name,
                "sha256": digest,
                "bytes": args.checkpoint.stat().st_size,
            }
        for row in rows:
            detail = studio.get(f"{API}/entries/{row['id']}").raise_for_status().json()
            attempt = detail["attempts"][0]
            job = studio.get(f"/api/v1/studio/jobs/{attempt['job']['id']}").raise_for_status().json()
            provider = (
                comfy.get(f"/history/{job['external_id']}").raise_for_status().json()[job["external_id"]]
            )
            verified_graph = verify_execution(job["snapshot"], job["request"]["craft_essence"], provider)
            original = studio.get(detail["original_url"]).raise_for_status()
            if hashlib.sha256(original.content).hexdigest() != row["catalog"]["artwork_sha256"]:
                raise SystemExit("Original illustration failed end-to-end source integrity")
            proof = []
            for media in session.scalars(
                select(Media)
                .where(Media.revision_id == attempt["revision_id"])
                .order_by(Media.width.desc(), Media.role)
            ):
                head = remote.client.head_object(Bucket=config.s3_bucket, Key=media.key)
                if (head["ContentType"], head["ContentLength"], head["Metadata"].get("sha256")) != (
                    media.mime,
                    media.bytes,
                    media.sha256,
                ):
                    raise SystemExit("R2 object metadata mismatch")
                payload = remote.read(media.key, media.sha256, media.bytes)
                project = output / f"{row['catalog']['catalog_id']}"
                project.mkdir(exist_ok=True)
                extension = "png" if media.role == "master" else "webp"
                filename = project / f"{media.role}.{extension}"
                filename.write_bytes(payload)
                if row["slot"] == 1 and media.role == "master":
                    url = f"{config.s3_endpoint_url}/{quote(config.s3_bucket)}/{quote(media.key, safe='/')}"
                    try:
                        unsigned = studio.get(url)
                        signed = studio.get(remote.presign(media.key, 45))
                    except httpx.RequestError:
                        raise SystemExit("Private access test could not reach the endpoint") from None
                    if (
                        unsigned.is_success
                        or not signed.is_success
                        or hashlib.sha256(signed.content).hexdigest() != media.sha256
                    ):
                        raise SystemExit("Private access test failed")
                    evidence["private_access"] = {
                        "unsigned_status": unsigned.status_code,
                        "signed_status": signed.status_code,
                        "sha256_verified": True,
                    }
                    operations: list[str] = []

                    def observed(model, recorded=operations, **_kwargs):
                        recorded.append(model.name)

                    remote.client.meta.events.register("after-call.s3.*", observed)
                    remote.put(media.key, payload, media.mime)
                    remote.client.meta.events.unregister("after-call.s3.*", observed)
                    if "PutObject" in operations:
                        raise SystemExit(
                            "Idempotence check unexpectedly rewrote the first existing R2 master"
                        )
                    evidence["master_repeat_sync"] = operations
                proof.append(
                    {
                        "role": media.role,
                        "size": media.bytes,
                        "mime": media.mime,
                        "width": media.width,
                        "height": media.height,
                        "sha256": media.sha256,
                        "remote_key": media.key,
                        "recovered": filename.relative_to(output).as_posix(),
                    }
                )
            times = {name: data["timestamp"] for name, data in provider["status"]["messages"]}
            evidence["images"].append(
                {
                    "source": row["catalog"],
                    "review": attempt["review"],
                    "art_studio_asset": attempt["asset_id"],
                    "job": job["id"],
                    "seed": job["request"]["seed"],
                    "snapshot_sha256": verified_graph,
                    "reference_conditioned": False,
                    "qwen": detail["brief"]["provenance"],
                    "brief": detail["brief"]["body"],
                    "storage": attempt["storage"],
                    "media": proof,
                    "seconds_comfyui": (times["execution_success"] - times["execution_start"]) / 1000,
                }
            )
            print(row["slot"], row["catalog"]["name"], len(proof), "verified private objects", flush=True)
        path = output / "pilot-run.json"
        path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(path, flush=True)


if __name__ == "__main__":
    main()
