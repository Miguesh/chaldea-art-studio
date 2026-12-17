import copy
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from art_studio.application.generation import REFERENCE_DIR, REFERENCE_PATH, GenerationRequest, Graph
from art_studio.domain.models import Category

# Keep the approved extension and its single constrained image input separate from basic workflows.
TRUSTED = {
    "CheckpointLoaderSimple",
    "CLIPTextEncode",
    "EmptyLatentImage",
    "KSampler",
    "VAEDecode",
    "SaveImage",
}
REFERENCE_NODES = {
    "LoadImage",
    "CLIPVisionLoader",
    "PrepImageForClipVision",
    "IPAdapterModelLoader",
    "IPAdapterUnifiedLoader",
    "IPAdapterAdvanced",
}
PARAMETERS = {
    "positive": ("CLIPTextEncode", "text"),
    "negative": ("CLIPTextEncode", "text"),
    "checkpoint": ("CheckpointLoaderSimple", "ckpt_name"),
    "width": ("EmptyLatentImage", "width"),
    "height": ("EmptyLatentImage", "height"),
    "seed": ("KSampler", "seed"),
    "steps": ("KSampler", "steps"),
    "cfg": ("KSampler", "cfg"),
    "sampler": ("KSampler", "sampler_name"),
    "scheduler": ("KSampler", "scheduler"),
    "prefix": ("SaveImage", "filename_prefix"),
}
REFERENCE_PARAMETERS = {
    **PARAMETERS,
    "denoise": ("KSampler", "denoise"),
    "reference_image": ("LoadImage", "image"),
    "reference_weight": ("IPAdapterAdvanced", "weight"),
}


class WorkflowError(ValueError):
    pass


class Definition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,59}$")
    version: int = Field(ge=1)
    title: str
    family: str
    category: Category
    graph: str = Field(pattern=r"^[a-zA-Z0-9_-]+\.api(?:\.V[1-9][0-9]*)?\.json$")
    mapping: dict[str, tuple[str, str]]
    requires_reference: bool = False
    historical: bool = False
    defaults: dict[str, Any] = Field(default_factory=dict)


@dataclass(frozen=True)
class Template:
    definition: Definition
    graph: Graph

    def render(self, parameters: dict[str, Any]) -> Graph:
        graph = copy.deepcopy(self.graph)
        for name, (node, field) in self.definition.mapping.items():
            graph[node]["inputs"][field] = parameters[name]
        return graph

    def validation_graph(self) -> Graph:
        graph = copy.deepcopy(self.graph)
        if self.definition.requires_reference:
            node, field = self.definition.mapping["reference_image"]
            graph[node]["inputs"][field] = f"{REFERENCE_DIR}/{'0' * 64}.png"
        return graph


def read_json(path: Path) -> Any:
    if path.stat().st_size > 1024 * 1024:
        raise WorkflowError("Workflow JSON exceeds 1 MiB")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def read_graph(path: Path, requires_reference: bool = False) -> Graph:
    document = read_json(path)
    if not isinstance(document, dict) or {"nodes", "links"} & document.keys():
        raise WorkflowError("Export the ComfyUI API format instead of the frontend workflow")
    if not 1 <= len(document) <= 32:
        raise WorkflowError("Unsupported node count")
    allowed = TRUSTED | REFERENCE_NODES if requires_reference else TRUSTED
    for node_id, node in document.items():
        if (
            not isinstance(node_id, str)
            or not isinstance(node, dict)
            or node.get("class_type") not in allowed
            or not isinstance(node.get("inputs"), dict)
        ):
            raise WorkflowError("Workflow contains an invalid or untrusted node")
    return document


