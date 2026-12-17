from hashlib import sha256
from pathlib import Path
from threading import RLock

from art_studio.application.essences import CraftEssenceSource, Essence, SourceError
from art_studio.infrastructure.imaging.ce_input import analysis_image
from art_studio.infrastructure.storage.providers import LocalStorageProvider


class EssenceCache:
    def __init__(self, root: Path, budget: int) -> None:
        self.objects = LocalStorageProvider(root)
        self.budget = budget
        self.lock = RLock()

    def image(self, source: CraftEssenceSource, entry: Essence) -> tuple[bytes, str]:
        with self.lock:
            if entry.artwork_sha256:
                file = self.objects.path(entry.artwork_sha256)
                if file.is_file() and file.stat().st_size <= self.budget:
                    data = file.read_bytes()
                    if sha256(data).hexdigest() == entry.artwork_sha256:
                        file.touch()
                        return data, image_mime(data)
            data = source.artwork(entry)
            if entry.artwork_sha256 and sha256(data).hexdigest() != entry.artwork_sha256:
                raise SourceError("The original illustration changed for this pinned source")
            _prepared, evidence = analysis_image(data, 256)
            mime = image_mime(data)
            if len(data) <= self.budget:
                self.objects.put(evidence["source_sha256"], data, mime)
                files = sorted(self.objects.root.iterdir(), key=lambda item: item.stat().st_mtime)
                used = sum(file.stat().st_size for file in files if file.is_file())
                for file in files:
                    if used <= self.budget:
                        break
                    if file.is_file():
                        used -= file.stat().st_size
                        file.unlink()
            return data, mime


def image_mime(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    raise SourceError("Original is not a supported image")
