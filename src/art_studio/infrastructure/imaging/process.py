import hashlib
import warnings
from dataclasses import dataclass
from io import BytesIO
from typing import Any

from PIL import Image, ImageOps, UnidentifiedImageError

FORMATS = {"PNG": ("png", "image/png"), "JPEG": ("jpg", "image/jpeg"), "WEBP": ("webp", "image/webp")}
WIDTHS = (2560, 1920, 1080, 320)
PIXEL_LIMIT = 30_000_000
PROCESSING_VERSION = 2


class ImageError(ValueError):
    pass


@dataclass(frozen=True)
class ImageObject:
    role: str
    payload: bytes
    width: int
    height: int
    alpha: bool
    extension: str
    mime: str
    processing: dict[str, Any]

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.payload).hexdigest()


def process_image(payload: bytes, byte_limit: int) -> tuple[list[ImageObject], list[str]]:
    if not payload or len(payload) > byte_limit:
        raise ImageError("Image is empty or exceeds the byte limit")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(payload)) as source:
                kind = source.format or ""
                if kind not in FORMATS or source.width * source.height > PIXEL_LIMIT:
                    raise ImageError("Unsupported image format or dimensions")
                if getattr(source, "is_animated", False):
                    raise ImageError("Animated images are unsupported")
                source.verify()
            with Image.open(BytesIO(payload), formats=[kind]) as source:
                source.load()
                oriented = ImageOps.exif_transpose(source)
                alpha = "A" in oriented.getbands() or "transparency" in oriented.info
                pixels = oriented.convert("RGBA" if alpha else "RGB")
    except (
        OSError,
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        SyntaxError,
    ) as exc:
        raise ImageError("Image failed integrity validation") from exc

    width, height = pixels.size
    ext, mime = FORMATS[kind]
    has_transparency = alpha and pixels.getchannel("A").histogram()[255] < width * height
    master = ImageObject(
        "master",
        payload,
        width,
        height,
        alpha,
        ext,
        mime,
        {"version": PROCESSING_VERSION, "encoding": "original", "has_transparency": has_transparency},
    )
    results = [master]
    sizes = {w for w in WIDTHS if w < width}
    # Keep a web-native full-width rendition of PNG/JPEG masters; tiny WebP masters need no copy.
    if ext != "webp" and width <= WIDTHS[0]:
        sizes.add(width)
    for derivative_width in sorted(sizes, reverse=True):
        size = (derivative_width, max(1, round(height * derivative_width / width)))
        scaled = pixels if size == pixels.size else pixels.resize(size, Image.Resampling.LANCZOS)
        buffer = BytesIO()
        scaled.save(buffer, format="WEBP", quality=86, method=4, exact=alpha)
        results.append(
            ImageObject(
                f"web-{derivative_width}",
                buffer.getvalue(),
                *size,
                alpha,
                "webp",
                "image/webp",
                {"version": PROCESSING_VERSION, "quality": 86, "method": 4},
            )
        )
    palette_image = pixels.convert("RGB")
    palette_image.thumbnail((64, 64))
    quantized = palette_image.quantize(colors=6)
    colors = quantized.getpalette() or []
    palette = [
        "#{:02x}{:02x}{:02x}".format(*colors[index * 3 : index * 3 + 3])
        for _, index in sorted(quantized.getcolors() or [], reverse=True)
        if isinstance(index, int)
    ]
    return results, palette
