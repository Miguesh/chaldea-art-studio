from collections.abc import Iterator
from io import BytesIO
from typing import Any

import pytest
from PIL import Image

from art_studio.application.generation import Output, ProviderUnavailable
from art_studio.infrastructure.generation.workflows import REFERENCE_NODES, TRUSTED


def constraint(kind: Any, **limits: Any) -> list[Any]:
    return [kind, limits]


def definitions() -> dict[str, Any]:
    def node(outputs, inputs):
        return {"output": outputs, "input": {"required": inputs}}

    return {
        "CheckpointLoaderSimple": node(
            ["MODEL", "CLIP", "VAE"],
            {"ckpt_name": constraint(["test.safetensors", "Illustrious-XL-v2.0.safetensors"])},
        ),
        "CLIPTextEncode": node(["CONDITIONING"], {"clip": constraint("CLIP"), "text": constraint("STRING")}),
        "EmptyLatentImage": node(
            ["LATENT"],
            {
                "width": constraint("INT", min=64, max=4096),
                "height": constraint("INT", min=64, max=4096),
                "batch_size": constraint("INT", min=1, max=64),
            },
        ),
        "KSampler": node(
            ["LATENT"],
            {
                "model": constraint("MODEL"),
                "positive": constraint("CONDITIONING"),
                "negative": constraint("CONDITIONING"),
                "latent_image": constraint("LATENT"),
                "seed": constraint("INT", min=0),
                "steps": constraint("INT", min=1),
                "cfg": constraint("FLOAT"),
                "denoise": constraint("FLOAT"),
                "sampler_name": constraint(["dpmpp_2m"]),
                "scheduler": constraint(["karras"]),
            },
        ),
        "VAEDecode": node(["IMAGE"], {"vae": constraint("VAE"), "samples": constraint("LATENT")}),
        "SaveImage": node([], {"images": constraint("IMAGE"), "filename_prefix": constraint("STRING")}),
        "LoadImage": node(["IMAGE", "MASK"], {"image": constraint(["root-fixture.png"])}),
        "PrepImageForClipVision": node(
            ["IMAGE"],
            {
                "image": constraint("IMAGE"),
                "interpolation": constraint(["LANCZOS"]),
                "crop_position": constraint(["pad"]),
                "sharpening": constraint("FLOAT"),
            },
        ),
        "CLIPVisionLoader": node(
            ["CLIP_VISION"],
            {
                "clip_name": constraint(["CLIP-ViT-H-14-laion2B-s32B-b79K.safetensors"]),
            },
        ),
        "IPAdapterModelLoader": node(
            ["IPADAPTER"],
            {
                "ipadapter_file": constraint(["ip-adapter-plus_sdxl_vit-h.safetensors"]),
            },
        ),
        "IPAdapterUnifiedLoader": node(
            ["MODEL", "IPADAPTER"],
            {"model": constraint("MODEL"), "preset": constraint(["PLUS (high strength)"])},
        ),
        "IPAdapterAdvanced": {
            "output": ["MODEL"],
            "input": {
                "required": {
                    "model": constraint("MODEL"),
                    "ipadapter": constraint("IPADAPTER"),
                    "image": constraint("IMAGE"),
                    "weight": constraint("FLOAT"),
                    "weight_type": constraint(["linear"]),
                    "combine_embeds": constraint(["concat"]),
                    "start_at": constraint("FLOAT"),
                    "end_at": constraint("FLOAT"),
                    "embeds_scaling": constraint(["V only"]),
                },
                "optional": {"clip_vision": constraint("CLIP_VISION")},
            },
        },
    }


class FakeStream:
    def __iter__(self) -> Iterator[tuple[int, int]]:
        yield 14, 30

    def close(self):
        pass


class FakeComfy:
    def __init__(self, image: bytes):
        self.image = image
        self.down = False
        self.ambiguous = False
        self.running: set[str] = set()
        self.pending: set[str] = set()
        self.complete: set[str] = set()
        self.submitted: list[str] = []
        self.reference_uploads: list[tuple[str, bytes, str]] = []

    def stats(self):
        if self.down:
            raise ProviderUnavailable("Offline fixture")
        return {"system": {"comfyui_version": "fixture"}, "devices": []}

    def node_info(self, names):
        available = definitions()
        return {name: available[name] for name in names & (TRUSTED | REFERENCE_NODES)}

    def queue(self):
        if self.down:
            raise ProviderUnavailable("Offline fixture")
        return self.running.copy(), self.pending.copy()

    def submit(self, graph, prompt_id, client_id):
        self.submitted.append(prompt_id)
        self.pending.add(prompt_id)
        if self.ambiguous:
            raise ProviderUnavailable("Response lost")
        return prompt_id

    def history(self, prompt_id):
        if self.down:
            raise ProviderUnavailable("Offline fixture")
        return {"test": prompt_id} if prompt_id in self.complete else {}

    def cancel_pending(self, prompt_id):
        self.pending.discard(prompt_id)

    def results(self, history):
        return [Output("image.png", f"artstudio/{history['test']}", "output")]

    def fetch(self, output):
        return self.image

    def upload_reference(self, path, payload, mime):
        self.reference_uploads.append((path, payload, mime))

    def progress(self, prompt_id, client_id):
        return FakeStream()


@pytest.fixture
def image_bytes():
    data = BytesIO()
    with Image.new("RGBA", (700, 420), (40, 90, 110, 85)) as image:
        image.save(data, "PNG")
    return data.getvalue()


@pytest.fixture
def fake(image_bytes):
    return FakeComfy(image_bytes)
