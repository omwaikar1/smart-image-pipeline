"""Image processor: Cloud Function (2nd gen) triggered by Pub/Sub.

Each message comes from the uploads bucket's OBJECT_FINALIZE notification:
    attributes = {eventType, bucketId, objectId, ...}
    data       = JSON object metadata (base64-encoded)

Conventions shared with the web app:
    upload:    gs://<project>-uploads/raw/{imageId}.{ext}
    outputs:   gs://<project>-processed/{imageId}/{thumb|medium|large}.{webp|jpg}
    Firestore: images/{imageId}
"""
import json
import time

import functions_framework
from google.cloud import firestore, storage

import images  # pure image logic (functions/processor/images.py)
import store  # Firestore status helpers (functions/processor/store.py)

UPLOAD_PREFIX = "raw/"
CONTENT_TYPES = {"webp": "image/webp", "jpg": "image/jpeg"}

_clients = None


def get_clients():
    """Create the Firestore and Storage clients once per instance, not once per message."""
    global _clients
    if _clients is None:
        _clients = (firestore.Client(), storage.Client())
    return _clients


def processed_bucket_name(uploads_bucket: str) -> str:
    """'<project>-uploads' -> '<project>-processed' (naming set in infra/config.sh)."""
    if uploads_bucket.endswith("-uploads"):
        return uploads_bucket[: -len("-uploads")] + "-processed"
    raise ValueError(f"unexpected uploads bucket name: {uploads_bucket}")


def log(severity: str, message: str, **fields) -> None:
    """Structured log line; Cloud Logging turns the JSON fields into searchable jsonPayload."""
    print(json.dumps({"severity": severity, "message": message, **fields}))


def parse_image_id(object_name: str) -> str | None:
    """'raw/abc123.jpg' -> 'abc123'. Returns None for objects outside raw/ or in subfolders."""
    if not object_name.startswith(UPLOAD_PREFIX):
        return None
    filename = object_name[len(UPLOAD_PREFIX):]
    if not filename or "/" in filename:
        return None
    image_id = filename.rsplit(".", 1)[0]
    return image_id or None


def output_object_name(image_id: str, variant: str) -> str:
    """('abc123', 'thumb.webp') -> 'abc123/thumb.webp'.

    The name depends only on the image id, never on time or randomness, so re-running the
    same image overwrites the same six files instead of piling up duplicates.
    """
    return f"{image_id}/{variant}"


@functions_framework.cloud_event
def process_image(cloud_event) -> None:
    attributes = cloud_event.data["message"].get("attributes", {})
    event_type = attributes.get("eventType")
    bucket = attributes.get("bucketId")
    object_name = attributes.get("objectId", "")

    if event_type != "OBJECT_FINALIZE":
        log("INFO", "ignoring event", eventType=event_type, objectId=object_name)
        return

    image_id = parse_image_id(object_name)
    if image_id is None:
        log("WARNING", "ignoring object outside raw/", bucket=bucket, objectId=object_name)
        return

    log("INFO", "upload received", imageId=image_id, bucket=bucket, objectId=object_name)

    db, gcs = get_clients()

    # 1. Idempotency: a duplicate message for a finished photo does nothing.
    if store.is_completed(db, image_id):
        log("INFO", "already completed, skipping", imageId=image_id)
        return

    started = time.monotonic()
    try:
        # 2. Mark the photo as being worked on.
        store.mark_processing(db, image_id)

        # 3. Download the original and make the six copies.
        blob = gcs.bucket(bucket).blob(object_name)
        blob.reload()  # fetch metadata only (no download) so we can check the size first
        if blob.size is None:
            raise ValueError("could not determine the file size")
        if blob.size == 0:
            raise ValueError("not a valid image: file is empty")
        if blob.size > images.MAX_BYTES:
            raise ValueError(f"image too large: {blob.size} bytes (max {images.MAX_BYTES})")
        # Download exactly the version we just checked (a swapped file makes this fail), and
        # never read more than MAX_BYTES + 1 bytes (`end` is inclusive).
        original = blob.download_as_bytes(
            if_generation_match=blob.generation, start=0, end=images.MAX_BYTES
        )
        if len(original) > images.MAX_BYTES:
            raise ValueError(f"image too large (max {images.MAX_BYTES} bytes)")
        variants = images.make_variants(original)

        # 4. Save the copies; names depend only on imageId, so a rerun overwrites safely.
        out_bucket = gcs.bucket(processed_bucket_name(bucket))
        for variant, result in variants.items():
            ext = variant.rsplit(".", 1)[1]
            out_bucket.blob(output_object_name(image_id, variant)).upload_from_string(
                result["bytes"], content_type=CONTENT_TYPES[ext]
            )

        # 5. Mark completed and log the numbers the dashboards read.
        processing_ms = int((time.monotonic() - started) * 1000)
        store.mark_completed(db, image_id, variants, len(original), processing_ms)
        ratio = store.compression_ratio(len(original), store.summarize_outputs(variants))
        log(
            "INFO",
            "processing complete",
            imageId=image_id,
            processingMs=processing_ms,
            compressionRatio=ratio,
        )
    except Exception as e:
        log("ERROR", "processing failed", imageId=image_id, error=str(e))
        try:
            store.mark_failed(db, image_id, str(e))
        except Exception as inner:  # never let a status-write error hide the real one
            log("ERROR", "could not record failure", imageId=image_id, error=str(inner))
        raise  # re-raise so Pub/Sub redelivers; after max attempts it goes to the DLQ
