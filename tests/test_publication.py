from hashlib import sha256

from fastapi.testclient import TestClient

from art_studio.config import Settings
from art_studio.infrastructure.storage.providers import LocalStorageProvider
from art_studio.interfaces.api.app import create_app


class BucketFixture(LocalStorageProvider):
    def remove(self, key):
        self.path(key).unlink()


def test_verified_publication_and_remote_only_cache(tmp_path, fake, image_bytes):
    app = create_app(
        Settings(
            data_dir=tmp_path / "studio",
            storage_provider="s3",
            s3_bucket="private-fixture",
            publication_bucket="published-fixture",
            cdn_base_url="https://cdn.example.invalid",
        ),
        fake,
        worker=False,
    )
    app.state.library.remote = BucketFixture(tmp_path / "private-bucket-fixture")
    app.state.library.public = BucketFixture(tmp_path / "published-bucket-fixture")
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 42000)) as client:
        root = "/api/v1/studio"
        created = client.post(
            f"{root}/assets/import",
            files={"image": ("fixture.png", image_bytes, "image/png")},
            data={
                "title": "Synthetic CDN fixture",
                "category": "composition_assets",
                "source": "user_supplied",
                "require_alpha": "true",
            },
        )
        assert created.status_code == 201
        revision = created.json()["revisions"][0]
        route = f"{root}/revisions/{revision['id']}"
        assert client.post(f"{route}/review", json={"state": "approved"}).is_success
        assert client.post(
            f"{route}/rights",
            json={"rights": "verified_distribution", "evidence": "Synthetic fixture distribution"},
        ).is_success
        assignment = {
            "consumer_id": "studio",
            "entity_type": "test",
            "entity_id": "synthetic",
            "revision_id": revision["id"],
            "purpose": "background",
        }
        assert client.post(f"{root}/assignments", json=assignment).status_code == 201
        assert client.post(f"{route}/publication", json={"publish": True}).is_success
        manifest = "/api/v1/consumers/studio/manifest"
        delivered = client.get(manifest).json()["assets"][0]["media"]
        assert len(delivered) == 2
        for item in delivered:
            assert item["url"].startswith("https://cdn.example.invalid/published/")
            key = item["url"].split("cdn.example.invalid/", 1)[1]
            assert app.state.library.public.head(key).sha256 == item["sha256"]
        derivative = next(item for item in revision["media"] if item["role"] == "web-320")
        assert client.post(f"{derivative['url']}/evict").is_success
        assert sha256(client.get(derivative["url"]).content).hexdigest() == derivative["sha256"]
        assert app.state.library.usage(app.state.library.cache.root) == derivative["bytes"]
        master = next(item for item in revision["media"] if item["role"] == "master")
        assert client.post(f"{master['url']}/evict").status_code == 409
        assert client.post(f"{route}/rights", json={"rights": "unknown"}).status_code == 409
        assert client.post(f"{route}/publication", json={"publish": False}).is_success
        assert client.get(manifest).json()["assets"] == []
        assert app.state.library.usage(app.state.library.public.root) == 0
