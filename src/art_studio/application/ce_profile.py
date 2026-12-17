import hashlib
import json
from copy import deepcopy
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from art_studio.application.essences import PROFILE, EssenceBrief
from art_studio.application.generation import GenerationRequest, ProviderRejected

TEXT_NODES = {
    "CheckpointLoaderSimple",
    "CLIPTextEncode",
    "EmptyLatentImage",
    "KSampler",
    "VAEDecode",
    "SaveImage",
}
ENVIRONMENT_NEGATIVE = (
    "person, people, human, humanoid, character, portrait, face, 1girl, 1boy, crowds, "
    "lettering, floating card, picture frame, UI panel, copied illustration, flat gradient, "
    "distorted architecture, animal foreground"
)


class CEProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: Literal["craft-essence-environment-v1"]
    version: Literal[1]
    workflow_id: Literal["environment"]
    workflow_version: Literal[1]
    checkpoint: str
    width: Literal[1536]
    height: Literal[864]
    steps: Literal[35]
    cfg: float = Field(ge=5.5, le=5.5)
    sampler: Literal["dpmpp_2m"]
    scheduler: Literal["karras"]
    denoise: Literal[1]
    batch_size: Literal[1]

    def request(self, title: str, brief: EssenceBrief, negative: str, seed: int) -> GenerationRequest:
        return GenerationRequest(
            **self.model_dump(exclude={"id", "version", "batch_size", "denoise"}),
            title=title[:160],
            project_id="craft_essences",
            seed=seed,
            positive=f"masterpiece, best quality, detailed anime environment art, {brief.positive_prompt}",
            negative=", ".join((negative, ENVIRONMENT_NEGATIVE, brief.negative_prompt)),
        )


def seal_text_graph(graph: dict[str, Any]) -> str:
    nodes = {node["class_type"] for node in graph.values()}
    if nodes != TEXT_NODES or len(graph) != 7:
        raise ProviderRejected("Craft Essence generation requires the seven-node V1 text-only graph")
    sampler = next(node["inputs"] for node in graph.values() if node["class_type"] == "KSampler")
    latent = next(node["inputs"] for node in graph.values() if node["class_type"] == "EmptyLatentImage")
    if sampler.get("denoise") != 1 or latent.get("batch_size") != 1:
        raise ProviderRejected("Craft Essence generation requires denoise 1 and a single empty latent")
    canonical = {
        key: {"class_type": node["class_type"], "inputs": node["inputs"]} for key, node in graph.items()
    }
    return hashlib.sha256(json.dumps(canonical, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def verify_execution(job_snapshot: dict[str, Any], record: dict[str, Any], history: dict[str, Any]) -> str:
    prompt = history.get("prompt")
    if not isinstance(prompt, list) or len(prompt) <= 2 or not isinstance(prompt[2], dict):
        raise ProviderRejected("ComfyUI did not return the executed Craft Essence graph")
    expected = seal_text_graph(job_snapshot)
    observed = deepcopy(prompt[2])
    # ComfyUI converts the FLOAT input from JSON integer 1 to 1.0 during validation.
    sampler_id = next(key for key, node in job_snapshot.items() if node["class_type"] == "KSampler")
    if sampler_id in observed and observed[sampler_id].get("class_type") == "KSampler":
        denoise = observed[sampler_id]["inputs"].get("denoise")
        if type(denoise) in {int, float} and denoise == 1:
            observed[sampler_id]["inputs"]["denoise"] = job_snapshot[sampler_id]["inputs"]["denoise"]
    if (
        record.get("profile") != PROFILE
        or record.get("graph_sha256") != expected
        or seal_text_graph(observed) != expected
    ):
        raise ProviderRejected("The executed graph differs from the approved text-only snapshot")
    return expected
