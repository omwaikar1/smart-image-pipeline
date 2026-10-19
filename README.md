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
infra/                  gcloud setup scripts (Phase 0/1); Terraform later
functions/processor/    Cloud Function (Phase 2)
app/                    Cloud Run web app: FastAPI + Dockerfile (Phase 3)
vip/                    image algorithms from the VIP course
tests/                  unit tests (pytest)
notebooks/, data/       VIP experiments and sample images (data/ is gitignored)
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

All scripts are safe to re-run. `infra/teardown.sh` removes the Phase 1 resources. The cleanest full cleanup is `gcloud projects delete <PROJECT_ID>`.

## Local development

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pytest

cd app && uvicorn main:app --reload    # http://localhost:8000
```

## Cost guardrails

- Everything scales to zero; keep `min-instances` at 0.
- A $50 budget alert is set with credits excluded, so it tracks how much credit is used. It alerts but does not stop spending.
- Originals in the uploads bucket are auto-deleted after 30 days (`infra/lifecycle-uploads.json`).
