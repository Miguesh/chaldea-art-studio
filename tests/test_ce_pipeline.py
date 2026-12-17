import base64
import json
from hashlib import sha256
from io import BytesIO
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from art_studio.application.ce_profile import CEProfile, seal_text_graph
from art_studio.application.essences import (
    INSTRUCTION_VERSION,
    Analysis,
    Essence,
    EssenceBrief,
    Inventory,
    SourceError,
    VisionError,
)
from art_studio.application.generation import ProviderRejected
from art_studio.config import Settings
from art_studio.infrastructure.generation.ollama_vision import OllamaVision
from art_studio.infrastructure.persistence.ce_models import CECampaign, CEEntry
from art_studio.infrastructure.persistence.db import ROOT, Job, Media
from art_studio.infrastructure.storage.providers import LocalStorageProvider
from art_studio.integrations.chaldeai.essence_source import ChaldeaSource, ManifestSource
from art_studio.interfaces.api.app import create_app
from scripts.check_ce_scenes import examine

API = "/api/v1/studio/craft-essences"


def brief():
    return EssenceBrief.model_validate(
        {
            "observations": {
                "setting": "ocean",
                "objects": ["rock"],
                "materials": ["stone"],
                "colors": ["blue"],
                "lighting": "sunrise",
                "composition": "open horizon",
                "depth": "layered sea",
                "background_type": "concrete",
                "uncertainties": [],
            },
            "proposal": {
                "family": "coast",
                "mood": "quiet",
                "rationale": "Piloting a coastal complement",
                "elements": ["terrace", "harbor"],
                "palette": ["cerulean"],
                "light_direction": "right",
                "perspective": "wide eye level",
                "depth_planes": ["terrace", "water"],
                "focal_placement": "left",
                "reserved_space": "right",
                "safe_crop": "center",
            },
            "positive_prompt": "Wide stone harbor terrace and a distant arch, sunrise over the clear blue sea with textured mist",
            "negative_prompt": "people, lettering, title cards",
            "excluded_subjects": ["people", "lettering"],
            "review_flags": [],
        }
    )


def essence(ce_id=100):
    return Essence(
        catalog_id=ce_id,
        name=f"Fixture {ce_id}",
        category="standard",
        catalog_revision="abc123",
        artwork=f"{ce_id}.png",
    )


def test_live_adapter_pages_owned_ids_only_and_keeps_missing_sources():
    account = str(uuid4())
    seen = []

    def handler(request):
        path = request.url.path
        if path.endswith("/accounts"):
            return httpx.Response(200, json=[{"id": account, "region": "NA"}])
        if path.endswith(f"/{account}"):
            refs = [{"reference": {"region": "NA", "catalog_id": n}} for n in (1, 1, 2, 3, 4)]
            return httpx.Response(200, json={"account": {"craft_essences": refs}})
        if path.endswith("/essences"):
            offset = int(request.url.params["offset"])
            seen.append(offset)
            item = {
                "id": offset + 1,
                "name": f"Card {offset + 1}",
                "number": offset,
                "rarity": 4,
                "category": "experience" if offset == 1 else "standard",
            }
            return httpx.Response(200, json={"release": {"revision": "abc123"}, "total": 3, "items": [item]})
        if path.endswith("1/art"):
            assert request.url.params["purpose"] == "full"
            return httpx.Response(206, headers={"content-type": "image/png"})
        return httpx.Response(404)

    with httpx.Client(base_url="http://127.0.0.1:8765", transport=httpx.MockTransport(handler)) as client:
        source = ChaldeaSource("http://127.0.0.1:8765", client)
        with pytest.raises(SourceError, match="existing NA"):
            source.inventory(str(uuid4()))
        inventory = source.inventory()
    assert inventory.copies == 5 and seen == [0, 1, 2]
    assert {item.catalog_id: item.reason for item in inventory.entries} == {
        1: None,
        2: "excluded:experience",
        3: "blocked:full original missing",
        4: "blocked:missing catalog record",
    }


