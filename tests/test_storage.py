from hashlib import sha256
from io import BytesIO
from uuid import uuid4

import pytest
from botocore.response import StreamingBody
from botocore.stub import Stubber

from art_studio.config import Settings
from art_studio.infrastructure.storage.providers import (
    LocalStorageProvider,
    S3CompatibleStorageProvider,
    StorageError,
)


@pytest.mark.parametrize(
    "key",
    [
        "../outside.png",
        "/outside.png",
        "C:outside",
        "a/../../b",
        "a\\b",
        "a//b",
        "folder/CON.png",
        "folder/aux",
    ],
)
def test_vet_local_paths(tmp_path, key):
    with pytest.raises(StorageError):
        LocalStorageProvider(tmp_path).path(key)


def test_atomic_local_roundtrip(tmp_path):
    store = LocalStorageProvider(tmp_path)
    payload = b"encoded fixture"
    key = "private/sample.bin"
    info = store.put(key, payload, "application/octet-stream")
    assert store.head(key) == info
    assert store.read(key, info.sha256, info.bytes) == payload
    with pytest.raises(StorageError):
        store.read(key, "corruptsha", info.bytes)
    assert not list(tmp_path.rglob("tmp*"))


def test_s3_upload_download_verification_and_secret_redaction():
    fixture_secret = uuid4().hex
    settings = Settings(
        s3_endpoint_url="https://example.r2.cloudflarestorage.com",
        s3_region="auto",
        s3_access_key_id="fake-access-key",
        s3_secret_access_key=fixture_secret,
    )
    assert fixture_secret not in repr(settings)
    store = S3CompatibleStorageProvider(settings, "private-test-bucket")
    payload = b"fake data fixture"
    digest = sha256(payload).hexdigest()
    key = "generated_environments/project/result.png"
    remote = {"Bucket": store.bucket, "Key": key}
    with Stubber(store.client) as s3:
        s3.add_client_error("head_object", service_error_code="404", expected_params=remote)
        s3.add_response(
            "put_object",
            {},
            {
                **remote,
                "Body": payload,
                "ContentType": "image/png",
                "CacheControl": "private, no-store",
                "Metadata": {"sha256": digest},
            },
        )
        s3.add_response("get_object", {"Body": StreamingBody(BytesIO(payload), len(payload))}, remote)
        assert store.put(key, payload, "image/png").sha256 == digest
        s3.add_response(
            "head_object", {"ContentLength": len(payload), "Metadata": {"sha256": digest}}, remote
        )
        assert store.head(key).bytes == len(payload)
        s3.add_response("get_object", {"Body": StreamingBody(BytesIO(payload), len(payload))}, remote)
        with pytest.raises(StorageError):
            store.read(key, "wronghash", len(payload))
        s3.assert_no_pending_responses()
    assert store.presign(key).startswith("https://example.r2.cloudflarestorage.com/")
