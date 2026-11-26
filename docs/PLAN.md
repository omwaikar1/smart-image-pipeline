# Smart Image Pipeline: Completion Plan (Cloud demo Tue Dec 2)

Cloud-only project: Cloud Computing course, demo Tue Dec 2 (detail in `cloud_plan.md`).

**Team:** Om, Atharva, Vidhya · **Key dates:** joint end-to-end test Sat Nov 29 morning · code freeze Sun Nov 30, 23:59 · rehearsal Mon Dec 1 · demo Tue Dec 2

Rule: work through your own list in order, tick boxes as you go, and report when a block is done.

---

## Where things stand (checked 2026-11-26)

| Area | State |
|---|---|
| Phase 0: GCP project, APIs, budget | Done (`cc-final-image-pipeline`) |
| Phase 1: buckets, Pub/Sub + DLQ topic, notification, Firestore, service accounts | Done |
| Processing function | Skeleton: parses `imageId`, logs. Not deployed |
| Cloud Run app | Skeleton: `/healthz`, `/` work; image endpoints return 501. Not deployed |
| Monitoring, load test, report | Not started |
| Access | All three are project owners; all three are GitHub collaborators |
| Tests | 12 pass |

---

## Scope for Dec 2

**Must have**
- Live upload in the Cloud Run UI → Pub/Sub → Function → processed images + `COMPLETED` in Firestore
- Bad file → `FAILED`, error in Cloud Logging, retries, then the message lands in the dead-letter topic
- Duplicate message → no duplicate work
- Log-based metrics, one alert, one dashboard
- Load test (up to 100 concurrent uploads): avg/p95 latency, size reduction, failure rate, scaling, cost per 1,000 images
- Final slides + a recorded backup demo

**Nice to have:** gallery of past uploads and a progress indicator in the UI; Coldline lifecycle rule for originals.

**After the demo:** Terraform, CI/CD, CDN, auth, Vision API.

---

## Contracts (agree before starting, so all three can work in parallel)

1. **Paths** (fixed in `infra/config.sh`): upload `raw/{imageId}.{ext}`, outputs `{imageId}/{thumb|medium|large}.{webp|jpg}`
2. **Firestore doc** `images/{imageId}`: `status` (UPLOADED → PROCESSING → COMPLETED / FAILED), `originalName`, `contentType`, `originalBytes`, `outputs`, `compressionRatio`, `processingMs`, `error`, `createdAt`, `updatedAt`
3. **API**
   - `POST /images` body `{filename, contentType, size}` → `{imageId, uploadUrl}`
   - `GET /images/{id}` → `{status, outputs: {variant: {url, bytes, width, height}}, compressionRatio, processingMs, error}`
4. **Log fields:** success logs `message="processing complete"` with `imageId`, `processingMs`, `compressionRatio`. Failure logs `severity=ERROR`, `message="processing failed"` with `imageId`, `error`
5. **Image function** (Om writes it and calls it): `make_variants(data: bytes) -> dict[str, dict]`. Keys are `"thumb.webp"`, `"thumb.jpg"`, `"medium.webp"`, ... Each value is `{"bytes": <bytes>, "width": int, "height": int}`. Raises `ValueError` for anything that is not a valid image. Lives in `functions/processor/images.py`
6. **Git:** one branch each (`om/function`, `atharva/web`, `vidhya/ops`), small PRs into `main`, someone else reviews. Never commit `.env`, keys or photos

---

## Om: image logic + function core

Files: `functions/processor/images.py`, `functions/processor/main.py`

- [ ] `make_variants` per contract 5: `ImageOps.exif_transpose`, strip EXIF, 150/800/1600 px, WebP + JPEG q75. Tests with in-memory Pillow images (rotation, EXIF removed, sizes, corrupt input → `ValueError`)
- [ ] Firestore helpers: set `PROCESSING`, `COMPLETED` (with outputs, `compressionRatio`, `processingMs`), `FAILED` (with error). Tests with a fake client
- [ ] Idempotency: skip the message if the doc is already `COMPLETED`; output paths come from `imageId` so a re-run overwrites safely. Tests
- [ ] Wire `process_image`: download original → `make_variants` → upload variants → `COMPLETED`. On error set `FAILED`, log `ERROR`, re-raise so Pub/Sub retries. Log fields per contract 4
- [ ] Slides: architecture, event flow, how the function processes an image (resize/compress results)

## Atharva: web app + demo

Files: `app/main.py`, `app/templates/index.html`, `infra/03_cloud_run.sh`

