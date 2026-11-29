#!/usr/bin/env bash
set -euo pipefail

source "$(dirname "$0")/config.sh"

FUNCTION_NAME="${PROCESSOR_FUNCTION:-image-processor}"
MAX_INSTANCES="${PROCESSOR_MAX_INSTANCES:-5}"

PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" \
  --format='value(projectNumber)')"
PUBSUB_AGENT="service-${PROJECT_NUMBER}@gcp-sa-pubsub.iam.gserviceaccount.com"

log "Deploying $FUNCTION_NAME"
gcloud functions deploy "$FUNCTION_NAME" \
  --gen2 \
  --project="$PROJECT_ID" \
  --region="$REGION" \
  --runtime=python312 \
  --source="$ROOT_DIR/functions/processor" \
  --entry-point=process_image \
  --run-service-account="$PROCESSOR_SA_EMAIL" \
  --trigger-topic="$TOPIC" \
  --trigger-location="$REGION" \
  --retry \
  --memory=1Gi \
  --min-instances=0 \
  --max-instances="$MAX_INSTANCES"

log "Finding the Eventarc subscription"
TRIGGER="$(gcloud functions describe "$FUNCTION_NAME" \
  --gen2 \
  --project="$PROJECT_ID" \
  --region="$REGION" \
  --format='value(eventTrigger.trigger)')"
: "${TRIGGER:?No Eventarc trigger found for $FUNCTION_NAME}"

SUBSCRIPTION="$(gcloud eventarc triggers describe "${TRIGGER##*/}" \
  --project="$PROJECT_ID" \
  --location="$REGION" \
  --format='value(transport.pubsub.subscription)')"
: "${SUBSCRIPTION:?No Pub/Sub subscription found for $TRIGGER}"

log "Granting the Pub/Sub service agent access to the subscription"
gcloud pubsub subscriptions add-iam-policy-binding "$SUBSCRIPTION" \
  --project="$PROJECT_ID" \
  --member="serviceAccount:$PUBSUB_AGENT" \
  --role=roles/pubsub.subscriber

log "Setting the dead-letter topic and delivery-attempt limit"
gcloud pubsub subscriptions update "$SUBSCRIPTION" \
  --project="$PROJECT_ID" \
  --dead-letter-topic="projects/$PROJECT_ID/topics/$DLQ_TOPIC" \
  --max-delivery-attempts=5

log "Verifying the dead-letter policy"
gcloud pubsub subscriptions describe "$SUBSCRIPTION" \
  --project="$PROJECT_ID" \
  --format='yaml(name,topic,deadLetterPolicy)'
