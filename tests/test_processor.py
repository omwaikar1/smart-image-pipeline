import importlib.util
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fakes import FakeDB, FakeStorage
from PIL import Image

# main.py imports its siblings (images.py, store.py) by plain name, like Cloud Functions does
sys.path.insert(0, str(Path(__file__).parents[1] / "functions" / "processor"))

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


def test_output_object_name_is_deterministic():
    assert processor.output_object_name("abc123", "thumb.webp") == "abc123/thumb.webp"
    assert processor.output_object_name("abc123", "thumb.webp") == processor.output_object_name(
        "abc123", "thumb.webp"
    )


# --- process_image: the whole flow, with fake Firestore and fake Storage -----------

UPLOADS = "proj-uploads"
PROCESSED = "proj-processed"
VARIANTS = {f"{n}.{e}" for n in ("thumb", "medium", "large") for e in ("webp", "jpg")}


def photo_bytes():
    buf = io.BytesIO()
    Image.new("RGB", (2400, 1600), (30, 120, 200)).save(buf, "JPEG")
    return buf.getvalue()


def event(object_name="raw/abc.jpg", event_type="OBJECT_FINALIZE"):
    attrs = {"eventType": event_type, "bucketId": UPLOADS, "objectId": object_name}
    return SimpleNamespace(data={"message": {"attributes": attrs}})


@pytest.fixture
def cloud(monkeypatch):
    db = FakeDB({"abc": {"status": "UPLOADED", "originalName": "cat.jpg"}})
    gcs = FakeStorage({(UPLOADS, "raw/abc.jpg"): photo_bytes()})
    monkeypatch.setattr(processor, "get_clients", lambda: (db, gcs))
    return db, gcs


def log_lines(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines() if line]


def test_processed_bucket_name():
    assert processor.processed_bucket_name("proj-uploads") == "proj-processed"
    with pytest.raises(ValueError):
        processor.processed_bucket_name("something-else")


def test_success_saves_six_files_and_completes(cloud, capsys):
    db, gcs = cloud
    processor.process_image(event())

    saved = {name.split("/", 1)[1] for (b, name) in gcs.files if b == PROCESSED}
    assert saved == VARIANTS
    assert all(name.startswith("abc/") for (b, name) in gcs.files if b == PROCESSED)

    doc = db.docs["abc"]
    assert doc["status"] == "COMPLETED"
    assert doc["originalName"] == "cat.jpg"
    assert set(doc["outputs"]) == VARIANTS
    assert doc["compressionRatio"] > 1
    assert doc["processingMs"] >= 0

    done = [e for e in log_lines(capsys) if e["message"] == "processing complete"]
    assert len(done) == 1
    assert {"imageId", "processingMs", "compressionRatio"} <= set(done[0])


def test_duplicate_message_is_skipped(cloud, capsys):
    db, gcs = cloud
    processor.process_image(event())
    files_after_first = dict(gcs.files)
    capsys.readouterr()

    processor.process_image(event())  # same message delivered again

    assert gcs.files == files_after_first
    messages = [e["message"] for e in log_lines(capsys)]
    assert messages == ["upload received", "already completed, skipping"]


def test_corrupt_file_marks_failed_logs_error_and_reraises(cloud, capsys):
    db, gcs = cloud
    gcs.files[(UPLOADS, "raw/abc.jpg")] = b"this is not a photo"

    with pytest.raises(ValueError):
        processor.process_image(event())

    assert db.docs["abc"]["status"] == "FAILED"
    assert "not a valid image" in db.docs["abc"]["error"]
    assert not [k for k in gcs.files if k[0] == PROCESSED]
    errors = [e for e in log_lines(capsys) if e["severity"] == "ERROR"]
    assert errors[0]["message"] == "processing failed"
    assert errors[0]["imageId"] == "abc"
    assert "error" in errors[0]


def test_missing_original_fails_and_reraises(cloud):
    db, gcs = cloud
    del gcs.files[(UPLOADS, "raw/abc.jpg")]
    with pytest.raises(FileNotFoundError):
        processor.process_image(event())
    assert db.docs["abc"]["status"] == "FAILED"


def test_retry_after_failure_can_succeed(cloud):
    db, gcs = cloud
    good = gcs.files[(UPLOADS, "raw/abc.jpg")]
    gcs.files[(UPLOADS, "raw/abc.jpg")] = b"junk"
    with pytest.raises(ValueError):
        processor.process_image(event())
    assert db.docs["abc"]["status"] == "FAILED"

    gcs.files[(UPLOADS, "raw/abc.jpg")] = good  # same message redelivered, file now fine
    processor.process_image(event())
    assert db.docs["abc"]["status"] == "COMPLETED"
    assert db.docs["abc"]["error"] is None


def test_direct_upload_without_doc_still_works(cloud):
    db, gcs = cloud
    db.docs.clear()  # like the load test: file dropped in raw/ with no web-app card
    processor.process_image(event())
    assert db.docs["abc"]["status"] == "COMPLETED"
    assert "createdAt" in db.docs["abc"]


def test_oversized_original_is_rejected_before_download(cloud, monkeypatch):
    db, gcs = cloud
    monkeypatch.setattr(processor.images, "MAX_BYTES", 100)

    def no_download(self):
        raise AssertionError("must not download an oversized file")

    monkeypatch.setattr("fakes.FakeBlob.download_as_bytes", no_download)
    with pytest.raises(ValueError, match="too large"):
        processor.process_image(event())
    assert db.docs["abc"]["status"] == "FAILED"
    assert "too large" in db.docs["abc"]["error"]


# --- download hardening ------------------------------------------------------------


def test_unknown_size_is_a_failure(cloud, monkeypatch):
    db, gcs = cloud

    def reload_without_size(self):
        self.size = None

    monkeypatch.setattr("fakes.FakeBlob.reload", reload_without_size)
    with pytest.raises(ValueError, match="file size"):
        processor.process_image(event())
    assert db.docs["abc"]["status"] == "FAILED"


def test_empty_file_is_rejected(cloud):
    db, gcs = cloud
    gcs.files[(UPLOADS, "raw/abc.jpg")] = b""
    with pytest.raises(ValueError, match="empty"):
        processor.process_image(event())
    assert db.docs["abc"]["status"] == "FAILED"


def test_file_swapped_after_size_check_is_not_processed(cloud, monkeypatch):
    db, gcs = cloud
    original_reload = __import__("fakes").FakeBlob.reload

    def reload_then_swap(self):
        original_reload(self)  # size/generation of the small, valid file are recorded...
        self._files[self._key] = b"x" * 5000  # ...then the uploader replaces it

    monkeypatch.setattr("fakes.FakeBlob.reload", reload_then_swap)
    with pytest.raises(RuntimeError, match="changed"):
        processor.process_image(event())
    assert db.docs["abc"]["status"] == "FAILED"
    assert not [k for k in gcs.files if k[0] == PROCESSED]


def test_download_is_capped_even_if_reported_size_lies(cloud, monkeypatch):
    db, gcs = cloud
    monkeypatch.setattr(processor.images, "MAX_BYTES", 100)
    original_reload = __import__("fakes").FakeBlob.reload

    def reload_with_small_size(self):
        original_reload(self)
        self.size = 10  # the metadata claims a tiny file; the content is much bigger

    monkeypatch.setattr("fakes.FakeBlob.reload", reload_with_small_size)
    with pytest.raises(ValueError, match="too large"):
        processor.process_image(event())
    assert db.docs["abc"]["status"] == "FAILED"