def test_export_rejects_path_traversal_and_keeps_digest(tmp_path, image_bytes):
    root = tmp_path / "approved"
    root.mkdir()
    (root / "100.png").write_bytes(image_bytes)
    first = essence().model_copy(update={"artwork_sha256": sha256(image_bytes).hexdigest()})
    unsafe = essence(101).model_copy(update={"artwork": "../100.png"})
    manifest = tmp_path / "ce.json"
    manifest.write_text(json.dumps({"version": "1.0", "entries": [first.model_dump(), unsafe.model_dump()]}))
    source = ManifestSource(manifest, root)
    entries = source.inventory().entries
    assert entries[1].reason and "unsafe" in entries[1].reason
    assert source.artwork(entries[0]) == image_bytes
    with pytest.raises(SourceError):
        source.artwork(entries[1])


def test_ollama_sends_a_single_real_image_with_schema_and_rejects_bad_output(image_bytes, tmp_path):
    requests = []
    response = {"message": {"content": "broken"}, "prompt_eval_count": 800, "eval_count": 500}

    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen", "digest": "fixture"}]})
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["vision"]})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        payload = json.loads(request.content)
        requests.append(payload)
        assert isinstance(payload["format"], dict) and payload["stream"] is False
        assert len(payload["messages"][-1]["images"]) == 1
        prepared = base64.b64decode(payload["messages"][-1]["images"][0])
        assert prepared[:2] == b"\xff\xd8"
        return httpx.Response(200, json=response)

    with httpx.Client(base_url="http://127.0.0.1:11434", transport=httpx.MockTransport(handler)) as client:
        usage_path = tmp_path / "usage.jsonl"
        provider = OllamaVision("http://127.0.0.1:11434", "qwen", client=client, usage_log=usage_path)
        with pytest.raises(VisionError, match="valid brief"):
            provider.analyze(essence(), image_bytes)
        assert len(requests) == 2
        item = brief().model_dump(exclude={"negative_prompt"})
        item["positive_prompt"] = "beautiful stone bridge and mossy rock, a human silhouette holding a sword"
        response["message"]["content"] = json.dumps(item)
        returned = provider.analyze(essence(), image_bytes)
    assert returned.evidence["preprocessing"]["source_sha256"] == sha256(image_bytes).hexdigest()
    assert returned.brief.observations.setting == "ocean"
    assert "silhouette" not in returned.brief.positive_prompt
    assert "stone bridge" in returned.brief.positive_prompt
    assert returned.evidence["input_tokens"] == 800
    usage = [json.loads(line) for line in usage_path.read_text(encoding="utf-8").splitlines()]
    assert [record["status"] for record in usage] == ["failed", "failed", "validated"]
    assert sum(record["output_tokens"] for record in usage) == 1500


def test_ollama_recovers_truncated_brief_with_compact_scene_contract(image_bytes):
    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen", "digest": "fixture"}]})
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["vision"]})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        payload = json.loads(request.content)
        if "scenery" in payload["format"]["properties"]:
            return httpx.Response(
                200,
                json={
                    "message": {
                        "content": json.dumps(
                            {
                                "setting": "a coast",
                                "colors": ["blue", "ivory"],
                                "lighting": "morning light",
                                "scenery": "wide limestone shore, shallow tide pools, mist over distant cliffs",
                            }
                        )
                    },
                    "eval_count": 70,
                },
            )
        return httpx.Response(200, json={"done_reason": "length", "eval_count": 1500})

    with httpx.Client(base_url="http://127.0.0.1:11434", transport=httpx.MockTransport(handler)) as client:
        result = OllamaVision("http://127.0.0.1:11434", "qwen", client=client).analyze(essence(), image_bytes)
    assert result.evidence["compact_fallback"] is True
    assert [call["output_tokens"] for call in result.evidence["attempt_usage"]] == [1500, 70]
    assert "limestone shore" in result.brief.positive_prompt
    assert result.brief.observations.setting == "a coast"


def test_text_only_seal_rejects_image_nodes_and_keeps_ce_geometry():
    profile = CEProfile.model_validate_json(
        (ROOT / "config" / "craft-essence-environment-v1.json").read_bytes()
    )
    request = profile.request("Fixture", brief(), "baseline", 42)
    assert (request.width, request.height, request.seed) == (1536, 864, 42)
    assert request.reference_revision_id is None
    graph = json.loads((ROOT / "workflows" / "illustrious_environment.api.json").read_text())
    assert seal_text_graph(graph)
    graph["999"] = {"class_type": "LoadImage", "inputs": {"image": "x"}}
    with pytest.raises(ProviderRejected, match="text-only"):
        seal_text_graph(graph)


