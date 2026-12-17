import copy
from hashlib import sha256
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from art_studio.application.generation import ProviderRejected, ProviderUnavailable
from art_studio.application.jobs import Production
from art_studio.config import Settings
from art_studio.infrastructure.generation.comfyui import ComfyUIGenerationProvider
from art_studio.infrastructure.generation.workflows import Registry, WorkflowError, read_graph, validate
from art_studio.infrastructure.persistence.db import ROOT, Job
from art_studio.interfaces.api.app import create_app

API = "/api/v1/studio"
WORKFLOW = "environment"
REFERENCE_VERSION = 2


def preset(version=REFERENCE_VERSION):
    return Registry(ROOT / "workflows").get(WORKFLOW, version).definition.defaults


@pytest.fixture
def studio(tmp_path, fake):
    app = create_app(Settings(data_dir=tmp_path), fake, worker=False)
    with TestClient(app, base_url="http://127.0.0.1:8766", client=("127.0.0.1", 42000)) as client:
        yield app, client


def import_reference(client, image_bytes):
    response = client.post(
        f"{API}/assets/import",
        files={"image": ("reference.png", image_bytes, "image/png")},
        data={
            "title": "Synthetic reference fixture",
            "category": "composition_assets",
            "source": "user_supplied",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_reference_preset_validates_installed_schema_and_has_exact_settings(fake):
    template = Registry(ROOT / "workflows").get(WORKFLOW, REFERENCE_VERSION)
    defaults = template.definition.defaults
    assert (defaults["seed"], defaults["width"], defaults["height"], defaults["steps"]) == (
        264195316277681,
        960,
        1280,
        35,
    )
    assert (defaults["cfg"], defaults["sampler"], defaults["scheduler"], defaults["denoise"]) == (
        5.5,
        "dpmpp_2m",
        "karras",
        1.0,
    )
    original = read_graph(ROOT / "workflows/illustrious_environment.api.json")
    assert defaults["positive"] == original["10"]["inputs"]["text"]
    assert defaults["negative"] == template.graph["11"]["inputs"]["text"]
    assert defaults["negative"] != original["11"]["inputs"]["text"]
    assert preset(1)["negative"] == original["11"]["inputs"]["text"]
    assert preset(1)["seed"] == 749238707659047
    assert defaults["reference_weight"] == 0.15
    assert template.graph["19"]["inputs"]["end_at"] == 0.5
    installed = fake.node_info({node["class_type"] for node in template.graph.values()})
    validate(template.validation_graph(), installed)
    unsafe = copy.deepcopy(template.graph)
    unsafe["17"]["inputs"]["image"] = "root-fixture.png"
    with pytest.raises(WorkflowError, match="registered Art Studio"):
        validate(unsafe, installed)
    with pytest.raises(WorkflowError, match="untrusted"):
        read_graph(ROOT / "workflows/illustrious_environment.api.V2.json")


def test_persisted_reference_is_uploaded_after_restart_and_reused_on_retry(
    studio, fake, image_bytes, monkeypatch
):
    app, client = studio
    original = import_reference(client, image_bytes)
    reference = original["revisions"][0]
    payload = {
        **preset(),
        "title": "Reference-conditioned fixture",
        "workflow_id": WORKFLOW,
        "workflow_version": REFERENCE_VERSION,
        "reference_revision_id": reference["id"],
        "reference_weight": 0.42,
    }
    queued = client.post(f"{API}/jobs", json=payload)
    assert queued.status_code == 202, queued.text
    job_id = queued.json()[0]["id"]
    data = client.get(f"{API}/jobs/{job_id}").json()
    digest = sha256(image_bytes).hexdigest()
    path = f"artstudio/references/{digest}.png"
    assert data["request"]["reference"]["sha256"] == digest
    assert data["snapshot"]["17"]["inputs"]["image"] == path
    assert data["snapshot"]["19"]["inputs"]["weight"] == 0.42
    assert fake.reference_uploads == []

    worker = app.state.production
    restarted = Production(worker.settings, worker.db, fake, worker.registry, worker.library)
    upload = fake.upload_reference

    def lost_upload(*_args):
        raise ProviderUnavailable("Synthetic network failure")

    monkeypatch.setattr(fake, "upload_reference", lost_upload)
    for _ in range(3):
        restarted.tick()
    assert client.get(f"{API}/jobs/{job_id}").json()["state"] == "failed"
    assert not fake.submitted
    monkeypatch.setattr(fake, "upload_reference", upload)

    retry = client.post(f"{API}/jobs/{job_id}/retry").json()
    restarted.tick()
    assert fake.reference_uploads == [(path, image_bytes, "image/png")]
    assert fake.submitted == [retry["id"]]
    fake.pending.clear()
    fake.complete.add(retry["id"])
    restarted.tick()
    current = client.get(f"{API}/jobs/{retry['id']}").json()
    assert current["state"] == "succeeded"
    derivative_asset = client.get(f"{API}/assets/{current['asset_id']}").json()
    assert derivative_asset["category"] == "servant_variations"
    revision = derivative_asset["revisions"][0]
    assert revision["provenance"]["reference"]["revision_id"] == reference["id"]
    assert revision["review"] == "pending" and revision["publication"] == "private"


def test_reference_requires_a_registered_revision_and_rejects_paths(studio):
    app, client = studio
    data = {**preset(), "title": "Rejected", "workflow_id": WORKFLOW, "workflow_version": REFERENCE_VERSION}
    assert client.post(f"{API}/jobs", json=data).status_code == 409
    assert client.post(f"{API}/jobs", json={**data, "reference_revision_id": str(uuid4())}).status_code == 404
    assert (
        client.post(f"{API}/jobs", json={**data, "reference_revision_id": "../image.png"}).status_code == 422
    )
    assert client.post(f"{API}/jobs", json={**data, "reference_image": "root-fixture.png"}).status_code == 422
    with app.state.db.sessions() as session:
        assert not list(session.scalars(select(Job)))


def test_two_active_versions_and_v1_rejects_images(studio, image_bytes):
    _app, client = studio
    catalog = client.get(f"{API}/settings").json()
    assert [
        (item["version"], item["graph"], item["requires_reference"]) for item in catalog["workflows"]
    ] == [
        (1, "illustrious_environment.api.json", False),
        (2, "illustrious_environment.api.V2.json", True),
    ]
    assert catalog["historical_workflows"] == []
    source = import_reference(client, image_bytes)
    payload = {**preset(1), "title": "Text fixture", "workflow_id": WORKFLOW, "workflow_version": 1}
    rejection = client.post(
        f"{API}/jobs", json={**payload, "reference_revision_id": source["revisions"][0]["id"]}
    )
    assert rejection.status_code == 409
    submitted = client.post(f"{API}/jobs", json=payload)
    assert submitted.status_code == 202
    job = client.get(f"{API}/jobs/{submitted.json()[0]['id']}").json()
    assert not {"LoadImage", "IPAdapterAdvanced"} & {node["class_type"] for node in job["snapshot"].values()}


def test_comfy_upload_validates_content_and_returned_slot(image_bytes):
    calls = []
    digest = sha256(image_bytes).hexdigest()

    def endpoint(request):
        calls.append(request)
        assert request.url.path == "/upload/image"
        assert b"artstudio/references" in request.content
        assert image_bytes in request.content
        return httpx.Response(
            200, json={"name": f"{digest}.png", "type": "input", "subfolder": "artstudio/references"}
        )

    provider = ComfyUIGenerationProvider(
        "http://127.0.0.1:8188", 32 * 1024 * 1024, httpx.MockTransport(endpoint)
    )
    try:
        provider.upload_reference(f"artstudio/references/{digest}.png", image_bytes, "image/png")
        with pytest.raises(ProviderRejected, match="registered content"):
            provider.upload_reference(f"artstudio/references/{digest}.png", b"corrupted", "image/png")
        with pytest.raises(ProviderRejected, match="registered content"):
            provider.upload_reference("artstudio/../fixture.png", image_bytes, "image/png")
        assert len(calls) == 1
    finally:
        provider.close()
