import copy
import json
from hashlib import sha256
from io import BytesIO

import httpx
import pytest
from PIL import Image

from art_studio.application.generation import Brief, GenerationRequest, Output, ProviderUnavailable
from art_studio.domain.models import Category
from art_studio.infrastructure.generation.comfyui import ComfyUIGenerationProvider, ProviderRejected
from art_studio.infrastructure.generation.workflows import Registry, WorkflowError, read_graph, validate
from art_studio.infrastructure.imaging.process import ImageError, process_image
from art_studio.infrastructure.persistence.db import ROOT


def render(fake):
    template = Registry(ROOT / "workflows").get("environment", 1)
    values = GenerationRequest(title="Test", checkpoint="test.safetensors", brief=Brief(subject="Temple"))
    graph = template.render(
        {**values.model_dump(), "seed": 42, "positive": "Temple", "prefix": "artstudio/test"}
    )
    return graph, fake.node_info({item["class_type"] for item in graph.values()})


def test_api_workflow_validation_and_substitution(fake):
    graph, installed = render(fake)
    validate(graph, installed)
    assert graph["10"]["inputs"]["text"] == "Temple"
    assert graph["12"]["inputs"]["seed"] == 42
    for mutate in (
        lambda nodes: nodes["15"]["inputs"].update(ckpt_name="unavailable"),
        lambda nodes: nodes["12"]["inputs"].update(latent_image=["12", 0]),
        lambda nodes: nodes["13"]["inputs"].update(batch_size=2),
        lambda nodes: nodes["7"]["inputs"].update(images=["14", 8]),
        lambda nodes: nodes["10"]["inputs"].update(untrusted="value"),
    ):
        invalid = copy.deepcopy(graph)
        mutate(invalid)
        with pytest.raises(WorkflowError):
            validate(invalid, installed)


@pytest.mark.parametrize(
    "document",
    [
        {"nodes": [], "links": []},
        {"1": {"class_type": "ShellCommand", "inputs": {}}},
    ],
)
def test_ui_and_untrusted_workflows_are_rejected(tmp_path, document):
    file = tmp_path / "workflow.api.json"
    file.write_text(json.dumps(document))
    with pytest.raises(WorkflowError):
        read_graph(file)


def test_model_constraints():
    with pytest.raises(ValueError):
        GenerationRequest(title="x", checkpoint="test", positive="x", width=1536, height=1536)
    with pytest.raises(ValueError):
        GenerationRequest(title="x", checkpoint="test", positive="x", seeds=[1, 1])
    assert "character" in Brief(subject="Mountain").prompts(Category.ENVIRONMENT)[1]


def test_comfy_request_construction_and_connection(fake):
    graph, _installed = render(fake)
    prompt_id = "129ab000-88a0-4d83-8822-b2b6266490a4"
    captured = []

    def server(request):
        captured.append(request)
        if request.url.path == "/prompt":
            return httpx.Response(200, json={"prompt_id": prompt_id, "number": 0})
        if request.url.path == "/view":
            return httpx.Response(200, content=b"image")
        raise httpx.ConnectError("fixture", request=request)

    provider = ComfyUIGenerationProvider("http://127.0.0.1:8188", 100, httpx.MockTransport(server))
    try:
        assert provider.submit(graph, prompt_id, "client") == prompt_id
        assert json.loads(captured[0].content) == {
            "prompt": graph,
            "prompt_id": prompt_id,
            "client_id": "client",
        }
        assert provider.fetch(Output("image.png", f"artstudio/{prompt_id}", "output")) == b"image"
        assert captured[1].url.params["subfolder"] == f"artstudio/{prompt_id}"
        with pytest.raises(ProviderRejected):
            provider.fetch(Output("../private.png", f"artstudio/{prompt_id}", "output"))
        with pytest.raises(ProviderUnavailable):
            provider.stats()
    finally:
        provider.close()


def test_real_encoding_preserves_alpha_ratio_and_hash(image_bytes):
    objects, palette = process_image(image_bytes, 1024 * 1024)
    assert [(item.width, item.height) for item in objects] == [(700, 420), (700, 420), (320, 192)]
    assert objects[0].payload == image_bytes
    assert objects[0].sha256 == sha256(image_bytes).hexdigest()
    assert len(palette) == 1
    for derivative in objects[1:]:
        with Image.open(BytesIO(derivative.payload)) as image:
            assert image.getpixel((1, 1))[3] == 85
    with pytest.raises(ImageError):
        process_image(image_bytes[:32], 1024 * 1024)
    with pytest.raises(ImageError):
        process_image(image_bytes, 32)


def test_pixel_limit_before_decode(image_bytes, monkeypatch):
    monkeypatch.setattr("art_studio.infrastructure.imaging.process.PIXEL_LIMIT", 4)
    with pytest.raises(ImageError, match="dimensions"):
        process_image(image_bytes, len(image_bytes))