class FixtureSource:
    def __init__(self, payload):
        self.payload = payload

    def inventory(self, _profile):
        return Inventory([essence(n) for n in range(100, 111)], 15)

    def details(self, entry):
        return entry

    def artwork(self, _entry):
        return self.payload


class FixtureVision:
    def __init__(self, payload):
        self.payload = payload
        self.loaded = False

    def model(self):
        return {"digest": "fixture"}

    def analyze(self, _entry, _image):
        self.loaded = True
        return Analysis(
            brief(),
            {
                "seconds": 1,
                "instruction": INSTRUCTION_VERSION,
                "model": self.model(),
                "preprocessing": {"original_dimensions": [700, 420]},
            },
        )

    def release(self):
        self.loaded = False


def test_expansion_can_keep_prior_pending_only_when_explicit(tmp_path, fake, image_bytes):
    config = Settings(data_dir=tmp_path, storage_provider="local")
    app = create_app(config, fake, worker=False)
    source = FixtureSource(image_bytes)
    source.inventory = lambda _profile: Inventory([essence(n) for n in range(100, 112)], 12)
    app.state.ce_campaign.source = source
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 43000)) as client:
        assert client.post(API + "/inventory").is_success
        assert client.post(API + "/pilot", json={"catalog_ids": list(range(100, 110))}).is_success
        with app.state.db.sessions() as db:
            rows = list(db.scalars(select(CEEntry).order_by(CEEntry.catalog_id)))
            campaign = db.get(CECampaign, rows[0].campaign_id)
            for row in rows[:10]:
                row.stage = "approved"
            rows[10].slot, rows[10].stage = 11, "review"
            campaign.phase = "review"
            db.commit()
        expansion = {"catalog_ids": [111], "confirm_user_approval": True}
        assert client.post(API + "/expansion", json=expansion).status_code == 409
        response = client.post(API + "/expansion", json={**expansion, "allow_pending_review": True})
        assert response.is_success and response.json()["phase"] == "prepared"
        assert [(row["slot"], row["stage"]) for row in client.get(API + "/entries").json()[-2:]] == [
            (11, "review"),
            (12, "analysis_queued"),
        ]


def test_generated_scene_screen_keeps_claims_separate_and_counts_retries(image_bytes):
    calls = []

    def handler(request):
        payload = json.loads(request.content)
        assert len(payload["messages"][-1]["images"]) == 1
        content = (
            '{"result":"human","observation":"a silhouette in the distance"}' if calls else "not a verdict"
        )
        return httpx.Response(
            200,
            json={
                "message": {"content": content},
                "prompt_eval_count": 101,
                "eval_count": 15,
            },
        )

    with httpx.Client(base_url="http://127.0.0.1:11434", transport=httpx.MockTransport(handler)) as client:
        vision = OllamaVision("http://127.0.0.1:11434", "qwen", client=client)
        result = examine(vision, image_bytes, calls.append, {"catalog_id": 123})
    assert result["result"] == "human"
    assert [call["result"] for call in calls] == ["unavailable", "human"]
    assert sum(call["input_tokens"] for call in calls) == 202


