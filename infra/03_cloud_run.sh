#!/usr/bin/env bash
# Phase 3: build + deploy the web app to Cloud Run as web-sa, then set CORS on the
# uploads bucket so the browser can PUT straight to Cloud Storage.
# Safe to re-run: each run deploys a new revision and rewrites the CORS config.
set -euo pipefail
source "$(dirname "$0")/config.sh"

SERVICE="${WEB_SERVICE:-image-web}"
MAX_INSTANCES="${WEB_MAX_INSTANCES:-3}"   # cost cap; the app is light, 3 is plenty for the demo

gcloud config set project "$PROJECT_ID" >/dev/null
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"

log "Deploying $SERVICE from app/ (Cloud Build, then Cloud Run) as $WEB_SA_EMAIL"
gcloud run deploy "$SERVICE" \
  --source="$ROOT_DIR/app" \
  --region="$REGION" \
  --service-account="$WEB_SA_EMAIL" \
  --allow-unauthenticated \
  --min-instances=0 \
  --max-instances="$MAX_INSTANCES" \
  --memory=512Mi \
  --cpu=1 \
  --concurrency=80 \
  --timeout=60 \
  --set-env-vars="PROJECT_ID=$PROJECT_ID,UPLOAD_BUCKET=$UPLOAD_BUCKET,PROCESSED_BUCKET=$PROCESSED_BUCKET" \
  --quiet

URL="$(gcloud run services describe "$SERVICE" --region="$REGION" --format='value(status.url)')"
# Cloud Run serves the same service on two hostnames; allow both, plus local dev.
ALT_URL="https://${SERVICE}-${PROJECT_NUMBER}.${REGION}.run.app"

log "CORS on gs://$UPLOAD_BUCKET (browser PUT from $URL)"
CORS_FILE="$(mktemp)"
trap 'rm -f "$CORS_FILE"' EXIT
cat > "$CORS_FILE" <<EOF
[
  {
    "origin": ["$URL", "$ALT_URL", "http://localhost:8000", "http://127.0.0.1:8000"],
    "method": ["PUT", "GET", "OPTIONS"],
    "responseHeader": ["Content-Type", "x-goog-content-length-range"],
    "maxAgeSeconds": 3600
  }
]
EOF
gcloud storage buckets update "gs://$UPLOAD_BUCKET" --cors-file="$CORS_FILE"

log "Health check"
if curl -fsS "$URL/healthz"; then
  echo
else
  echo "    /healthz did not answer yet. Check: gcloud run services logs read $SERVICE --region=$REGION" >&2
fi

log "Phase 3 done. Web app: $URL"
