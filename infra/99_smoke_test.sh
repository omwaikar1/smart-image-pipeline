#!/usr/bin/env bash
# Smoke test: upload an image and confirm a Pub/Sub message arrives.
# Usage: infra/99_smoke_test.sh path/to/photo.jpg
set -euo pipefail
source "$(dirname "$0")/config.sh"

IMAGE="${1:?Usage: $0 path/to/photo.jpg}"
[[ -f "$IMAGE" ]] || { echo "File not found: $IMAGE" >&2; exit 1; }

SUB="smoke-test-sub"
OBJECT="${UPLOAD_PREFIX}smoke-test.${IMAGE##*.}"

gcloud config set project "$PROJECT_ID" >/dev/null

cleanup() {
  gcloud pubsub subscriptions delete "$SUB" --quiet >/dev/null 2>&1 || true
}
trap cleanup EXIT

# The subscription must exist BEFORE the upload; older messages are not delivered to it.
log "Creating temporary subscription $SUB on $TOPIC"
gcloud pubsub subscriptions describe "$SUB" >/dev/null 2>&1 \
  || gcloud pubsub subscriptions create "$SUB" --topic="$TOPIC"

log "Uploading $IMAGE -> gs://$UPLOAD_BUCKET/$OBJECT"
gcloud storage cp "$IMAGE" "gs://$UPLOAD_BUCKET/$OBJECT"

log "Waiting for the notification message"
for attempt in $(seq 1 10); do
  RESULT="$(gcloud pubsub subscriptions pull "$SUB" --auto-ack --limit=5 \
    --format='value(message.attributes.eventType,message.attributes.bucketId,message.attributes.objectId)')"
  if [[ -n "$RESULT" ]]; then
    printf '\n    EVENT\tBUCKET\tOBJECT\n'
    printf '    %s\n' "$RESULT"
    log "Success: upload -> Pub/Sub works (take the screenshot for the slides)"
    exit 0
  fi
  echo "    attempt $attempt: nothing yet, retrying in 3s"
  sleep 3
done

echo "No message received. Check: gcloud storage buckets notifications list gs://$UPLOAD_BUCKET" >&2
exit 1
