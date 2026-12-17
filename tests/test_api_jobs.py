from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from art_studio.config import Settings
from art_studio.infrastructure.persistence.db import Asset, Job, Revision, utcnow
from art_studio.interfaces.api.app import create_app


@pytest.fixture
def studio(tmp_path, fake):
    app = create_app(Settings(data_dir=tmp_path), fake, worker=False)
    with TestClient(app, base_url="http://127.0.0.1:8766", client=("127.0.0.1", 42000)) as client:
        yield app, client


ROOT = "/api/v1"
API = f"{ROOT}/studio"
REQUEST = {
    "title": "Synthetic test only",
    "checkpoint": "test.safetensors",
    "positive": "Quiet lake",
    "seed": 731,
    "width": 1024,
    "height": 768,
}


def submit(client, **overrides):
    response = client.post(f"{API}/jobs", json={**REQUEST, **overrides})
    assert response.status_code == 202, response.text
    return response.json()[0]["id"]


def test_migrations_and_local_boundary(studio, tmp_path, fake):
    app, client = studio
    tables = inspect(app.state.db.engine).get_table_names()
    assert {
        "projects",
        "external_references",
        "collections",
        "jobs",
        "assets",
        "revisions",
        "review_decisions",
        "media",
        "assignments",
        "alembic_version",
    } <= set(tables)
    assert client.get(f"{API}/health", headers={"Host": "studio.attacker.test"}).status_code == 400
    assert client.get(f"{API}/health", headers={"Origin": "http://other.invalid"}).status_code == 403
    assert client.get(f"{API}/health", headers={"Origin": "http://localhost:8766"}).status_code == 200
    assert client.post(f"{API}/jobs", headers={"Content-Length": str(2**32)}, json=REQUEST).status_code == 413
    app = create_app(Settings(data_dir=tmp_path / "other"), fake, worker=False)
    with TestClient(app, base_url="http://localhost", client=("192.0.2.1", 42000)) as external:
        assert external.get(f"{API}/health").status_code == 403


def test_recover_inflight_and_ingest_once(studio, fake):
    app, client = studio
    job_id = submit(client)
    fake.ambiguous = True
    worker = app.state.production
    worker.tick()
    job_route = f"{API}/jobs/{job_id}"
    assert client.get(job_route).json()["external_id"] == job_id
    assert client.get(job_route).json()["state"] == "submitted"
    fake.pending.clear()
    fake.running.add(job_id)

    # Rebuild the production orchestration against the same on-disk queue.
    from art_studio.application.jobs import Production

    worker = Production(worker.settings, worker.db, fake, worker.registry, worker.library)
    worker.tick()
    current = client.get(job_route).json()
    assert (current["state"], current["current_step"], current["total_steps"]) == ("running", 14, 30)
    fake.running.clear()
    fake.complete.add(job_id)
    worker.tick()
    current = client.get(job_route).json()
    assert current["state"] == "succeeded"
    assert fake.submitted == [job_id]
    with app.state.db.sessions() as session:
        record = session.get(Job, job_id)
        assert record is not None
        completed = record.finished_at
        worker.ingest_history(session, record, fake.history(job_id))
        assert record.finished_at == completed
        assert len(list(session.scalars(select(Asset)))) == 1
        assert len(list(session.scalars(select(Revision)))) == 1


def test_retry_cancellation_batches_and_unknown(studio, fake):
    app, client = studio
    worker = app.state.production
    assert client.post(f"{API}/jobs", json={**REQUEST, "variants": 5}).status_code == 409
    preview = client.post(f"{API}/jobs/estimate", json={**REQUEST, "variants": 5}).json()
    assert preview["images"] == 5 and preview["confirmation_required"]
    assert preview["duration_seconds"] is None
    job_id = submit(client)
    job_route = f"{API}/jobs/{job_id}"
    fake.down = True
    for _ in range(3):
        worker.tick()
    job = client.get(job_route).json()
    assert job["state"] == "failed" and job["attempts"] == 3
    retry = client.post(f"{job_route}/retry").json()
    assert retry["parent_id"] == job_id and retry["id"] != job_id

    fake.down = False
    worker.tick()
    route = f"{API}/jobs/{retry['id']}"
    assert client.post(f"{route}/cancel").status_code == 200
    worker.tick()
    assert client.get(route).json()["state"] == "cancelled"
    another = submit(client)
    worker.tick()
    fake.pending.clear()
    with app.state.db.sessions.begin() as session:
        record = session.get(Job, another)
        assert record is not None
        record.submitted_at = utcnow() - timedelta(seconds=32)
    worker.tick()
    assert client.get(f"{API}/jobs/{another}").json()["state"] == "unknown"
    assert client.post(f"{API}/jobs/{another}/retry").status_code == 409


