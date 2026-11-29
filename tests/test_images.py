import importlib.util
import io
from pathlib import Path

import pytest
from PIL import Image

# Load functions/processor/images.py under a unique name (same pattern as test_processor.py)
_spec = importlib.util.spec_from_file_location(
    "processor_images", Path(__file__).parents[1] / "functions" / "processor" / "images.py"
)
images = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(images)

EXPECTED_KEYS = {
    f"{name}.{ext}" for name in ("thumb", "medium", "large") for ext in ("webp", "jpg")
}
EXIF_ORIENTATION = 0x0112
EXIF_MAKE = 0x010F


def make_image_bytes(size=(3000, 2000), fmt="JPEG", mode="RGB", exif=None):
    """Build a real image in memory so tests need no files and no cloud."""
    img = Image.new(mode, size, color=(200, 80, 40) if mode == "RGB" else (200, 80, 40, 128))
    buf = io.BytesIO()
    kwargs = {"exif": exif} if exif is not None else {}
    img.save(buf, format=fmt, **kwargs)
    return buf.getvalue()


def open_bytes(b):
    return Image.open(io.BytesIO(b))


# --- fit_within: the resize policy -------------------------------------------------


@pytest.mark.parametrize(
    "width, height, max_side, expected",
    [
        (3000, 2000, 800, (800, 533)),  # landscape: width is the long side
        (2000, 3000, 800, (533, 800)),  # portrait: height is the long side
        (1000, 1000, 150, (150, 150)),  # square
        (10000, 1, 150, (150, 1)),  # extreme strip: height must never become 0
    ],
)
def test_fit_within_scales_longest_side_to_max(width, height, max_side, expected):
    assert images.fit_within(width, height, max_side) == expected


def test_fit_within_never_upscales():
    assert images.fit_within(400, 300, 1600) == (400, 300)
    assert images.fit_within(150, 150, 150) == (150, 150)


def test_small_image_keeps_original_size_in_every_variant():
    result = images.make_variants(make_image_bytes(size=(400, 300)))
    assert (result["large.jpg"]["width"], result["large.jpg"]["height"]) == (400, 300)
    assert (result["medium.webp"]["width"], result["medium.webp"]["height"]) == (400, 300)
    assert (result["thumb.jpg"]["width"], result["thumb.jpg"]["height"]) == (150, 112)  # 112.5 rounds to even


# --- make_variants: the contract ---------------------------------------------------


def test_returns_all_six_variants_with_contract_shape():
    result = images.make_variants(make_image_bytes())
    assert set(result) == EXPECTED_KEYS
    for variant in result.values():
        assert set(variant) == {"bytes", "width", "height"}
        assert isinstance(variant["bytes"], bytes) and variant["bytes"]


def test_longest_side_matches_target_and_aspect_ratio_is_kept():
    result = images.make_variants(make_image_bytes(size=(3000, 2000)))
    for name, target in (("thumb", 150), ("medium", 800), ("large", 1600)):
        for ext in ("webp", "jpg"):
            v = result[f"{name}.{ext}"]
            assert v["width"] == target
            assert abs(v["height"] / v["width"] - 2000 / 3000) < 0.01


def test_reported_size_matches_real_pixels_and_format():
    result = images.make_variants(make_image_bytes())
    for key, v in result.items():
        img = open_bytes(v["bytes"])
        assert img.size == (v["width"], v["height"])
        assert img.format == ("WEBP" if key.endswith("webp") else "JPEG")


def test_exif_rotation_is_applied():
    # Orientation 6 = "rotate 90 degrees to display". A 300x200 file should show as 200x300.
    exif = Image.Exif()
    exif[EXIF_ORIENTATION] = 6
    result = images.make_variants(make_image_bytes(size=(300, 200), exif=exif))
    thumb = result["thumb.jpg"]
    assert thumb["height"] > thumb["width"]


def test_exif_metadata_is_stripped():
    exif = Image.Exif()
    exif[EXIF_MAKE] = "TestCam"
    result = images.make_variants(make_image_bytes(exif=exif))
    for v in result.values():
        out = open_bytes(v["bytes"])
        assert not out.getexif()
        assert "exif" not in out.info


def test_png_with_transparency_still_produces_jpeg():
    result = images.make_variants(make_image_bytes(size=(400, 300), fmt="PNG", mode="RGBA"))
    assert open_bytes(result["thumb.jpg"]["bytes"]).mode == "RGB"


@pytest.mark.parametrize("bad", [b"", b"not an image at all", b"\xff\xd8\xff garbage"])
def test_non_image_input_raises_value_error(bad):
    with pytest.raises(ValueError):
        images.make_variants(bad)


def test_truncated_image_raises_value_error():
    good = make_image_bytes()
    with pytest.raises(ValueError):
        images.make_variants(good[: len(good) // 2])


# --- safety limits -------------------------------------------------------------------


def test_disallowed_format_is_rejected():
    with pytest.raises(ValueError):
        images.make_variants(make_image_bytes(size=(50, 50), fmt="GIF", mode="P"))


def test_too_many_pixels_is_rejected_before_decoding():
    # A 1-bit 9000x9000 PNG is only a few KB, but would decode to 81 million pixels.
    huge = io.BytesIO()
    Image.new("1", (9000, 9000)).save(huge, format="PNG")
    assert len(huge.getvalue()) < images.MAX_BYTES
    with pytest.raises(ValueError, match="too large"):
        images.make_variants(huge.getvalue())


def test_oversized_file_is_rejected(monkeypatch):
    monkeypatch.setattr(images, "MAX_BYTES", 100)
    with pytest.raises(ValueError, match="too large"):
        images.make_variants(make_image_bytes())