def validate(graph: Graph, installed: dict[str, Any]) -> None:
    visited: set[str] = set()
    active: set[str] = set()
    if sum(node["class_type"] == "LoadImage" for node in graph.values()) > 1:
        raise WorkflowError("Only one reference image is supported")

    def visit(node_id: str) -> None:
        if node_id in active:
            raise WorkflowError("Workflow contains a cycle")
        if node_id in visited:
            return
        active.add(node_id)
        node = graph[node_id]
        kind = node["class_type"]
        schema = installed.get(kind)
        if not schema:
            raise WorkflowError(f"ComfyUI does not report node {kind}")
        required = schema.get("input", {}).get("required", {})
        optional = schema.get("input", {}).get("optional", {})
        inputs = node["inputs"]
        if required.keys() - inputs.keys() or inputs.keys() - (required | optional).keys():
            raise WorkflowError(f"Invalid fields for {kind}")
        for field, value in inputs.items():
            rule = (required | optional)[field]
            input_kind = rule[0]
            if kind == "LoadImage" and field == "image":
                # ComfyUI lists only root inputs in object_info. It validates the staged file at submit.
                if not isinstance(value, str) or not REFERENCE_PATH.fullmatch(value):
                    raise WorkflowError("Reference must be a registered Art Studio image")
            elif isinstance(value, list):
                if (
                    len(value) != 2
                    or not isinstance(value[0], str)
                    or value[0] not in graph
                    or type(value[1]) is not int
                    or value[1] < 0
                ):
                    raise WorkflowError(f"Invalid connection at {kind}.{field}")
                upstream = installed.get(graph[value[0]]["class_type"], {}).get("output", [])
                if value[1] >= len(upstream) or input_kind != upstream[value[1]]:
                    raise WorkflowError(f"Incompatible connection at {kind}.{field}")
                visit(value[0])
            elif isinstance(input_kind, list):
                if value not in input_kind:
                    raise WorkflowError(f"Unrecognized option for {kind}.{field}")
            else:
                types = {"STRING": (str,), "INT": (int,), "FLOAT": (float, int), "BOOLEAN": (bool,)}
                if type(value) not in types.get(input_kind, ()):
                    raise WorkflowError(f"Invalid input type at {kind}.{field}")
                limits = rule[1] if len(rule) > 1 else {}
                if type(value) in (int, float) and not limits.get("min", value) <= value <= limits.get(
                    "max", value
                ):
                    raise WorkflowError(f"Out-of-range value at {kind}.{field}")
        active.remove(node_id)
        visited.add(node_id)

    outputs = [i for i, node in graph.items() if node["class_type"] == "SaveImage"]
    if len(outputs) != 1:
        raise WorkflowError("Exactly one SaveImage output is required")
    visit(outputs[0])
    if visited != graph.keys():
        raise WorkflowError("Workflow contains disconnected nodes")
    if any(
        node["inputs"].get("batch_size") != 1
        for node in graph.values()
        if node["class_type"] == "EmptyLatentImage"
    ):
        raise WorkflowError("Each job must produce one image")


class Registry:
    def __init__(self, root: Path):
        self.templates: dict[tuple[str, int], Template] = {}
        for file in sorted(root.glob("*.workflow.json")):
            spec = Definition.model_validate(read_json(file))
            graph = read_graph(root / spec.graph, spec.requires_reference)
            if spec.category not in {Category.ENVIRONMENT, Category.VARIATION, Category.COMPOSITION}:
                raise WorkflowError("Generation requires a generated library")
            parameters = REFERENCE_PARAMETERS if spec.requires_reference else PARAMETERS
            if spec.mapping.keys() != parameters.keys() or len(set(spec.mapping.values())) != len(parameters):
                raise WorkflowError("Each generation parameter needs a distinct template mapping")
            for parameter, (node, field) in spec.mapping.items():
                kind, target = parameters[parameter]
                if node not in graph or graph[node]["class_type"] != kind or field != target:
                    raise WorkflowError(f"Invalid template mapping for {parameter}")
                if field not in graph[node]["inputs"]:
                    raise WorkflowError(f"Missing mapped input {node}.{field}")
            graph_defaults = {
                name: graph[node]["inputs"][field]
                for name, (node, field) in spec.mapping.items()
                if name in GenerationRequest.model_fields
            }
            spec.defaults = {**graph_defaults, **spec.defaults}
            GenerationRequest.model_validate({**spec.defaults, "title": spec.title})
            if spec.requires_reference and any(
                spec.defaults.get(field) is None for field in ("denoise", "reference_weight")
            ):
                raise WorkflowError("Reference workflows must define denoise and reference weight defaults")
            key = (spec.id, spec.version)
            if key in self.templates:
                raise WorkflowError("Duplicate workflow version")
            self.templates[key] = Template(spec, graph)

    def get(self, name: str, version: int) -> Template:
        try:
            return self.templates[(name, version)]
        except KeyError as exc:
            raise WorkflowError("Unknown workflow or version") from exc
