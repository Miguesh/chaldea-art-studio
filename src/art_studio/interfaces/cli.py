import argparse
import json

from art_studio.config import Settings
from art_studio.infrastructure.generation.comfyui import ComfyUIGenerationProvider
from art_studio.infrastructure.generation.workflows import Registry, validate
from art_studio.infrastructure.persistence.db import ROOT


def main() -> None:
    parser = argparse.ArgumentParser(prog="art-studio")
    parser.add_argument("action", choices=["serve", "doctor", "validate-workflow"])
    parser.add_argument("--workflow", default="environment")
    parser.add_argument("--version", type=int, default=1)
    args = parser.parse_args()
    settings = Settings()
    if args.action == "serve":
        import uvicorn

        from art_studio.interfaces.api.app import create_app

        uvicorn.run(
            create_app(settings),
            host=settings.app_host,
            port=settings.app_port,
            proxy_headers=False,
            timeout_graceful_shutdown=50,
        )
        return
    provider = ComfyUIGenerationProvider(settings.comfyui_base_url, settings.max_image_bytes)
    try:
        if args.action == "doctor":
            stats = provider.stats()
            models = provider.node_info({"CheckpointLoaderSimple"})
            print(
                json.dumps(
                    {
                        "comfyui": stats["system"].get("comfyui_version"),
                        "devices": [device["name"] for device in stats.get("devices", [])],
                        "checkpoints": models["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"][0],
                        "storage_provider": settings.storage_provider,
                    },
                    indent=2,
                )
            )
        else:
            registry = Registry(ROOT / "workflows")
            template = registry.get(args.workflow, args.version)
            installed = provider.node_info({node["class_type"] for node in template.graph.values()})
            validate(template.validation_graph(), installed)
            print(f"Workflow {args.workflow} v{args.version} validated against installed nodes")
    finally:
        provider.close()


if __name__ == "__main__":
    main()
