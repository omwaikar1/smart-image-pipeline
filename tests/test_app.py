import importlib.util
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# Load app/main.py under a unique name (functions/processor/ also has a main.py)
_spec = importlib.util.spec_from_file_location(
    "app_main", Path(__file__).parents[1] / "app" / "main.py"
)
app_main = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app_main)


# ---------------------------------------------------------------- fakes

class FakeSnapshot:
    def __init__(self, doc_id, data):
        self.id = doc_id
        self._data = data

    @property
    def exists(self):
        return self._data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class FakeDocument:
    def __init__(self, store, doc_id):
        self._store, self.id = store, doc_id

    def set(self, data):
        self._store[self.id] = dict(data)

    def get(self):
        return FakeSnapshot(self.id, self._store.get(self.id))


class FakeQuery:
    def __init__(self, store, field=None, descending=False, limit=None):
        self._store, self._field, self._desc, self._limit = store, field, descending, limit

    def order_by(self, field, direction=None):
        return FakeQuery(self._store, field, direction == "DESCENDING", self._limit)

    def limit(self, n):
        return FakeQuery(self._store, self._field, self._desc, n)

    def stream(self):
        items = list(self._store.items())
        if self._field:
            items.sort(key=lambda kv: kv[1].get(self._field), reverse=self._desc)
        return [FakeSnapshot(k, v) for k, v in items[: self._limit]]


class FakeCollection(FakeQuery):
    def document(self, doc_id):
        return FakeDocument(self._store, doc_id)


class FakeDb:
    def __init__(self):
        self.docs = {}

    def collection(self, name):
        assert name == "images"
        return FakeCollection(self.docs)


class FakeSigner:
    def __init__(self):
        self.calls = []

    def __call__(self, bucket, object_name, method, expiration, content_type=None, headers=None):
        self.calls.append(
            {"bucket": bucket, "object": object_name, "method": method,
             "contentType": content_type, "headers": headers}
        )
        return f"https://signed.example/{bucket}/{object_name}?method={method}"


@pytest.fixture
def fakes(monkeypatch):
    db, signer = FakeDb(), FakeSigner()
    services = app_main.Services(db=db, sign=signer)
    app_main.app.dependency_overrides[app_main.get_services] = lambda: services
    monkeypatch.setattr(app_main, "server_timestamp", lambda: "NOW")
    yield db, signer
    app_main.app.dependency_overrides.clear()


client = TestClient(app_main.app)

ID = "0123456789abcdef0123456789abcdef"
COMPLETED_DOC = {
    "status": "COMPLETED",
    "originalName": "shoe.jpg",
    "originalBytes": 2_000_000,
    "createdAt": 2,
    "compressionRatio": 8.5,
    "processingMs": 1234,
    "outputs": {
        "thumb.webp": {"bytes": 4000, "width": 150, "height": 100},
        "medium.jpg": {"bytes": 90000, "width": 800, "height": 533},
    },
}


def create(**overrides):
    body = {"filename": "shoe.jpg", "contentType": "image/jpeg", "size": 123_456, **overrides}
    return client.post("/images", json=body)


# ---------------------------------------------------------------- basics

@pytest.mark.parametrize("path", ["/health", "/healthz"])
def test_health(path):
    response = client.get(path)
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_index_renders():
    response = client.get("/")
    assert response.status_code == 200
    assert "Smart Image Pipeline" in response.text
    assert 'type="file"' in response.text


# ---------------------------------------------------------------- POST /images

def test_create_image_writes_doc_then_returns_signed_put(fakes):
    db, signer = fakes
    response = create()
    assert response.status_code == 201
    body = response.json()

    image_id = body["imageId"]
    assert app_main.IMAGE_ID_RE.match(image_id)
    assert db.docs[image_id] == {
        "status": "UPLOADED",
        "originalName": "shoe.jpg",
        "contentType": "image/jpeg",
        "originalBytes": 123_456,
        "createdAt": "NOW",
        "updatedAt": "NOW",
    }

    [call] = signer.calls
    assert call["bucket"] == app_main.UPLOAD_BUCKET
    assert call["object"] == f"raw/{image_id}.jpg"
    assert call["method"] == "PUT"
    assert call["contentType"] == "image/jpeg"
    assert call["headers"] == {"x-goog-content-length-range": f"0,{app_main.MAX_BYTES}"}
    assert body["uploadUrl"].startswith("https://signed.example/")
    assert body["uploadHeaders"]["Content-Type"] == "image/jpeg"


@pytest.mark.parametrize("content_type, ext", [("image/png", "png"), ("image/webp", "webp"),
                                               ("IMAGE/JPEG", "jpg")])
def test_create_image_extension_from_type(fakes, content_type, ext):
    _, signer = fakes
    image_id = create(contentType=content_type).json()["imageId"]
    assert signer.calls[0]["object"] == f"raw/{image_id}.{ext}"


