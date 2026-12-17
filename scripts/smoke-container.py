"""Run a synthetic editorial release and export tables for a portfolio analysis."""

import argparse
import csv
import json
from collections import Counter
from datetime import datetime
from hashlib import sha256
from io import BytesIO
from os import environ
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import uuid4

import httpx
from PIL import Image, ImageDraw

STUDIO = "/api/v1/studio"
DEMO_ORIGIN = "Original geometric test pattern created by the Art Studio portfolio demo."
FIXTURES = (
    ("coastal-terrace", "Coastal Terrace", ("#1d3045", "#dba86f", "#658d8c"), "rejected", True),
    ("coastal-terrace", "Coastal Terrace", ("#1d3045", "#edb889", "#81a8a2"), "approved", False),
    ("glasshouse", "Glasshouse", ("#234346", "#e6d0a8", "#85a874"), "approved", False),
    ("night-platform", "Night Platform", ("#20223a", "#db987b", "#655d87"), "pending", False),
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def sample(colors: tuple[str, str, str], marker: bool) -> bytes:
    background, light, foreground = colors
    output = BytesIO()
    with Image.new("RGB", (1536, 864), background) as image:
        draw = ImageDraw.Draw(image)
        draw.ellipse((850, 115, 1100, 365), fill=light)
        draw.polygon(((0, 700), (425, 340), (900, 720), (1536, 520), (1536, 864), (0, 864)), fill=foreground)
        draw.polygon(((0, 810), (560, 572), (720, 690), (1140, 780), (1536, 620), (1536, 864), (0, 864)), fill=background)
        if marker:
            draw.rectangle((52, 40, 112, 100), fill=light)
        image.save(output, "PNG")
    return output.getvalue()


def review_cases(
    client: httpx.Client, consumer: str
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    asset_ids: dict[str, str] = {}
    accepted: dict[str, str] = {}
    rows: list[dict[str, Any]] = []
    for entity, title, colors, state, marker in FIXTURES:
        payload = sample(colors, marker)
        fields = {
            "title": title,
            "category": "composition_assets",
            "source": "user_supplied",
            "project_id": consumer,
            "origin": DEMO_ORIGIN,
        }
        if entity in asset_ids:
            fields["replacement_id"] = asset_ids[entity]
        asset = client.post(
            STUDIO + "/assets/import",
            data=fields,
            files={"image": (f"{entity}.png", payload, "image/png")},
        ).raise_for_status().json()
        if entity in asset_ids:
            require(asset["id"] == asset_ids[entity], "Replacement lost its original asset identity")
        asset_ids[entity] = asset["id"]
        revision = asset["revisions"][0]
        require(revision["sha256"] == sha256(payload).hexdigest(), "Master digest differs")
        if state != "pending":
            review = {"state": state}
            if state == "rejected":
                review["note"] = "Calibration marker visible in the top field"
            revision = client.post(
                STUDIO + f"/revisions/{revision['id']}/review", json=review
            ).raise_for_status().json()
        require(revision["review"] == state and revision["publication"] == "private", "Unexpected revision state")
        if state != "rejected":
            assignment = client.post(
                STUDIO + "/assignments",
                json={
                    "consumer_id": consumer,
                    "entity_type": "portfolio_environment",
                    "entity_id": entity,
                    "purpose": "background",
                    "edition": "demo",
                    "revision_id": revision["id"],
                },
            )
            if state == "pending":
                require(assignment.status_code == 409, "Assignment accepted a pending revision")
            else:
                assignment.raise_for_status()
                client.patch(
                    STUDIO + f"/assets/{asset['id']}", json={"preferred_revision": revision["number"]}
                ).raise_for_status()
                accepted[entity] = revision["id"]
        decision = revision["decisions"][-1] if revision["decisions"] else {}
        created_at = revision["created_at"]
        reviewed_at = decision.get("created_at")
        review_ms = (
            round((datetime.fromisoformat(reviewed_at) - datetime.fromisoformat(created_at)).total_seconds() * 1000)
            if reviewed_at else None
        )
        rows.append(
            {
                "run_id": consumer,
                "entity_id": entity,
                "asset_id": asset["id"],
                "revision_id": revision["id"],
                "revision": revision["number"],
                "source_type": asset["source_type"],
                "review_status": revision["review"],
                "review_note": decision.get("note"),
                "publication_status": revision["publication"],
                "created_at_utc": created_at,
                "reviewed_at_utc": reviewed_at,
                "automated_review_elapsed_ms": review_ms,
                "master_sha256": revision["sha256"],
            }
        )
    return rows, accepted


def verify_delivery(
    client: httpx.Client, consumer: str, accepted: dict[str, str]
) -> list[dict[str, Any]]:
    consumer_root = f"/api/v1/consumers/{consumer}"
    assets = client.get(consumer_root + "/assets").raise_for_status().json()["assets"]
    require(len(assets) == len(accepted), "Unexpected number of assignments")
    require({row["entity_id"]: row["revision_id"] for row in assets} == accepted, "Assignment lineage differs")
    public = client.get(consumer_root + "/manifest").raise_for_status().json()["assets"]
    require(not public, "Private material appeared in the public manifest")
    rows = []
    for asset in assets:
        require({media["width"] for media in asset["media"]} == {320, 1080, 1536}, "Responsive variants differ")
        for media in asset["media"]:
            clock = perf_counter()
            response = client.get(media["url"]).raise_for_status()
            latency = round((perf_counter() - clock) * 1000, 2)
            digest_matches = sha256(response.content).hexdigest() == media["sha256"]
            size_matches = len(response.content) == media["bytes"]
            require(
                digest_matches and size_matches and response.headers["content-type"] == "image/webp",
                "Private derivative did not match its manifest metadata",
            )
            rows.append(
                {
                    "run_id": consumer,
                    "entity_id": asset["entity_id"],
                    "revision_id": asset["revision_id"],
                    "assignment_id": asset["assignment_id"],
                    "width_px": media["width"],
                    "height_px": media["height"],
                    "bytes": media["bytes"],
                    "sha256": media["sha256"],
                    "checksum_ok": int(digest_matches),
                    "local_fetch_ms": latency,
                }
            )
    return rows


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("x", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report-dir", type=Path, help="Write CSV and JSON for a new run under this directory")
    args = parser.parse_args()
    port = environ.get("APP_PORT", "8766")
    origin = f"http://127.0.0.1:{port}"
    consumer = f"portfolio-{uuid4().hex[:10]}"
    with httpx.Client(base_url=origin, timeout=20, trust_env=False) as client:
        require("html" in client.get("/").raise_for_status().headers["content-type"], "Missing frontend")
        client.get(STUDIO + "/health").raise_for_status()
        for notice in ("react.txt", "lucide-and-feather.txt"):
            require(
                "License" in client.get("/licenses/" + notice).raise_for_status().text,
                f"Missing license notice for {notice}",
            )
        storage = client.get(STUDIO + "/settings").raise_for_status().json()["storage"]
        require(storage["mode"] == "local" and not storage["publishing_configured"], "Use an isolated local Studio")
        client.post(
            STUDIO + "/projects", json={"id": consumer, "title": "Portfolio demo · " + consumer[-5:]}
        ).raise_for_status()
        revisions, accepted = review_cases(client, consumer)
        derivatives = verify_delivery(client, consumer, accepted)

    states = Counter(row["review_status"] for row in revisions)
    metrics = {
        "dataset": "synthetic_portfolio_demo",
        "run_id": consumer,
        "assets": len({row["asset_id"] for row in revisions}),
        "revisions": len(revisions),
        "approved_revisions": states["approved"],
        "rejected_revisions": states["rejected"],
        "pending_revisions": states["pending"],
        "assets_with_private_delivery": len(accepted),
        "private_derivatives": len(derivatives),
        "sha256_matches": sum(row["checksum_ok"] for row in derivatives),
        "public_assets": 0,
    }
    print(json.dumps(metrics, indent=2))
    if args.report_dir:
        report = args.report_dir / consumer
        report.mkdir(parents=True)
        write_csv(report / "revisions.csv", revisions)
        write_csv(report / "derivatives.csv", derivatives)
        (report / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
        print(f"Reports written to {report}")


if __name__ == "__main__":
    main()
