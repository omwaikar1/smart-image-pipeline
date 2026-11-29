"""Pure image logic: bytes in, bytes out. No GCP calls, so it is easy to unit test.

Contract (see docs/PLAN.md, contract 5):
    make_variants(data) -> {"thumb.webp": {"bytes": b"...", "width": 150, "height": 100}, ...}
Raises ValueError if `data` is not a valid image.
"""

import io

from PIL import Image, ImageOps, UnidentifiedImageError

SIZES = {"thumb": 150, "medium": 800, "large": 1600}  # longest side, in pixels
QUALITY = 75

# Safety limits: the bucket accepts any file, so the decoder must not trust the input.
ALLOWED_FORMATS = ("JPEG", "PNG", "WEBP")
MAX_BYTES = 10 * 1024 * 1024  # same 10 MB cap the web app enforces
MAX_PIXELS = 50_000_000  # ~50 MP; an RGB decode of this is ~150 MB, fits in a 512 MB function


def fit_within(width: int, height: int, max_side: int) -> tuple[int, int]:
    """Return the (width, height) an image should be resized to.

    The longest side becomes `max_side`; the other side keeps the aspect ratio.
    Images already smaller than `max_side` are never upscaled.
    """
    longest = max(width, height)
    if longest <= max_side:
        return width, height
    scale = max_side / longest
    return max(1, round(width * scale)), max(1, round(height * scale))


def _load(data: bytes) -> Image.Image:
    """Decode bytes into an upright RGB image, or raise ValueError."""
    if len(data) > MAX_BYTES:
        raise ValueError(f"image too large: {len(data)} bytes (max {MAX_BYTES})")
    try:
        # formats= makes Pillow refuse every decoder except these (no GIF, TIFF, PSD, ...)
        img = Image.open(io.BytesIO(data), formats=ALLOWED_FORMATS)
        # The header gives the size without decoding any pixels, so check before load().
        if img.width * img.height > MAX_PIXELS:
            raise ValueError(f"image too large: {img.width}x{img.height} pixels")
        img.load()  # forces a full decode, so truncated files fail here, not later
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as e:
        raise ValueError(f"not a valid image: {e}") from e

    img = ImageOps.exif_transpose(img)  # bake the EXIF rotation into the pixels

    if img.mode in ("RGBA", "LA", "P"):  # transparency: JPEG has none, so flatten onto white
        img = img.convert("RGBA")
        background = Image.new("RGB", img.size, (255, 255, 255))
        background.paste(img, mask=img.getchannel("A"))
        return background
    return img.convert("RGB")


def _encode(img: Image.Image, fmt: str) -> bytes:
    buf = io.BytesIO()
    # No exif= argument: Pillow only writes metadata we pass in, so EXIF/GPS is dropped.
    if fmt == "webp":
        img.save(buf, format="WEBP", quality=QUALITY)
    else:
        img.save(buf, format="JPEG", quality=QUALITY, optimize=True)
    return buf.getvalue()


def make_variants(data: bytes) -> dict[str, dict]:
    img = _load(data)
    variants = {}
    for name, max_side in SIZES.items():
        size = fit_within(img.width, img.height, max_side)
        resized = img.resize(size, Image.Resampling.LANCZOS)
        for ext, fmt in (("webp", "webp"), ("jpg", "jpeg")):
            variants[f"{name}.{ext}"] = {
                "bytes": _encode(resized, fmt),
                "width": resized.width,
                "height": resized.height,
            }
    return variants
