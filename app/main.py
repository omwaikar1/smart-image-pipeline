"""Web app + REST API, deployed on Cloud Run.

Upload flow:
    1. POST /images            -> create images/{imageId} {status: UPLOADED}, return a signed PUT URL
    2. browser PUTs the file   -> gs://<project>-uploads/raw/{imageId}.{ext} (triggers the pipeline)
    3. GET /images/{imageId}   -> status + signed download URLs once COMPLETED
    4. GET /images             -> recent uploads (gallery)

Signed URLs are made without a key file: on Cloud Run the app runs as web-sa, and
the URL is signed through the IAM signBlob API using web-sa's own access token
(web-sa has roles/iam.serviceAccountTokenCreator on itself, see infra/01).
"""
import datetime as dt
import os
import re
import threading
import uuid
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

# ---------------------------------------------------------------- config

PROJECT_ID = os.environ.get("PROJECT_ID") or os.environ.get("GOOGLE_CLOUD_PROJECT", "")
UPLOAD_BUCKET = os.environ.get("UPLOAD_BUCKET") or f"{PROJECT_ID}-uploads"
PROCESSED_BUCKET = os.environ.get("PROCESSED_BUCKET") or f"{PROJECT_ID}-processed"
UPLOAD_PREFIX = "raw/"
COLLECTION = "images"
# Optional: sign as this service account (e.g. web-sa when running locally with user credentials)
SIGNER_EMAIL = os.environ.get("SIGNER_SERVICE_ACCOUNT", "")

MAX_BYTES = 10 * 1024 * 1024
CONTENT_TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
UPLOAD_URL_TTL = dt.timedelta(minutes=15)
DOWNLOAD_URL_TTL = dt.timedelta(hours=1)
IMAGE_ID_RE = re.compile(r"^[0-9a-f]{32}$")

# Header the browser must send with the PUT; GCS rejects bodies outside the range.
SIZE_HEADER = "x-goog-content-length-range"


# ---------------------------------------------------------------- services (swapped for fakes in tests)

# sign(bucket, object_name, method, expiration, content_type, headers) -> url
Signer = Callable[[str, str, str, dt.timedelta, Optional[str], Optional[dict]], str]


@dataclass
class Services:
    db: Any        # google.cloud.firestore.Client (or a fake)
    sign: Signer


class GcsSigner:
    """V4 signed URLs on Cloud Run without a key file (signBlob via the SA's access token)."""

    def __init__(self) -> None:
        import google.auth
        from google.cloud import storage

        self._credentials, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
        self._client = storage.Client(project=PROJECT_ID or None, credentials=self._credentials)
        self._lock = threading.Lock()

    def _token(self) -> str:
        from google.auth.transport.requests import Request as AuthRequest

        with self._lock:
            if not self._credentials.valid:
                self._credentials.refresh(AuthRequest())
            return self._credentials.token

    def __call__(self, bucket, object_name, method, expiration, content_type=None, headers=None):
        token = self._token()
        email = SIGNER_EMAIL or getattr(self._credentials, "service_account_email", None)
        if not email:
            raise RuntimeError(
                "No service account to sign with. Locally, set SIGNER_SERVICE_ACCOUNT=web-sa@..."
            )
        blob = self._client.bucket(bucket).blob(object_name)
        return blob.generate_signed_url(
            version="v4",
            expiration=expiration,
            method=method,
            content_type=content_type,
            headers=headers,
            service_account_email=email,
            access_token=token,
        )


@lru_cache(maxsize=1)
def get_services() -> Services:
    from google.cloud import firestore

    return Services(db=firestore.Client(project=PROJECT_ID or None), sign=GcsSigner())


def server_timestamp():
    from google.cloud import firestore

    return firestore.SERVER_TIMESTAMP


# ---------------------------------------------------------------- app

app = FastAPI(title="Smart Image Pipeline")
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")


class CreateImageRequest(BaseModel):
    filename: str
    contentType: str
    size: int


