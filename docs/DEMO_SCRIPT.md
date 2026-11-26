# Demo script (Tue Dec 2)

Target length: about 10 minutes plus Q&A. The backup video (recorded Mon) follows the same order.

## Before you start (T-10 min)
- [ ] Open the Cloud Run URL and load `/healthz` to wake the instance from zero, then reload `/`
- [ ] Open these tabs in order: web app · Firestore `images` collection · Cloud Logging (query below) · Monitoring dashboard · Pub/Sub `image-uploads-dlq-sub`
- [ ] Put the demo files on the desktop: `good.jpg` (a phone photo with EXIF rotation and GPS), `big.png` (over 10 MB), `notes.pdf`, `corrupt.jpg` (a text file renamed to .jpg)
- [ ] Have the backup video ready to play if the network fails

Logging query:
```
resource.type="cloud_run_revision" jsonPayload.message=~"processing (complete|failed)"
```

## Flow

| # | Who | Do | Say |
|---|---|---|---|
| 1 | Om | Architecture slide | Event-driven: Cloud Run → Storage → Pub/Sub → Function → Firestore. Nothing runs when idle |
| 2 | Atharva | Web app: drop `good.jpg` | The browser gets a signed URL and uploads **straight to Cloud Storage**, so the web app never handles the bytes |
| 3 | Atharva | Watch the steps: Request → Upload → Process → Done | The upload triggers Pub/Sub, which triggers the function. The UI polls Firestore for the status |
| 4 | Atharva | Show thumbnails, the variant table, compression ratio, processing ms | Auto-rotated, EXIF/GPS removed, 3 sizes × WebP + JPEG |
| 5 | Atharva | Firestore tab: open the doc | The status went UPLOADED → PROCESSING → COMPLETED, with the outputs recorded |
| 6 | Atharva | Drop `notes.pdf`, then `big.png` | Rejected up front (wrong type / over 10 MB). Nothing is written or uploaded |
| 7 | Vidhya | Upload `corrupt.jpg` | The function marks it FAILED, logs an ERROR and retries. After 5 attempts the message lands in the DLQ |
| 8 | Vidhya | Logging, then DLQ subscription → Pull | Structured logs, the dead-lettered message |
| 9 | Vidhya | Idempotency: re-publish a message | The doc is already COMPLETED, so the function skips it |
| 10 | Vidhya | Dashboard + load-test slides | Latency avg/p95, failures, scaling at 10/50/100 concurrent |
| 11 | Atharva | Cost slide | About $0.18 per 1,000 images at list price, about $0 within the free tier |
| 12 | Atharva | Gallery on the web app | Every upload, newest first |

## If something breaks
- **Upload says "blocked (check bucket CORS)":** re-run `infra/03_cloud_run.sh`, or switch to the video
- **Stuck on "Waiting for the processor":** check that the function is deployed (Vidhya), then show the logs
- **Cold start is slow:** keep talking through step 2. The first request after scale-to-zero takes a few seconds
