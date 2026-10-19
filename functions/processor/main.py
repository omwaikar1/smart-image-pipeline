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

import functions_framework

UPLOAD_PREFIX = "raw/"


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

    # TODO(Phase 2):
    #   1. Idempotency: read images/{imageId}; return if status == COMPLETED.
    #   2. Set status PROCESSING.
    #   3. Download original; validate type/size; auto-rotate (ImageOps.exif_transpose).
    #   4. Make thumb (150px), medium (800px), large (1600px) as WebP + JPEG (q~75); EXIF dropped.
    #   5. Upload to the processed bucket at {imageId}/{variant}.{ext}.
    #   6. Set status COMPLETED with outputs, compressionRatio, processingMs.
    #   On error: set status FAILED + error, log ERROR, then re-raise so Pub/Sub retries.
