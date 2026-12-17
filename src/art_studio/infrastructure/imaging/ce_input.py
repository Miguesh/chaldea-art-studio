from hashlib import sha256
from io import BytesIO
from typing import Any

from PIL import Image, ImageOps

from art_studio.application.essences import SourceError

MAX_SOURCE_PIXELS = 24_000_000


def analysis_image(payload: bytes, max_side: int) -> tuple[bytes, dict[str, Any]]:
    try:
        with Image.open(BytesIO(payload), formats=["PNG", "JPEG", "WEBP"]) as image:
            if image.width * image.height > MAX_SOURCE_PIXELS or getattr(image, "is_animated", False):
                raise SourceError("Unsupported source image dimensions or animation")
            image.verify()
        with Image.open(BytesIO(payload), formats=["PNG", "JPEG", "WEBP"]) as image:
            oriented = ImageOps.exif_transpose(image)
            original_size = oriented.size
            oriented.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            sample = BytesIO()
            prepared = oriented.convert("RGB")
            prepared.save(sample, "JPEG", quality=90)
            data = sample.getvalue()
            counts = prepared.resize((80, 80)).quantize(colors=6)
            palette = counts.getpalette() or []
            colors = [
                f"#{bytes(palette[3 * i : 3 * i + 3]).hex()}"
                for _, i in sorted(counts.getcolors() or [], reverse=True)
                if isinstance(i, int)
            ]
            return data, {
                "original_dimensions": list(original_size),
                "input_dimensions": list(oriented.size),
                "source_sha256": sha256(payload).hexdigest(),
                "input_sha256": sha256(data).hexdigest(),
                "filter": "lanczos-fit-no-crop",
                "encoding": "jpeg-q90",
                "palette": colors,
            }
    except (Image.DecompressionBombError, OSError, ValueError) as exc:
        raise SourceError("Original illustration failed image validation") from exc
