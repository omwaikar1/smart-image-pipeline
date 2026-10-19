#!/usr/bin/env bash
# Phase 1: buckets, Pub/Sub topics + bucket notification, Firestore, service accounts.
# Safe to re-run: each step checks whether it is already done.
set -euo pipefail
source "$(dirname "$0")/config.sh"

gcloud config set project "$PROJECT_ID" >/dev/null
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"

# ---------------------------------------------------------------- Storage
create_bucket() {
  local bucket="$1"
  if gcloud storage buckets describe "gs://$bucket" >/dev/null 2>&1; then
    skip "gs://$bucket"
  else
    # Private: uniform access (IAM only, no per-object ACLs) + block public access
    gcloud storage buckets create "gs://$bucket" \
      --location="$REGION" \
      --uniform-bucket-level-access \
      --public-access-prevention
  fi
}

log "Buckets"
create_bucket "$UPLOAD_BUCKET"
create_bucket "$PROCESSED_BUCKET"

log "Lifecycle rule on uploads bucket (auto-delete originals after 30 days)"
gcloud storage buckets update "gs://$UPLOAD_BUCKET" \
  --lifecycle-file="$INFRA_DIR/lifecycle-uploads.json"

# ---------------------------------------------------------------- Pub/Sub
create_topic() {
  local topic="$1"
  if gcloud pubsub topics describe "$topic" >/dev/null 2>&1; then
    skip "topic $topic"
  else
    gcloud pubsub topics create "$topic"
  fi
}

log "Pub/Sub topics"
create_topic "$TOPIC"
create_topic "$DLQ_TOPIC"

# Messages sent to a topic with no subscription are dropped, so give the
# dead-letter topic a subscription we can pull from to inspect failures.
if gcloud pubsub subscriptions describe "$DLQ_SUB" >/dev/null 2>&1; then
  skip "subscription $DLQ_SUB"
else
  gcloud pubsub subscriptions create "$DLQ_SUB" --topic="$DLQ_TOPIC" \
    --message-retention-duration=7d
fi

log "Allow Cloud Storage to publish to $TOPIC"
# (the command pads its output with a blank line and spaces, so strip whitespace)
GCS_AGENT="$(gcloud storage service-agent --project="$PROJECT_ID" | tr -d '[:space:]')"
retry gcloud pubsub topics add-iam-policy-binding "$TOPIC" \
  --member="serviceAccount:$GCS_AGENT" --role="roles/pubsub.publisher" >/dev/null

log "Allow Pub/Sub to forward failed messages to $DLQ_TOPIC"
PUBSUB_AGENT="service-${PROJECT_NUMBER}@gcp-sa-pubsub.iam.gserviceaccount.com"
retry gcloud pubsub topics add-iam-policy-binding "$DLQ_TOPIC" \
  --member="serviceAccount:$PUBSUB_AGENT" --role="roles/pubsub.publisher" >/dev/null
# NOTE (Phase 2): after deploying the function, attach the dead-letter policy to
# the subscription Eventarc creates for it, and grant $PUBSUB_AGENT
# roles/pubsub.subscriber on that subscription.

log "Bucket notification: gs://$UPLOAD_BUCKET/$UPLOAD_PREFIX* -> $TOPIC (OBJECT_FINALIZE)"
if gcloud storage buckets notifications list "gs://$UPLOAD_BUCKET" --format='value(topic)' \
    | grep -q "topics/$TOPIC\$"; then
  skip "notification to $TOPIC"
else
  gcloud storage buckets notifications create "gs://$UPLOAD_BUCKET" \
    --topic="$TOPIC" \
    --event-types=OBJECT_FINALIZE \
    --object-prefix="$UPLOAD_PREFIX" \
    --payload-format=json
fi

# ---------------------------------------------------------------- Firestore
log "Firestore (native mode) in $REGION. The location cannot be changed later."
if gcloud firestore databases describe --database='(default)' >/dev/null 2>&1; then
  skip "Firestore (default) database"
else
  gcloud firestore databases create --location="$REGION" --type=firestore-native
fi

# ---------------------------------------------------------------- IAM
create_sa() {
  local name="$1" display="$2"
  local email="${name}@${PROJECT_ID}.iam.gserviceaccount.com"
  if gcloud iam service-accounts describe "$email" >/dev/null 2>&1; then
    skip "service account $email"
  else
    gcloud iam service-accounts create "$name" --display-name="$display"
    sleep 10  # new service accounts take a few seconds to become usable in IAM bindings
  fi
}

bucket_role() {  # bucket_role <bucket> <sa-email> <role>
  gcloud storage buckets add-iam-policy-binding "gs://$1" \
    --member="serviceAccount:$2" --role="$3" >/dev/null
}

project_role() {  # project_role <sa-email> <role>
  gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member="serviceAccount:$1" --role="$2" --condition=None >/dev/null
}

log "Service accounts (least privilege)"
create_sa "$PROCESSOR_SA" "Image processor (Cloud Function)"
create_sa "$WEB_SA" "Web app (Cloud Run)"

log "Roles for $PROCESSOR_SA: read uploads, write processed, Firestore, logs"
bucket_role "$UPLOAD_BUCKET" "$PROCESSOR_SA_EMAIL" roles/storage.objectViewer
bucket_role "$PROCESSED_BUCKET" "$PROCESSOR_SA_EMAIL" roles/storage.objectAdmin
project_role "$PROCESSOR_SA_EMAIL" roles/datastore.user
project_role "$PROCESSOR_SA_EMAIL" roles/logging.logWriter

log "Roles for $WEB_SA: create uploads, read processed, Firestore, logs, sign URLs"
bucket_role "$UPLOAD_BUCKET" "$WEB_SA_EMAIL" roles/storage.objectCreator
bucket_role "$PROCESSED_BUCKET" "$WEB_SA_EMAIL" roles/storage.objectViewer
project_role "$WEB_SA_EMAIL" roles/datastore.user
project_role "$WEB_SA_EMAIL" roles/logging.logWriter
# Signed URLs on Cloud Run are signed by the service account itself (no key file)
gcloud iam service-accounts add-iam-policy-binding "$WEB_SA_EMAIL" \
  --member="serviceAccount:$WEB_SA_EMAIL" \
  --role=roles/iam.serviceAccountTokenCreator >/dev/null

log "Phase 1 done. Next: infra/99_smoke_test.sh path/to/photo.jpg"
