# Smart Image Pipeline

A serverless, event-driven image processing pipeline on Google Cloud. Users upload product photos through a web app on Cloud Run. Each upload lands in Cloud Storage, which sends a Pub/Sub message that triggers a Cloud Function. The function auto-rotates the image, strips EXIF (GPS) data, resizes it to 150/800/1600px and compresses it to WebP + JPEG. Firestore tracks each image's status, and Cloud Logging handles monitoring.

## Architecture

```
User ──► Cloud Run (web app + REST API)
            │ 1. create Firestore doc {status: UPLOADED}, return signed upload URL
            ▼
   Cloud Storage  gs://<project>-uploads/raw/{imageId}.{ext}
            │ 2. OBJECT_FINALIZE notification
            ▼
        Pub/Sub  image-uploads ──(after N failures)──► image-uploads-dlq
            │ 3. triggers
            ▼
   Cloud Function (Python + Pillow): PROCESSING → resize/compress
            │
            ▼
   Cloud Storage  gs://<project>-processed/{imageId}/{thumb|medium|large}.{webp|jpg}
            │ 4. Firestore images/{imageId} → COMPLETED
            ▼
   Cloud Run UI shows status + download links
```

## Repo layout

```
infra/                  gcloud scripts: project, storage + Pub/Sub, function deploy, web deploy, monitoring
functions/processor/    Cloud Function (Python + Pillow): image variants, Firestore status, idempotency
app/                    Cloud Run web app: FastAPI + Dockerfile
tests/                  unit tests (pytest)
docs/                   cost model, demo script, evidence of the reliability checks
data/                   local test photos (gitignored)
```

## Phase 0/1 setup

Run these from the repo root, in your terminal or in Cloud Shell:

```bash
gcloud auth login
gcloud billing accounts list           # copy the ID of the account with the credits

cp .env.example .env                   # then fill in PROJECT_ID and BILLING_ACCOUNT_ID

infra/00_project.sh                    # project, billing link, APIs, $50 budget alert
infra/01_storage_messaging.sh          # buckets, Pub/Sub, notification, Firestore, service accounts
infra/99_smoke_test.sh path/to/photo.jpg   # upload → Pub/Sub message (screenshot for slides)
```

## Phase 3: web app (Cloud Run)

```bash
infra/03_cloud_run.sh                  # build + deploy as web-sa (min 0, max 3 instances), set bucket CORS
```

The script prints the public URL. The page uploads a photo straight to Cloud Storage with a signed URL, polls for the status, then shows the thumbnails, output sizes and compression ratio, plus a gallery of recent uploads.

| Endpoint | Does |
|---|---|
| `POST /images` `{filename, contentType, size}` | Checks the type (JPEG/PNG/WebP) and size (≤ 10 MB), creates `images/{id}` with status `UPLOADED`, returns `{imageId, uploadUrl, uploadHeaders}` |
| `GET /images/{id}` | `{status, outputs: {variant: {url, bytes, width, height}}, compressionRatio, processingMs, error}`. Signed download URLs once `COMPLETED` |
| `GET /images?limit=12` | Recent uploads, newest first, with a signed `thumb.webp` URL |
| `GET /health` | Liveness (`/healthz` works locally, but Cloud Run reserves it) |

Signed URLs need no key file. On Cloud Run the app signs through the IAM signBlob API as `web-sa`, using its own access token.

All scripts are safe to re-run. `infra/teardown.sh` removes the Phase 1 resources. The cleanest full cleanup is `gcloud projects delete <PROJECT_ID>`.

## Local development

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pytest

cd app && uvicorn main:app --reload    # http://localhost:8000
```

To use the real buckets locally: run `gcloud auth application-default login`, then start the app with `PROJECT_ID=<id> SIGNER_SERVICE_ACCOUNT=web-sa@<id>.iam.gserviceaccount.com`. User credentials cannot sign URLs, so the app signs as `web-sa`. This needs `roles/iam.serviceAccountTokenCreator` on `web-sa` for your user.

## Reliability

| Case | Behavior | Evidence |
|---|---|---|
| Valid photo | `UPLOADED` → `PROCESSING` → `COMPLETED`; six variants (150/800/1600 px, WebP + JPEG), EXIF/GPS stripped, auto-rotated | `docs/evidence-doc.pdf` |
| Corrupt file | Function sets `FAILED`, logs an `ERROR` and re-raises. Pub/Sub retries, and after 5 delivery attempts the message lands in `image-uploads-dlq` | `docs/evidence-doc.pdf` |
| Duplicate message | The doc is already `COMPLETED`, so the function skips it. Output paths come from `imageId`, so a re-run overwrites safely | `docs/evidence-doc.pdf` |
| Bad upload | Wrong type (not JPEG/PNG/WebP) or over 10 MB is rejected by the web app before anything is written. The function also limits formats, pixel count and bytes read | `tests/` |

Monitoring: log-based metrics for processing latency and failures, an alert policy that emails the team, and a dashboard (`infra/04_monitoring.sh`).

## Results

Measured on a single deployed upload (see `docs/evidence-doc.pdf`):

| Metric | Result |
|---|---|
| Processing time (`processingMs`) | 2,728 ms |
| Compression ratio (largest WebP vs original) | 37.6× |
| Reliability checks | 3 of 3 passed (success, dead-letter, duplicate) |
| Unit tests | 74 pass (`pytest`) |
| Estimated cost | about $0.18 per 1,000 images at list price, about $0 within the free tier ([docs/COST_MODEL.md](docs/COST_MODEL.md)) |

A load test at 10, 50 and 100 concurrent uploads is planned as a follow-up and is not part of these results.

Screenshots (web app, Firestore doc, dashboard, logs) are in `docs/evidence-doc.pdf`.

## Cost guardrails

- Everything scales to zero; keep `min-instances` at 0.
- A $50 budget alert is set with credits excluded, so it tracks how much credit is used. It alerts but does not stop spending.
- Originals in the uploads bucket are auto-deleted after 30 days (`infra/lifecycle-uploads.json`).