@pytest.mark.parametrize("provider", ["local", "s3"])
def test_pilot_storage_review_and_private_manifest_through_existing_worker(
    tmp_path, fake, image_bytes, monkeypatch, provider
):
    generated = BytesIO()
    with Image.new("RGB", (1536, 864), (25, 60, 42)) as image:
        image.save(generated, "PNG")
    fake.image = generated.getvalue()
    config = Settings(
        data_dir=tmp_path,
        storage_provider=provider,
        s3_bucket="fixture" if provider == "s3" else None,
        publication_bucket=None,
        ce_artwork_root=None,
        ce_source_manifest=None,
    )
    app = create_app(config, fake, worker=False)
    campaign = app.state.ce_campaign
    campaign.source = FixtureSource(image_bytes)
    campaign.vision = FixtureVision(image_bytes)
    remote = LocalStorageProvider(tmp_path / "mock-private-bucket")
    app.state.library.remote = remote
    worker = app.state.production
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 42000)) as client:
        assert client.post(API + "/inventory").json()["identities"] == 11
        assert client.post(API + "/pilot", json={"catalog_ids": [100] * 10}).status_code == 409
        assert client.post(API + "/pilot", json={"catalog_ids": list(range(100, 110))}).is_success
        assert (
            client.post(
                API + "/expansion", json={"catalog_ids": [110], "confirm_user_approval": True}
            ).status_code
            == 409
        )
        assert client.post(API + "/run/resume").is_success
        for _ in range(10):
            worker.tick()
        assert not fake.submitted
        assert client.get(API).json()["pilot"]["brief_ready"] == 10
        worker.tick()
        assert not campaign.vision.loaded
        worker.tick()
        worker.tick()
        job_id = fake.submitted[0]
        assert fake.reference_uploads == []
        assert client.post(API + "/run/pause").json()["phase"] == "paused"
        assert client.post(f"/api/v1/studio/jobs/{job_id}/retry").status_code == 409
        with app.state.db.sessions() as db:
            job = db.get(Job, job_id)
            assert job and job.request["craft_essence"]["image_conditioning"] is False
            snapshot = json.loads(json.dumps(job.snapshot))
        sampler = next(node for node in snapshot.values() if node["class_type"] == "KSampler")
        sampler["inputs"]["denoise"] = float(sampler["inputs"]["denoise"])
        fake.pending.clear()
        monkeypatch.setattr(
            fake,
            "history",
            lambda prompt: {"test": prompt, "prompt": [0, prompt, snapshot]} if prompt == job_id else {},
        )
        assert client.post(API + "/run/resume").is_success
        worker.tick()
        worker.tick()
        item = client.get(API + "/entries").json()[0]
        assert item["stage"] == "review"
        detail = client.get(API + "/entries/" + item["id"]).json()
        storage = detail["attempts"][0]["storage"]
        assert storage["verified"] and storage["provider"] == provider
        if provider == "s3":
            assert storage["first_asset_uncached_read_and_resync"]
        entry_url = API + "/entries/" + item["id"]
        assert client.post(API + "/run/pause").is_success
        assert (
            client.post(entry_url + "/action", json={"action": "reanalyze"}).json()["stage"]
            == "reanalysis_queued"
        )
        assert client.post(API + "/run/resume").is_success
        worker.tick()
        reanalyzed = client.get(entry_url).json()
        assert reanalyzed["stage"] == "review" and reanalyzed["brief"]["number"] == 2
        assert len(reanalyzed["attempts"]) == len(fake.submitted) == 1
        revised_brief = {
            **reanalyzed["brief"]["body"],
            "negative_prompt": "people, writing, signature, portraits",
        }
        edited = client.put(entry_url + "/brief", json=revised_brief).json()
        assert edited["brief"]["number"] == 3 and edited["brief"]["body"] == revised_brief
        assert client.get("/api/v1/consumers/chalde-ai/craft-essence-environments").json()["assets"] == []
        stale = client.post(entry_url + "/action", json={"action": "approve", "attempt_id": str(uuid4())})
        assert stale.status_code == 409 and client.get(entry_url).json()["stage"] == "review"
        approved = client.post(API + "/review", json={"action": "approve", "entries": [item["id"]]})
        assert approved.is_success
        manifest = "/api/v1/consumers/chalde-ai/craft-essence-environments"
        data = client.get(manifest).json()
        assert len(data["assets"]) == 1 and data["assets"][0]["entity_id"] == "100"
        assert client.get(manifest, params={"public": True}).json()["assets"] == []
        fake.down = True
        campaign.vision = OllamaVision("http://127.0.0.1:1", "unavailable")
        diagnostics = client.get(API + "/diagnostics").json()
        assert diagnostics["connection"]["status"] == "unavailable"
        assert diagnostics["model"]["status"] == "unavailable"
        assert diagnostics["inference"]["status"] == "verified"
        variant = data["assets"][0]["media"][0]
        media_id = variant["url"].rsplit("/", 1)[-1]
        with app.state.db.sessions() as db:
            media = db.get(Media, media_id)
            assert media and media.remote_verified == (provider == "s3")
            if provider == "s3":
                app.state.library.local.path(media.key).unlink()
        response = client.get(variant["url"])
        assert response.is_success and sha256(response.content).hexdigest() == variant["sha256"]
        assert client.post(API + "/run/pause").is_success
        replacement = client.post(entry_url + "/action", json={"action": "regenerate"})
        assert replacement.is_success and replacement.json()["stage"] == "brief_ready"
        assert client.get(manifest).json()["assets"][0]["revision_id"] == data["assets"][0]["revision_id"]