# Cloud Run's frontend reserves /healthz (Google 404), so /health is the one to use there.
@app.get("/health")
@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    context = {"max_bytes": MAX_BYTES, "content_types": list(CONTENT_TYPES)}
    return templates.TemplateResponse(request, "index.html", context)


@app.post("/images", status_code=201)
def create_image(body: CreateImageRequest, services: Services = Depends(get_services)) -> dict:
    content_type = body.contentType.lower()
    if content_type not in CONTENT_TYPES:
        raise HTTPException(415, f"Unsupported type {body.contentType!r}. Use JPEG, PNG or WebP.")
    if body.size <= 0:
        raise HTTPException(400, "File is empty.")
    if body.size > MAX_BYTES:
        raise HTTPException(413, f"File is too big ({body.size} bytes). The limit is 10 MB.")

    image_id = uuid.uuid4().hex
    object_name = f"{UPLOAD_PREFIX}{image_id}.{CONTENT_TYPES[content_type]}"
    now = server_timestamp()

    # Create the doc FIRST so the function always finds it, even if it runs immediately.
    services.db.collection(COLLECTION).document(image_id).set(
        {
            "status": "UPLOADED",
            "originalName": body.filename[:200],
            "contentType": content_type,
            "originalBytes": body.size,
            "createdAt": now,
            "updatedAt": now,
        }
    )

    upload_headers = {SIZE_HEADER: f"0,{MAX_BYTES}"}
    upload_url = services.sign(
        UPLOAD_BUCKET, object_name, "PUT", UPLOAD_URL_TTL, content_type, upload_headers
    )
    return {
        "imageId": image_id,
        "uploadUrl": upload_url,
        # The browser must send exactly these headers with the PUT (they are part of the signature)
        "uploadHeaders": {"Content-Type": content_type, **upload_headers},
    }


def _signed_outputs(image_id: str, outputs: dict, services: Services, only=None) -> dict:
    """{variant: {bytes, width, height, [path]}} -> {variant: {url, bytes, width, height}}.

    Each URL costs one signBlob call, so `only` limits which variants are signed.
    """
    result = {}
    for variant, info in sorted((outputs or {}).items()):
        if only is not None and variant not in only:
            continue
        info = info or {}
        path = info.get("path") or f"{image_id}/{variant}"
        result[variant] = {
            "url": services.sign(PROCESSED_BUCKET, path, "GET", DOWNLOAD_URL_TTL, None, None),
            "bytes": info.get("bytes"),
            "width": info.get("width"),
            "height": info.get("height"),
        }
    return result


def _to_response(image_id: str, data: dict, services: Services, only=None) -> dict:
    status = data.get("status")
    outputs = {}
    if status == "COMPLETED":
        outputs = _signed_outputs(image_id, data.get("outputs"), services, only)
    return {
        "imageId": image_id,
        "status": status,
        "originalName": data.get("originalName"),
        "originalBytes": data.get("originalBytes"),
        "outputs": outputs,
        "compressionRatio": data.get("compressionRatio"),
        "processingMs": data.get("processingMs"),
        "error": data.get("error"),
    }


@app.get("/images/{image_id}")
def get_image(image_id: str, services: Services = Depends(get_services)) -> dict:
    if not IMAGE_ID_RE.match(image_id):
        raise HTTPException(404, "Image not found.")
    snapshot = services.db.collection(COLLECTION).document(image_id).get()
    if not snapshot.exists:
        raise HTTPException(404, "Image not found.")
    return _to_response(image_id, snapshot.to_dict() or {}, services)


@app.get("/images")
def list_images(
    limit: int = Query(12, ge=1, le=50), services: Services = Depends(get_services)
) -> dict:
    """Most recent uploads, newest first (gallery)."""
    from google.cloud.firestore import Query as FsQuery

    query = (
        services.db.collection(COLLECTION)
        .order_by("createdAt", direction=FsQuery.DESCENDING)
        .limit(limit)
    )
    only = {"thumb.webp"}  # one thumbnail per image is enough for the gallery
    return {"images": [_to_response(s.id, s.to_dict() or {}, services, only) for s in query.stream()]}
