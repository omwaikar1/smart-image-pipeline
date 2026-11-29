"""Firestore status helpers for images/{imageId}.

Every function takes the Firestore client as an argument (`db`), so tests can pass a
fake and nothing here needs GCP credentials to be tested.
"""

from google.cloud import firestore

COLLECTION = "images"

UPLOADED = "UPLOADED"
PROCESSING = "PROCESSING"
COMPLETED = "COMPLETED"
FAILED = "FAILED"

MAX_ERROR_CHARS = 500  # keep Firestore docs small even if an exception message is huge


def _ref(db, image_id: str):
    return db.collection(COLLECTION).document(image_id)


def get_status(db, image_id: str) -> str | None:
    """Current status, or None if the doc doesn't exist yet."""
    snapshot = _ref(db, image_id).get()
    if not snapshot.exists:
        return None
    return (snapshot.to_dict() or {}).get("status")


def is_completed(db, image_id: str) -> bool:
    """Idempotency check: True means a previous run already finished, so skip this message.

    Only COMPLETED counts. A doc stuck in PROCESSING (a crashed run) or FAILED must be
    allowed to run again, otherwise Pub/Sub retries could never recover it.
    """
    return get_status(db, image_id) == COMPLETED


def mark_processing(db, image_id: str) -> None:
    ref = _ref(db, image_id)
    fields = {"status": PROCESSING, "error": None, "updatedAt": firestore.SERVER_TIMESTAMP}
    if not ref.get().exists:
        # Uploads that bypass the web app (e.g. the load test) have no doc yet.
        fields["createdAt"] = firestore.SERVER_TIMESTAMP
    ref.set(fields, merge=True)


def summarize_outputs(variants: dict[str, dict]) -> dict[str, dict]:
    """Drop the raw image bytes, keep only sizes: what Firestore (and the UI) needs."""
    return {
        name: {"bytes": len(v["bytes"]), "width": v["width"], "height": v["height"]}
        for name, v in variants.items()
    }


def compression_ratio(original_bytes: int, outputs: dict[str, dict]) -> float | None:
    """original size / size of the full-quality WebP (large.webp), e.g. 8.5 means 8.5x smaller."""
    delivered = outputs.get("large.webp", {}).get("bytes")
    if not original_bytes or not delivered:
        return None
    return round(original_bytes / delivered, 2)


def mark_completed(
    db, image_id: str, variants: dict[str, dict], original_bytes: int, processing_ms: int
) -> None:
    outputs = summarize_outputs(variants)
    _ref(db, image_id).set(
        {
            "status": COMPLETED,
            "outputs": outputs,
            "originalBytes": original_bytes,
            "compressionRatio": compression_ratio(original_bytes, outputs),
            "processingMs": processing_ms,
            "error": None,
            "updatedAt": firestore.SERVER_TIMESTAMP,
        },
        merge=True,
    )


def mark_failed(db, image_id: str, error: str) -> None:
    _ref(db, image_id).set(
        {
            "status": FAILED,
            "error": str(error)[:MAX_ERROR_CHARS],
            "updatedAt": firestore.SERVER_TIMESTAMP,
        },
        merge=True,
    )
