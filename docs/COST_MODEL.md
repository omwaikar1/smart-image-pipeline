# Cost model: per 1,000 images

Draft from GCP list prices (us-central1, Tier 1). **Before the slides:** check each price on the linked pricing page, and fill in the "Actual" column from the billing report after the load test (Billing → Reports, filter project `cc-final-image-pipeline`, group by SKU).

## Assumptions (update after the load test)

| Input | Value | Source |
|---|---|---|
| Avg original size | 3 MB | test photo set |
| Avg outputs per image (6 files) | 0.6 MB total | load test, Firestore `outputs` |
| Function: memory / time per image | 1 GiB, ~2 s at 1 vCPU | load test `processingMs` |
| Web app requests per image | ~12 (1 POST, ~10 polls, page/gallery) | UI poll interval 1.5 s |
| Storage ops per image | Class A: 1 upload + 6 writes = 7; Class B: 1 read + ~3 downloads | |
| Firestore per image | 3 writes (UPLOADED, PROCESSING, COMPLETED); ~12 reads | |
| Pub/Sub per image | 1 message (billed at the 1 KB minimum) | |

## Estimate

| Service | Unit price (list) | Per 1,000 images | Actual |
|---|---|---|---|
| Cloud Run functions (gen2) CPU | $0.000024 / vCPU-s | 2,000 vCPU-s → **$0.048** | |
| Cloud Run functions (gen2) memory | $0.0000025 / GiB-s | 2,000 GiB-s → **$0.005** | |
| Cloud Run functions invocations | $0.40 / million | **$0.0004** | |
| Cloud Run web app (requests + CPU) | $0.40 / million req + CPU as above | 12k req + ~100 vCPU-s → **$0.007** | |
| Cloud Storage, stored (1 month) | $0.020 / GB-month | 3.6 GB → **$0.072** | |
| Cloud Storage Class A ops | $0.005 / 1,000 | 7,000 → **$0.035** | |
| Cloud Storage Class B ops | $0.0004 / 1,000 | 4,000 → **$0.002** | |
| Pub/Sub | $40 / TiB | ~1 MB → **< $0.001** | |
| Firestore writes | $0.18 / 100k | 3,000 → **$0.005** | |
| Firestore reads | $0.06 / 100k | 12,000 → **$0.007** | |
| Cloud Logging | first 50 GiB/month free | **$0** | |
| **Total (list price, no free tier)** | | **≈ $0.18** (+ ~$0.07 internet egress if every output is downloaded once) | |

**With the free tier, the demo and load test cost about $0.** Cloud Run gives 180k vCPU-s and 2M requests a month, Firestore gives 50k reads and 20k writes a day, and Storage gives 5 GB-month in us-central1.

**What drives the cost:** function CPU time and Storage (stored originals and write ops). Two levers already in place: the 30-day lifecycle rule on originals, and capped max instances. Moving originals to Coldline is the next lever (nice to have).

## Pricing pages
- Cloud Run (also covers Cloud Run functions gen2): https://cloud.google.com/run/pricing
- Cloud Storage: https://cloud.google.com/storage/pricing
- Pub/Sub: https://cloud.google.com/pubsub/pricing
- Firestore: https://cloud.google.com/firestore/pricing
- Cloud Logging: https://cloud.google.com/stackdriver/pricing
