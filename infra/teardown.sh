#!/usr/bin/env bash
# Deletes what 01_storage_messaging.sh and 03_cloud_run.sh created (buckets AND their images, topics,
# service accounts). Firestore is left alone. The cleanest full cleanup after the
# course is deleting the whole project:  gcloud projects delete $PROJECT_ID
set -euo pipefail
source "$(dirname "$0")/config.sh"

echo "This permanently deletes the web app, buckets (including every image), topics and"
echo "service accounts in project: $PROJECT_ID"
read -r -p "Type the project ID to confirm: " CONFIRM
[[ "$CONFIRM" == "$PROJECT_ID" ]] || { echo "Aborted."; exit 1; }

gcloud config set project "$PROJECT_ID" >/dev/null

log "Cloud Run web app"
gcloud run services delete "${WEB_SERVICE:-image-web}" --region="$REGION" --quiet 2>/dev/null || true

log "Bucket notifications"
gcloud storage buckets notifications delete "gs://$UPLOAD_BUCKET" 2>/dev/null || true

log "Buckets"
for bucket in "$UPLOAD_BUCKET" "$PROCESSED_BUCKET"; do
  gcloud storage rm --recursive "gs://$bucket" 2>/dev/null || true
done

log "Pub/Sub"
gcloud pubsub subscriptions delete "$DLQ_SUB" --quiet 2>/dev/null || true
for topic in "$TOPIC" "$DLQ_TOPIC"; do
  gcloud pubsub topics delete "$topic" --quiet 2>/dev/null || true
done

log "Service accounts"
for email in "$WEB_SA_EMAIL" "$PROCESSOR_SA_EMAIL"; do
  gcloud iam service-accounts delete "$email" --quiet 2>/dev/null || true
done

log "Teardown done (Firestore data kept)."
