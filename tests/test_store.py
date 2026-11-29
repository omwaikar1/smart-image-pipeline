import importlib.util
from pathlib import Path

from google.cloud import firestore
from fakes import FakeDB

_spec = importlib.util.spec_from_file_location(
    "processor_store", Path(__file__).parents[1] / "functions" / "processor" / "store.py"
)
store = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(store)



def variants_fixture():
    return {
        "large.webp": {"bytes": b"x" * 1000, "width": 1600, "height": 1067},
        "thumb.jpg": {"bytes": b"y" * 50, "width": 150, "height": 100},
    }


# --- tests -------------------------------------------------------------------------


def test_get_status_missing_doc_is_none():
    assert store.get_status(FakeDB(), "abc") is None


def test_get_status_reads_existing_status():
    db = FakeDB({"abc": {"status": "COMPLETED"}})
    assert store.get_status(db, "abc") == "COMPLETED"


def test_mark_processing_keeps_existing_fields_and_created_at():
    db = FakeDB({"abc": {"status": "UPLOADED", "originalName": "cat.jpg", "createdAt": "T0"}})
    store.mark_processing(db, "abc")
    doc = db.docs["abc"]
    assert doc["status"] == "PROCESSING"
    assert doc["originalName"] == "cat.jpg"
    assert doc["createdAt"] == "T0"  # not overwritten
    assert doc["updatedAt"] is firestore.SERVER_TIMESTAMP


def test_mark_processing_creates_doc_for_direct_uploads():
    db = FakeDB()
    store.mark_processing(db, "abc")
    assert db.docs["abc"]["status"] == "PROCESSING"
    assert db.docs["abc"]["createdAt"] is firestore.SERVER_TIMESTAMP


def test_mark_completed_stores_sizes_not_bytes_and_ratio():
    db = FakeDB({"abc": {"status": "PROCESSING", "originalName": "cat.jpg"}})
    store.mark_completed(db, "abc", variants_fixture(), original_bytes=8500, processing_ms=1234)
    doc = db.docs["abc"]
    assert doc["status"] == "COMPLETED"
    assert doc["outputs"]["large.webp"] == {"bytes": 1000, "width": 1600, "height": 1067}
    assert doc["outputs"]["thumb.jpg"]["bytes"] == 50
    assert doc["compressionRatio"] == 8.5
    assert doc["processingMs"] == 1234
    assert doc["originalBytes"] == 8500
    assert doc["error"] is None
    assert doc["originalName"] == "cat.jpg"  # merge keeps what the web app wrote


def test_compression_ratio_handles_missing_data():
    assert store.compression_ratio(0, {"large.webp": {"bytes": 10}}) is None
    assert store.compression_ratio(100, {}) is None


def test_mark_failed_records_error_and_truncates():
    db = FakeDB({"abc": {"status": "PROCESSING"}})
    store.mark_failed(db, "abc", "boom " * 500)
    doc = db.docs["abc"]
    assert doc["status"] == "FAILED"
    assert len(doc["error"]) == store.MAX_ERROR_CHARS


def test_retry_after_failure_clears_error():
    db = FakeDB({"abc": {"status": "FAILED", "error": "old"}})
    store.mark_processing(db, "abc")
    assert db.docs["abc"]["status"] == "PROCESSING"
    assert db.docs["abc"]["error"] is None


# --- idempotency -------------------------------------------------------------------


def test_is_completed_only_true_for_completed():
    db = FakeDB(
        {
            "done": {"status": "COMPLETED"},
            "stuck": {"status": "PROCESSING"},
            "bad": {"status": "FAILED"},
            "new": {"status": "UPLOADED"},
        }
    )
    assert store.is_completed(db, "done") is True
    for image_id in ("stuck", "bad", "new", "missing"):
        assert store.is_completed(db, image_id) is False


def test_finishing_twice_gives_the_same_result():
    db = FakeDB({"abc": {"status": "PROCESSING"}})
    store.mark_completed(db, "abc", variants_fixture(), original_bytes=8500, processing_ms=100)
    first = dict(db.docs["abc"])
    store.mark_completed(db, "abc", variants_fixture(), original_bytes=8500, processing_ms=100)
    assert db.docs["abc"] == first
