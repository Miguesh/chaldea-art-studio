from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from art_studio.application.essences import Essence, Inventory, SourceError

MAX_ART = 24 * 1024 * 1024
API = "/api/v1"
EXCLUDED = {"experience", "functional"}


def loopback(url: str, *, docker_host: bool = False) -> str:
    parsed = urlsplit(url)
    hosts = {"localhost", "127.0.0.1", "::1"}
    if docker_host:
        hosts.add("host.docker.internal")
    if (
        parsed.scheme != "http"
        or parsed.hostname not in hosts
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise ValueError("A local HTTP provider URL is required")
    _ = parsed.port
    return url.rstrip("/")


class ChaldeaSource:
    def __init__(self, url: str, client: httpx.Client | None = None):
        self.client = client or httpx.Client(
            base_url=loopback(url),
            timeout=20,
            trust_env=False,
            follow_redirects=False,
            limits=httpx.Limits(max_connections=8),
        )

    def _get(self, path: str, **kwargs: Any) -> Any:
        try:
            response = self.client.get(path, **kwargs)
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise SourceError(f"CHALDE.AI request failed at {path.split('/')[-1]}") from exc

    def inventory(self, profile: str | None = None) -> Inventory:
        profiles = self._get(f"{API}/accounts")
        ids = {str(UUID(item["id"])) for item in profiles if item["region"] == "NA"}
        if profile is None and len(ids) == 1:
            profile = next(iter(ids))
        if profile not in ids:
            raise SourceError("Choose an existing NA profile with CE_SOURCE_PROFILE")
        owned = self._get(f"{API}/accounts/{profile}")["account"]["craft_essences"]
        identities = {int(x["reference"]["catalog_id"]) for x in owned if x["reference"]["region"] == "NA"}
        offset = 0
        catalog: dict[int, Essence] = {}
        revision = ""
        while True:
            page = self._get(f"{API}/gallery/NA/essences", params={"limit": 60, "offset": offset})
            release = page["release"]["revision"]
            if revision and release != revision:
                raise SourceError("Atlas revision changed during inventory enumeration")
            revision = release
            for item in page["items"]:
                ce_id = item["id"]
                if ce_id not in identities:
                    continue
                category = item["category"]
                excluded = "excluded:" + category if category in EXCLUDED else None
                catalog[ce_id] = Essence(
                    catalog_id=ce_id,
                    name=item["name"],
                    number=item["number"],
                    rarity=item["rarity"],
                    category=category,
                    catalog_revision=revision,
                    artwork=f"{API}/gallery/NA/essences/{ce_id}/art",
                    reason=excluded,
                )
            offset += len(page["items"])
            if offset >= page["total"]:
                break
            if not page["items"]:
                raise SourceError("Atlas pagination ended before its reported total")
        for missing in sorted(identities - catalog.keys()):
            catalog[missing] = Essence(
                catalog_id=missing,
                name=f"NA {missing}",
                category="unknown",
                catalog_revision=revision,
                reason="blocked:missing catalog record",
            )
        with ThreadPoolExecutor(max_workers=6) as workers:
            entries = list(
                workers.map(self._check_art, sorted(catalog.values(), key=lambda item: item.catalog_id))
            )
        return Inventory(entries, len(owned))

    def _check_art(self, entry: Essence) -> Essence:
        if entry.reason:
            return entry
        try:
            with self.client.stream(
                "GET", self._art_path(entry), params=self._art_query(entry), headers={"Range": "bytes=0-0"}
            ) as response:
                if response.status_code == 404:
                    return entry.model_copy(update={"reason": "blocked:full original missing"})
                response.raise_for_status()
                if not response.headers.get("content-type", "").startswith("image/"):
                    return entry.model_copy(update={"reason": "blocked:source is not an image"})
        except httpx.HTTPError:
            return entry.model_copy(update={"reason": "blocked:artwork endpoint unavailable"})
        return entry

    def details(self, entry: Essence) -> Essence:
        result = self._get(
            f"{API}/gallery/NA/essences/{entry.catalog_id}", params={"revision": entry.catalog_revision}
        )
        if (
            result["release"]["revision"] != entry.catalog_revision
            or result["record"]["card"]["id"] != entry.catalog_id
        ):
            raise SourceError("CHALDE.AI returned different catalog provenance")
        lore = "\n".join(s for s in result["record"].get("lore", []) if isinstance(s, str))
        return entry.model_copy(update={"description": lore[:6000] or None})

    @staticmethod
    def _art_path(entry: Essence) -> str:
        path = f"{API}/gallery/NA/essences/{entry.catalog_id}/art"
        if entry.artwork != path:
            raise SourceError("Unexpected artwork resolver")
        return path

    @staticmethod
    def _art_query(entry: Essence) -> dict[str, str]:
        return {"revision": entry.catalog_revision, "purpose": "full"}

    def artwork(self, entry: Essence) -> bytes:
        try:
            with self.client.stream("GET", self._art_path(entry), params=self._art_query(entry)) as response:
                response.raise_for_status()
                if response.headers.get("content-type", "").split(";")[0] not in {
                    "image/png",
                    "image/jpeg",
                    "image/webp",
                }:
                    raise SourceError("Unexpected source image format")
                data = bytearray()
                for chunk in response.iter_bytes(64 * 1024):
                    data.extend(chunk)
                    if len(data) > MAX_ART:
                        raise SourceError("Original exceeds the source download limit")
                return bytes(data)
        except httpx.HTTPError as exc:
            raise SourceError("The full-resolution original is unavailable") from exc


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(pattern=r"^1\.0$")
    entries: list[Essence]
    copies: int | None = Field(None, ge=0)


class ManifestSource:
    def __init__(self, manifest: Path, artwork_root: Path):
        self.manifest = manifest
        self.root = artwork_root.resolve(strict=True)

    def _path(self, entry: Essence) -> Path:
        relative = PurePosixPath(entry.artwork or "")
        if (
            not entry.artwork
            or relative.is_absolute()
            or ".." in relative.parts
            or any(c in entry.artwork for c in "\\:")
        ):
            raise SourceError("Export artwork must be relative to the configured root")
        resolved = self.root.joinpath(*relative.parts).resolve()
        if not resolved.is_relative_to(self.root):
            raise SourceError("Export artwork escaped the configured root")
        return resolved

    def inventory(self, profile: str | None = None) -> Inventory:
        try:
            with self.manifest.open("rb") as source:
                manifest = Manifest.model_validate_json(source.read(16 * 1024 * 1024))
        except (OSError, ValidationError) as exc:
            raise SourceError("Invalid or unavailable CE export") from exc
        items = {}
        for entry in manifest.entries:
            if entry.catalog_id in items:
                raise SourceError("Versioned export must contain one row per regional identity")
            if entry.category in EXCLUDED:
                entry = entry.model_copy(update={"reason": "excluded:" + entry.category})
            elif not entry.reason:
                try:
                    if not self._path(entry).is_file():
                        raise SourceError("Missing source")
                except (SourceError, OSError):
                    entry = entry.model_copy(update={"reason": "blocked:export original missing or unsafe"})
            items[entry.catalog_id] = entry
        return Inventory(list(items.values()), manifest.copies)

    def details(self, entry: Essence) -> Essence:
        return entry

    def artwork(self, entry: Essence) -> bytes:
        try:
            with self._path(entry).open("rb") as file:
                content = file.read(MAX_ART + 1)
        except OSError as exc:
            raise SourceError("Export artwork unavailable") from exc
        if len(content) > MAX_ART:
            raise SourceError("Export artwork exceeds the size limit")
        return content
