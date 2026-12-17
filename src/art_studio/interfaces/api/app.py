from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from filelock import FileLock

from art_studio import __version__
from art_studio.application.assets import AssetLibrary, Conflict, Missing
from art_studio.application.ce_campaign import CECampaignService
from art_studio.application.essences import SourceError, VisionError
from art_studio.application.generation import GenerationProvider, ProviderRejected, ProviderUnavailable
from art_studio.application.jobs import Production
from art_studio.config import Settings
from art_studio.infrastructure.generation.comfyui import ComfyUIGenerationProvider
from art_studio.infrastructure.generation.ollama_vision import OllamaVision
from art_studio.infrastructure.generation.workflows import Registry, WorkflowError
from art_studio.infrastructure.imaging.ce_cache import EssenceCache
from art_studio.infrastructure.imaging.process import ImageError
from art_studio.infrastructure.persistence.db import ROOT, Database, Project
from art_studio.infrastructure.storage.providers import StorageError
from art_studio.integrations.chaldeai.essence_source import ChaldeaSource, ManifestSource
from art_studio.interfaces.api.ce_routes import ce, ce_consumer
from art_studio.interfaces.api.local import LocalAccess
from art_studio.interfaces.api.routes import consumers, studio


def create_app(
    settings: Settings | None = None, provider: GenerationProvider | None = None, worker: bool = True
) -> FastAPI:
    config = settings or Settings()
    db = Database(config.data_dir / "studio.sqlite3")
    library = AssetLibrary(config)
    owned = (
        ComfyUIGenerationProvider(config.comfyui_base_url, config.max_image_bytes)
        if provider is None
        else None
    )
    generation = provider or owned
    if generation is None:
        raise RuntimeError("Missing generation provider")
    production = Production(config, db, generation, Registry(ROOT / "workflows"), library)
    source = (
        ManifestSource(config.ce_source_manifest, config.ce_artwork_root)
        if config.ce_source_manifest and config.ce_artwork_root
        else ChaldeaSource(config.ce_source_url)
    )
    vision = OllamaVision(
        config.ce_ollama_url,
        config.ce_vision_model,
        config.ce_vision_side,
        config.ce_vision_context,
        usage_log=config.data_dir / "ce-vision-usage.jsonl",
        docker_host=config.app_container,
    )
    production.ce_campaign = CECampaignService(
        production,
        source,
        vision,
        EssenceCache(config.data_dir / "ce-source-cache", config.ce_source_cache_mb * 2**20),
    )

    @asynccontextmanager
    async def lifespan(_application: FastAPI) -> AsyncIterator[None]:
        with FileLock(str(config.data_dir / "studio.lock"), timeout=0):
            db.migrate()
            with db.sessions.begin() as session:
                if not session.get(Project, "studio"):
                    session.add(Project(id="studio", title="Studio"))
            if worker:
                production.start()
            try:
                yield
            finally:
                production.close()
                if owned:
                    owned.close()
                db.engine.dispose()

    app = FastAPI(
        title="CHALDE.AI Art Studio", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None
    )
    app.state.production = production
    app.state.ce_campaign = production.ce_campaign
    app.state.library = library
    app.state.db = db

    app.add_middleware(LocalAccess, config=config)

    def handle(code: int, generic: str | None = None) -> Any:
        async def response(_request: Request, exc: Exception) -> JSONResponse:
            return JSONResponse({"detail": generic or str(exc)}, status_code=code)

        return response

    for exception, code, message in [
        (Missing, 404, None),
        (Conflict, 409, None),
        (WorkflowError, 422, None),
        (ImageError, 422, None),
        (ProviderRejected, 422, None),
        (ProviderUnavailable, 503, None),
        (StorageError, 502, "Storage operation failed"),
        (SourceError, 503, None),
        (VisionError, 503, None),
    ]:
        app.add_exception_handler(exception, handle(code, message))

    app.include_router(studio)
    app.include_router(consumers)
    app.include_router(ce)
    app.include_router(ce_consumer)
    frontend = ROOT / "frontend" / "dist"

    @app.get("/", include_in_schema=False)
    def index() -> Any:
        if (frontend / "index.html").is_file():
            return FileResponse(frontend / "index.html")
        return JSONResponse({"studio": __version__, "frontend": "Run npm run build in frontend/"})

    @app.get("/assets/{filename}", include_in_schema=False)
    def frontend_file(filename: str) -> FileResponse:
        path = (frontend / "assets" / filename).resolve()
        if path.parent != (frontend / "assets").resolve() or not path.is_file():
            raise Missing("Frontend file not found")
        return FileResponse(path)

    @app.get("/licenses/{filename}", include_in_schema=False)
    def frontend_license(filename: str) -> FileResponse:
        directory = (frontend / "licenses").resolve()
        path = (directory / filename).resolve()
        if path.parent != directory or not path.is_file():
            raise Missing("Frontend license not found")
        return FileResponse(path, media_type="text/plain")

    return app