@pytest.mark.parametrize(
    "overrides, status",
    [
        ({"contentType": "image/gif"}, 415),
        ({"contentType": "application/pdf"}, 415),
        ({"size": 10 * 1024 * 1024 + 1}, 413),
        ({"size": 0}, 400),
    ],
)
def test_create_image_rejects_bad_input_without_writing(fakes, overrides, status):
    db, signer = fakes
    assert create(**overrides).status_code == status
    assert db.docs == {} and signer.calls == []


def test_create_image_accepts_exactly_10_mb(fakes):
    assert create(size=10 * 1024 * 1024).status_code == 201


def test_create_image_requires_body(fakes):
    assert client.post("/images", json={}).status_code == 422


# ---------------------------------------------------------------- GET /images/{id}

def test_get_image_pending_has_no_urls(fakes):
    db, signer = fakes
    db.docs[ID] = {"status": "PROCESSING", "originalBytes": 5}
    body = client.get(f"/images/{ID}").json()
    assert body["status"] == "PROCESSING"
    assert body["outputs"] == {}
    assert signer.calls == []


def test_get_image_completed_signs_every_variant(fakes):
    db, signer = fakes
    db.docs[ID] = COMPLETED_DOC
    body = client.get(f"/images/{ID}").json()
    assert body["status"] == "COMPLETED"
    assert body["compressionRatio"] == 8.5
    assert body["processingMs"] == 1234
    assert body["outputs"]["thumb.webp"] == {
        "url": f"https://signed.example/{app_main.PROCESSED_BUCKET}/{ID}/thumb.webp?method=GET",
        "bytes": 4000, "width": 150, "height": 100,
    }
    assert {c["object"] for c in signer.calls} == {f"{ID}/thumb.webp", f"{ID}/medium.jpg"}
    assert all(c["method"] == "GET" for c in signer.calls)


def test_get_image_uses_stored_path_if_present(fakes):
    db, signer = fakes
    db.docs[ID] = {"status": "COMPLETED", "outputs": {"thumb.webp": {"path": "custom/t.webp"}}}
    client.get(f"/images/{ID}")
    assert signer.calls[0]["object"] == "custom/t.webp"


def test_get_image_failed_returns_error(fakes):
    db, _ = fakes
    db.docs[ID] = {"status": "FAILED", "error": "cannot identify image file"}
    body = client.get(f"/images/{ID}").json()
    assert body["status"] == "FAILED"
    assert body["error"] == "cannot identify image file"
    assert body["outputs"] == {}


@pytest.mark.parametrize("image_id", ["f" * 32, "not-an-id", "..%2Fetc"])
def test_get_image_not_found(fakes, image_id):
    assert client.get(f"/images/{image_id}").status_code == 404


# ---------------------------------------------------------------- GET /images (gallery)

def test_list_images_newest_first_with_thumbnail_only(fakes):
    db, signer = fakes
    db.docs["a" * 32] = {"status": "UPLOADED", "createdAt": 1}
    db.docs[ID] = COMPLETED_DOC
    images = client.get("/images?limit=5").json()["images"]
    assert [im["imageId"] for im in images] == [ID, "a" * 32]
    assert list(images[0]["outputs"]) == ["thumb.webp"]
    assert len(signer.calls) == 1


def test_list_images_limit(fakes):
    db, _ = fakes
    for i in range(5):
        db.docs[f"{i:032x}"] = {"status": "UPLOADED", "createdAt": i}
    assert len(client.get("/images?limit=2").json()["images"]) == 2
    assert client.get("/images?limit=500").status_code == 422


# ---------------------------------------------------------------- real signer, IAM call mocked

def test_gcs_signer_signs_through_iam_without_key_file(monkeypatch):
    import base64
    import datetime as dt

    import google.auth
    from google.cloud.storage import _signing

    from google.auth.credentials import Credentials

    class FakeCreds(Credentials):  # like Cloud Run's metadata-server credentials: no private key
        service_account_email = "web-sa@proj.iam.gserviceaccount.com"

        def refresh(self, request):
            self.token = "tok"

    monkeypatch.setattr(google.auth, "default", lambda scopes=None: (FakeCreds(), "proj"))
    seen = {}

    def fake_sign_message(message, access_token, service_account_email, *args, **kwargs):
        seen.update(token=access_token, email=service_account_email)
        return base64.b64encode(b"sig").decode()

    monkeypatch.setattr(_signing, "_sign_message", fake_sign_message)
    signer = app_main.GcsSigner()
    url = signer("bkt", "raw/x.jpg", "PUT", dt.timedelta(minutes=15), "image/jpeg",
                 {"x-goog-content-length-range": "0,10"})

    assert url.startswith("https://storage.googleapis.com/bkt/raw/x.jpg?")
    assert "X-Goog-Signature=" in url and "x-goog-content-length-range" in url
    assert seen == {"token": "tok", "email": "web-sa@proj.iam.gserviceaccount.com"}
