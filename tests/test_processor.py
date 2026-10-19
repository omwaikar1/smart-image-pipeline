import importlib.util
from pathlib import Path

import pytest

# Load functions/processor/main.py under a unique name (app/ also has a main.py)
_spec = importlib.util.spec_from_file_location(
    "processor_main", Path(__file__).parents[1] / "functions" / "processor" / "main.py"
)
processor = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(processor)


@pytest.mark.parametrize(
    "object_name, expected",
    [
        ("raw/abc123.jpg", "abc123"),
        ("raw/abc123.jpeg", "abc123"),
        ("raw/abc123", "abc123"),
        ("raw/my.photo.png", "my.photo"),
    ],
)
def test_parse_image_id(object_name, expected):
    assert processor.parse_image_id(object_name) == expected


@pytest.mark.parametrize(
    "object_name",
    ["abc123.jpg", "processed/abc123.jpg", "raw/", "raw/sub/abc123.jpg", "raw/.jpg"],
)
def test_parse_image_id_rejects_non_uploads(object_name):
    assert processor.parse_image_id(object_name) is None
