"""Read representative real exhibition derivatives from an isolated, empty Studio store."""

import argparse
import json
import socket
import sqlite3
import tempfile
from contextlib import closing
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from time import perf_counter

from fastapi.testclient import TestClient
from PIL import Image

from art_studio.config import Settings
from art_studio.interfaces.api.app import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("ids", type=int, nargs="+")
    args = parser.parse_args()
    source = Settings()
    if source.storage_provider != "s3":
        raise SystemExit("Private S3 configuration is required")
    route = "/api/v1/consumers/chalde-ai/craft-essence-environments"
    with tempfile.TemporaryDirectory(prefix="ce-exhibition-") as directory, socket.socket() as offline:
        root = Path(directory)
        # Bind without listening to reserve a controlled unreachable generation endpoint.
        offline.bind(("127.0.0.1", 0))
        offline_url = f"http://127.0.0.1:{offline.getsockname()[1]}"
        with (
            closing(
                sqlite3.connect(
                    (source.data_dir / "studio.sqlite3").resolve().as_uri() + "?mode=ro", uri=True
                )
            ) as live,
            closing(sqlite3.connect(root / "studio.sqlite3")) as target,
        ):
            live.backup(target)
        config = Settings(
            data_dir=root, cache_budget_mb=0, comfyui_base_url=offline_url, ce_ollama_url=offline_url
        )
        samples = []
        with TestClient(
            create_app(config, worker=False), base_url="http://127.0.0.1", client=("127.0.0.1", 43000)
        ) as client:
            status = client.get("/api/v1/studio/settings").raise_for_status().json()
            if status["comfyui"]["status"] != "offline":
                raise RuntimeError("The isolated ComfyUI endpoint must be unreachable")
            diagnostics = client.get("/api/v1/studio/craft-essences/diagnostics").raise_for_status().json()
            if diagnostics["connection"]["status"] != "unavailable":
                raise RuntimeError("The isolated Ollama endpoint must be unreachable")
            manifest = client.get(route, params={"index": "true"}).raise_for_status().json()
            public = client.get(route, params={"public": "true"}).raise_for_status().json()
            by_id = {int(item["entity_id"]): item for item in manifest["assets"]}
            for catalog_id in dict.fromkeys(args.ids):
                row = by_id[catalog_id]
                for media in row["media"]:
                    if not media["availability"]["private_remote_verified"]:
                        raise RuntimeError("Sample is not marked as verified in private storage")
                    started = perf_counter()
                    response = client.get(media["url"]).raise_for_status()
                    elapsed = round((perf_counter() - started) * 1000, 1)
                    payload = response.content
                    with Image.open(BytesIO(payload)) as image:
                        if image.size != (media["width"], media["height"]) or image.format != "WEBP":
                            raise RuntimeError("Unexpected remote image dimensions or encoding")
                    if (
                        response.headers["content-type"] != media["mime"]
                        or len(payload) != media["bytes"]
                        or sha256(payload).hexdigest() != media["sha256"]
                    ):
                        raise RuntimeError("The remote image failed byte verification")
                    samples.append(
                        {
                            "catalog_id": catalog_id,
                            "revision": row["revision_id"],
                            "width": media["width"],
                            "bytes": len(payload),
                            "milliseconds": elapsed,
                        }
                    )
        if any(path.is_file() for folder in ("objects", "cache") for path in (root / folder).rglob("*")):
            raise RuntimeError("The verification store or read cache contains a local media copy")
    with args.report.open("x", encoding="utf-8") as output:
        json.dump(
            {
                "index": manifest,
                "public_count": len(public["assets"]),
                "ComfyUI": "unreachable",
                "Ollama": "unreachable",
                "remote_only_samples": samples,
            },
            output,
            indent=2,
        )
    print(f"Verified {len(by_id)} indexed identities and {len(samples)} uncached R2 WebPs")


if __name__ == "__main__":
    main()
