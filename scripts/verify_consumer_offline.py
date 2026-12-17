"""Verify a real approved local asset from a SQLite snapshot with ComfyUI unreachable."""

import argparse
import hashlib
import json
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from art_studio.config import Settings
from art_studio.interfaces.api.app import create_app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("consumer")
    parser.add_argument("entity_type")
    parser.add_argument("entity_id")
    parser.add_argument("--offline-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    data = Settings().data_dir
    with tempfile.TemporaryDirectory(prefix="art-studio-offline-") as directory:
        root = Path(directory)
        database_uri = (data / "studio.sqlite3").resolve().as_uri() + "?mode=ro"
        with (
            closing(sqlite3.connect(database_uri, uri=True)) as source,
            closing(sqlite3.connect(root / "studio.sqlite3")) as target,
        ):
            source.backup(target)
            keys = target.execute(
                "SELECT DISTINCT media.key FROM media JOIN assignments "
                "ON assignments.revision_id = media.revision_id "
                "WHERE assignments.consumer_id = ? AND assignments.entity_type = ? "
                "AND assignments.entity_id = ? AND media.role != ?",
                (args.consumer, args.entity_type, args.entity_id, "master"),
            ).fetchall()
        for (key,) in keys:
            relative = Path(key)
            origin = (data / "objects" / relative).resolve()
            if not origin.is_relative_to((data / "objects").resolve()):
                raise SystemExit("Object key resolves outside the local store")
            destination = root / "objects" / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(origin, destination)
        settings = Settings(data_dir=root, comfyui_base_url=args.offline_url)
        with TestClient(
            create_app(settings, worker=False), base_url="http://127.0.0.1", client=("127.0.0.1", 42000)
        ) as client:
            status = client.get("/api/v1/studio/settings")
            status.raise_for_status()
            if status.json()["comfyui"]["status"] != "offline":
                raise SystemExit("The configured test endpoint has to be offline")
            base = f"/api/v1/consumers/{args.consumer}"
            response = client.get(
                f"{base}/assets", params={"entity_type": args.entity_type, "entity_id": args.entity_id}
            )
            response.raise_for_status()
            manifest = response.json()
            if not manifest["assets"]:
                raise SystemExit("No approved local asset was resolved")
            for entry in manifest["assets"]:
                for item in entry["media"]:
                    media = client.get(item["url"])
                    media.raise_for_status()
                    if hashlib.sha256(media.content).hexdigest() != item["sha256"]:
                        raise SystemExit("Offline media checksum mismatch")
            output = {"comfyui": status.json()["comfyui"], "resolved": manifest}
            (data / "offline-verification.json").write_text(json.dumps(output, indent=2), encoding="utf-8")
            print(f"Offline: {len(manifest['assets'])} approved asset(s) resolved and media verified")


if __name__ == "__main__":
    main()