- [x] `POST /images`: validate type (JPEG/PNG/WebP) and size (≤10 MB), create the Firestore doc first, return a signed PUT URL. Tests with fakes
- [ ] Prove signed URLs work on Cloud Run (no key file: sign through `web-sa` with `service_account_email` + `access_token`). Do this early; it is the riskiest step
- [x] `GET /images/{id}`: status + signed download URLs when `COMPLETED`
- [x] `index.html`: pick file → POST → PUT → poll status → show thumbnails, sizes and compression ratio; error states (bad type, too big, `FAILED`)
- [ ] CORS on the uploads bucket so browser PUTs work
- [ ] `infra/03_cloud_run.sh`: build + deploy as `web-sa`, min instances 0, max-instances cap
- [ ] Cost model: Functions, Run, Storage, Pub/Sub, Firestore per 1,000 images, from GCP pricing + the real billing report
- [ ] Demo script (what to click, in what order), README (diagram, screenshots, results), web app slides, and assemble the full deck from everyone's slides
- [x] Nice to have: gallery of recent uploads, progress indicator

## Vidhya: deployment, reliability, monitoring + load test

Files: `infra/02_function.sh`, `infra/04_monitoring.sh`, `tests/load/`

- [ ] `infra/02_function.sh`: deploy the function (gen2, Pub/Sub trigger on `image-uploads`, `processor-sa`, 512 MB–1 GB, max-instances cap). First deploy can use Om's current code; redeploy as it improves
- [ ] Dead-letter policy on the Eventarc subscription (max 5 delivery attempts) and the `roles/pubsub.subscriber` grant (see the note in `infra/01_storage_messaging.sh`)
- [ ] Reliability checks, written down with output: good file → `COMPLETED`; corrupt file → `FAILED` → DLQ; same message sent twice → no rework
- [ ] Collect ~20 test photos of mixed sizes (keep out of git, `data/` is ignored)
- [ ] Load-test script (`tests/load/`): N concurrent uploads straight to `raw/`, then read Firestore for timings
- [ ] `infra/04_monitoring.sh`: log-based metrics for processing latency and failures (from contract 4), alert policy on failures / DLQ messages that emails the team
- [ ] Dashboard (latency, failures, function instances) + screenshot
- [ ] Run the load test at 10, 50, 100 concurrent: avg/p95 latency, size reduction %, failure rate, instance count
- [ ] Charts + results slides, plus slides on reliability (retries, DLQ, idempotency) and IAM / least privilege

---

## Everyone

- [ ] Joint end-to-end test from the public URL (Sat morning); fix what it finds
- [ ] Code freeze Sun 23:59: merge to `main`, tests pass, deployed version = `main`
- [ ] Mon: record the backup demo video, rehearse timed, decide who presents which part, check costs (everything scales to zero, budget alert not hit)
- [ ] Tue: demo. Warm up the Cloud Run URL 5 minutes before (first request after scale-to-zero is slow)

Suggested presenting split: Atharva the web app + live demo, Om architecture + image processing, Vidhya reliability, monitoring + results. Confirm at rehearsal.

---

## Dependencies and risks

| Risk | Plan |
|---|---|
| Vidhya's deploy and reliability checks need Om's function | Vidhya deploys the skeleton first to get the pipeline and permissions working, then redeploys as Om's code lands |
| Atharva's UI needs the deployed function | Build against fakes first; real test at the joint end-to-end test |
| Vidhya's metrics need real logs | Define them from contract 4; verify once the function is live |
| Signed URLs fail on Cloud Run | `web-sa` already has `serviceAccountTokenCreator` on itself; Atharva tests this first |
| Browser PUT blocked | Bucket CORS must allow `PUT` from the Cloud Run origin |
| Pillow out of memory on big photos | Function memory 512 MB–1 GB; reject files over 10 MB |
| Load test burns credits | Cap max instances; 100 images is only cents; delete outputs afterwards |
| Live demo breaks | Backup video from Mon; screenshots in the slides |

**Daily sync (10 min, evening):** what's done, what's blocked, update the checkboxes here.

---

## After Dec 2
1. Portfolio v2: Terraform, GitHub Actions CI/CD, Vision API, CDN (`cloud_plan.md` §7)
2. If not keeping it live: `gcloud projects delete cc-final-image-pipeline` after grading; drop teammates from Owner to Editor

## To-do (not steps)
- [ ] Send each teammate the `.env` values privately, never through git
- [ ] Check Vidhya and Atharva can see billing / costs (Billing Account Viewer)
- [ ] Commit the VIP-scaffold removal and open a PR

## Progress log
- 2026-11-26: Analysed repo + GCP state. Phase 0/1 deployed; everything else is a skeleton.
- 2026-11-26: Cloud-only project. Plan split by person, with the work balanced across all three.
- 2026-11-26: Om takes the image logic; Vidhya takes deploy, dead-letter and reliability checks, monitoring and load test.
- 2026-11-26: Atharva (`atharva/web`): POST/GET/list endpoints with keyless signing, UI with progress + gallery, 19 new tests. `03_cloud_run.sh` (deploy + CORS), cost-model draft and demo script written; still to run and verify on GCP.
