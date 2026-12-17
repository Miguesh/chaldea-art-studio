"""Opt-in smoke test. Submits one real image to the configured loopback ComfyUI."""

import argparse
import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

from art_studio.config import Settings
from art_studio.interfaces.api.app import create_app

POSITIVE = (
    "Premium hand-painted anime fantasy environment, an ancient moonlit aqueduct opens into a flooded "
    "observatory courtyard, monumental ivory arches and mossy statues receding into the distance, "
    "water mirrors amber lanterns and the soft cyan moon, luminous botanicals and architectural "
    "detail at the edges, violet mountains and a quiet starry sky in the far distance, layered depth, "
    "low eye-level wide establishing shot, open uncluttered stone plaza in the central foreground "
    "for later character placement, teal and muted gold palette, atmospheric perspective, crisp detailed "
    "environment concept art, no characters"
)
NEGATIVE = "human, person, woman, man, character, portrait, crowd, text, logo, watermark, signature, blurry"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--wait", type=int, default=900)
    args = parser.parse_args()
    config = Settings()
    with TestClient(create_app(config), base_url="http://127.0.0.1", client=("127.0.0.1", 42000)) as client:
        configured = client.get("/api/v1/studio/settings")
        configured.raise_for_status()
        info = configured.json()
        if args.checkpoint not in info["models"]:
            raise SystemExit("Checkpoint was not discovered from the real server")
        submitted = client.post(
            "/api/v1/studio/jobs",
            json={
                "title": "Observatorio costero",
                "checkpoint": args.checkpoint,
                "positive": POSITIVE,
                "negative": NEGATIVE,
                "seed": 842061825,
                "width": 1216,
                "height": 832,
                "steps": 30,
                "cfg": 5.5,
                "sampler": "dpmpp_2m",
                "scheduler": "karras",
            },
        )
        if submitted.is_error:
            raise SystemExit(submitted.text)
        job_id = submitted.json()[0]["id"]
        print(f"Real job: {job_id}", flush=True)
        deadline = time.monotonic() + args.wait
        latest = None
        while time.monotonic() < deadline:
            response = client.get(f"/api/v1/studio/jobs/{job_id}")
            response.raise_for_status()
            job = response.json()
            status = (job["state"], job["current_step"], job["total_steps"], job["error"])
            if status != latest:
                print(status, flush=True)
                latest = status
            if job["state"] == "succeeded":
                asset_response = client.get(f"/api/v1/studio/assets/{job['asset_id']}")
                asset_response.raise_for_status()
                asset = asset_response.json()
                for media in asset["revisions"][0]["media"]:
                    import hashlib

                    media_response = client.get(media["url"])
                    media_response.raise_for_status()
                    if hashlib.sha256(media_response.content).hexdigest() != media["sha256"]:
                        raise SystemExit("Asset hash mismatch")
                evidence = Path(config.data_dir) / "generation-verification.json"
                evidence.write_text(
                    json.dumps({"settings": info, "job": job, "asset": asset}, indent=2), encoding="utf-8"
                )
                print(f"Verified actual image and derivatives: {evidence}", flush=True)
                return
            if job["state"] in {"cancelled", "failed", "interrupted", "unknown"}:
                raise SystemExit(f"Actual generation did not complete: {job['error']}")
            time.sleep(1.2)
        raise SystemExit("Wait elapsed; inspect the persisted job before retrying")


if __name__ == "__main__":
    main()
