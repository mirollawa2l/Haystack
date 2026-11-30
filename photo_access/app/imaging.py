"""PNG (or any Pillow-readable image) -> WebP full size + thumbnail."""

from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

from .config import FULL_MAX_DIM, FULL_QUALITY, THUMB_MAX_DIM, THUMB_QUALITY


CONTENT_TYPE = "image/webp"


class InvalidImage(ValueError):
    pass


def _encode(img: Image.Image, quality: int) -> bytes:
    buf = BytesIO()
    img.save(buf, format="WEBP", quality=quality, method=4)
    return buf.getvalue()


def _scaled(img: Image.Image, max_dim: int) -> Image.Image:
    out = img.copy()
    out.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
    return out


def render_variants(raw: bytes) -> dict[str, dict]:
    """Returns {"full": {...}, "thumb": {...}} with bytes, width, height."""
    try:
        with Image.open(BytesIO(raw)) as src:
            src.load()
            img = ImageOps.exif_transpose(src)

    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise InvalidImage(str(exc)) from exc

    has_alpha = "A" in img.getbands() or "transparency" in img.info

    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGBA" if has_alpha else "RGB")

    variants = {}

    for size, max_dim, quality in (
        ("full", FULL_MAX_DIM, FULL_QUALITY),
        ("thumb", THUMB_MAX_DIM, THUMB_QUALITY),
    ):
        scaled = _scaled(img, max_dim)
        variants[size] = {
            "data": _encode(scaled, quality),
            "width": scaled.width,
            "height": scaled.height,
        }

    return variants
