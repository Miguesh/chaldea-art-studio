"""Opt-in validation of both Illustrious presets with a supplied image for V2."""

import argparse
import hashlib
import json
import mimetypes
import time
from pathlib import Path, PurePosixPath
from typing import Any

import httpx

from art_studio.config import Settings


def verified(client: httpx.Client, url: str, digest: str, **kwargs: Any) -> bytes:
    response = client.get(url, **kwargs)
    response.raise_for_status()
    if hashlib.sha256(response.content).hexdigest() != digest:
        raise RuntimeError("Image content differs from the expected SHA-256")
    return response.content


def wait_for_job(client: httpx.Client, job_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    observed = []
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        reply = client.get(f"/api/v1/studio/jobs/{job_id}")
        reply.raise_for_status()
        job = reply.json()
        state = {key: job[key] for key in ("state", "current_step", "total_steps")}
        if not observed or observed[-1] != state:
            observed.append(state)
            print(job_id, state, flush=True)
        if job["state"] == "succeeded":
            return job, observed
        if job["state"] in {"failed", "interrupted", "cancelled", "unknown"}:
            raise RuntimeError(f"Job {job_id}: {job['state']} - {job['error']}")
        time.sleep(0.65)
    raise TimeoutError(f"Job still tracked in the persistent queue: {job_id}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("reference", type=Path)
    args = parser.parse_args()
    config = Settings()
    reference_bytes = args.reference.read_bytes()
    digest = hashlib.sha256(reference_bytes).hexdigest()
    mime = mimetypes.guess_type(args.reference.name)[0] or "application/octet-stream"
    base = f"http://127.0.0.1:{config.app_port}"
    api = "/api/v1/studio"
    with (
        httpx.Client(base_url=base, timeout=20, trust_env=False) as client,
        httpx.Client(base_url=config.comfyui_base_url, timeout=20, trust_env=False) as comfy,
    ):
        settings = client.get(f"{api}/settings")
        settings.raise_for_status()
        catalog = settings.json()["workflows"]
        workflows = {item["version"]: item for item in catalog if item["id"] == "environment"}
        if len(catalog) != 2 or workflows.keys() != {1, 2}:
            raise RuntimeError("The active catalog must expose exactly Illustrious V1 and V2")
        if workflows[1]["requires_reference"] or not workflows[2]["requires_reference"]:
            raise RuntimeError("Only Illustrious V2 must require a reference")
        uploaded = client.post(
            f"{api}/assets/import",
            data={
                "title": "Referencia adjunta · entorno",
                "category": "composition_assets",
                "source": "user_supplied",
                "origin": "Referencia aportada por el usuario",
            },
            files={"image": (args.reference.name, reference_bytes, mime)},
        )
        uploaded.raise_for_status()
        source = uploaded.json()
        revision = source["revisions"][0]
        if revision["sha256"] != digest:
            raise RuntimeError("The registered source differs from the supplied image")
        evidence: dict[str, Any] = {"reference_asset": source, "workflows": workflows, "runs": []}
        for version, title in [
            (1, "Observatorio costero · Illustrious V1"),
            (2, "Observatorio costero · Illustrious V2"),
        ]:
            defaults = workflows[version]["defaults"]
            payload = {
                **defaults,
                "title": title,
                "workflow_id": "environment",
                "workflow_version": version,
            }
            if version == 2:
                payload["reference_revision_id"] = revision["id"]
            accepted = client.post(f"{api}/jobs", json=payload)
            if accepted.is_error:
                raise RuntimeError(accepted.text)
            queued = accepted.json()[0]
            print(f"V{version}: {queued['id']} en cola", flush=True)
            job, observed = wait_for_job(client, queued["id"])
            written = client.get(f"{api}/assets/{job['asset_id']}")
            written.raise_for_status()
            asset = written.json()
            output = asset["revisions"][0]
            for item in output["media"]:
                verified(client, item["url"], item["sha256"])
            history = comfy.get(f"/history/{job['external_id']}")
            history.raise_for_status()
            execution = history.json()[job["external_id"]]
            graph = execution["prompt"][2]
            if (graph["10"]["inputs"]["text"], graph["11"]["inputs"]["text"]) != (
                defaults["positive"],
                defaults["negative"],
            ):
                raise RuntimeError(f"ComfyUI executed different prompts for V{version}")
            if graph["12"]["inputs"]["seed"] != defaults["seed"]:
                raise RuntimeError(f"ComfyUI executed a different seed for V{version}")
            if any(node["class_type"] == "LoadImage" for node in graph.values()) != (version == 2):
                raise RuntimeError(f"Unexpected image input in the V{version} execution")
            if version == 2:
                reference = output["provenance"]["reference"]
                if reference["revision_id"] != revision["id"]:
                    raise RuntimeError("V2 did not register the supplied reference revision")
                path = PurePosixPath(graph["17"]["inputs"]["image"])
                verified(
                    comfy,
                    "/view",
                    digest,
                    params={"filename": path.name, "subfolder": str(path.parent), "type": "input"},
                )
            times = {name: detail["timestamp"] for name, detail in execution["status"]["messages"]}
            evidence["runs"].append(
                {
                    "version": version,
                    "job": job,
                    "asset": asset,
                    "observed": observed,
                    "comfy_execution_seconds": (times["execution_success"] - times["execution_start"]) / 1000,
                }
            )
            destination = config.data_dir / "illustrious-v1-v2-verification.json"
            destination.write_text(
                json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        print(f"Verified both jobs, the supplied reference and the generated files: {destination}")


if __name__ == "__main__":
    main()