def test_failed_derivative_write_rolls_back_metadata(studio, fake, monkeypatch):
    app, client = studio
    worker = app.state.production
    job_id = submit(client)
    worker.tick()
    fake.pending.clear()
    fake.complete.add(job_id)
    put = worker.library.local.put

    def fail_after_master(key, payload, mime):
        if mime == "image/webp":
            raise OSError("Simulated unavailable disk")
        return put(key, payload, mime)

    monkeypatch.setattr(worker.library.local, "put", fail_after_master)
    worker.tick()
    state = client.get(f"{API}/jobs/{job_id}").json()
    assert state["state"] == "failed"
    assert state["asset_id"] is None
    assert client.get(f"{API}/assets").json() == []


def test_asset_review_fallback_search_and_rights(studio, image_bytes):
    _app, client = studio
    created = client.post(
        f"{API}/assets/import",
        files={"image": ("fixture.png", image_bytes, "image/png")},
        data={
            "title": "Official synthetic fixture",
            "category": "official_assets",
            "source": "official",
            "origin": "Synthetic test source",
        },
    )
    assert created.status_code == 201, created.text
    asset = created.json()
    revision = asset["revisions"][0]
    assert client.patch(
        f"{API}/assets/{asset['id']}", json={"tags": ["Fixture"], "favorite": True}
    ).is_success
    assert client.get(f"{API}/assets?q=synthetic&tag=fixture&favorites=true").json()[0]["id"] == asset["id"]
    assert client.get(f"{API}/assets?category=composition_assets").json() == []
    assert client.post(f"{API}/projects", json={"id": "pilot", "title": "Pilot"}).status_code == 201
    assignment = {
        "consumer_id": "pilot",
        "entity_type": "card",
        "entity_id": "stable-card-id",
        "revision_id": revision["id"],
        "purpose": "portrait",
    }
    route = f"{API}/revisions/{revision['id']}"
    assert client.post(f"{API}/assignments", json=assignment).status_code == 409
    assert client.post(f"{route}/publication", json={"publish": True}).status_code == 409
    assert client.post(f"{route}/review", json={"state": "approved"}).is_success
    assert client.post(f"{route}/rights", json={"rights": "verified_distribution"}).status_code == 409
    assert client.post(f"{API}/assignments", json=assignment).status_code == 201
    consumer = f"{ROOT}/consumers/pilot"
    query = {"entity_type": "card", "entity_id": "stable-card-id", "edition": "missing-artistic-edition"}
    delivery = client.get(f"{consumer}/assets", params=query).json()["assets"]
    assert delivery[0]["official"] and delivery[0]["edition"] == "default"
    derivative = delivery[0]["media"][0]
    assert client.get(derivative["url"]).headers["content-type"] == "image/webp"
    master = next(item for item in revision["media"] if item["role"] == "master")
    assert client.get(f"{consumer}/media/{master['id']}").status_code == 404
    assert client.get(f"{consumer}/manifest").json()["assets"] == []
    assert client.post(f"{route}/review", json={"state": "archived"}).is_success
    assert client.get(derivative["url"]).status_code == 404


def test_import_reads_source_and_replacement_from_multipart(studio, image_bytes):
    _app, client = studio
    url = f"{API}/assets/import"
    form = {
        "title": "Synthetic reference",
        "category": "composition_assets",
        "source": "user_supplied",
        "source_url": "https://catalog.invalid/sample",
        "region": "na",
        "entity_id": "fixture",
    }
    image = {"image": ("fixture.png", image_bytes, "image/png")}
    created = client.post(url, files=image, data=form)
    assert created.status_code == 201, created.text
    original = created.json()
    assert original["region"] == "na" and original["source_entity_id"] == "fixture"
    assert original["revisions"][0]["provenance"]["source_url"] == form["source_url"]

    replaced = client.post(url, files=image, data={**form, "replacement_id": original["id"]})
    assert replaced.status_code == 201, replaced.text
    asset = replaced.json()
    assert asset["id"] == original["id"]
    assert [row["number"] for row in asset["revisions"]] == [2, 1]
    assert asset["revisions"][1]["id"] == original["revisions"][0]["id"]


def test_official_reference_indexes_without_fetching(studio):
    _app, client = studio
    route = f"{API}/official-references"
    body = {
        "title": "Catalog entry",
        "source_url": "https://catalog.invalid/items/1",
        "region": "jp",
        "provenance": "User supplied catalog citation",
    }
    response = client.post(route, json=body)
    assert response.status_code == 201
    assert client.get(route).json()[0]["source_url"] == body["source_url"]
    assert client.get(f"{API}/assets").json() == []
    assert client.post(route, json=body).status_code == 409
    assert (
        client.post(route, json={**body, "source_url": "https://username:secret@catalog.invalid"}).status_code
        == 409
    )
