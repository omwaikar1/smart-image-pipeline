#!/usr/bin/env bash
# Shared settings for the infra scripts. Sourced by them, not run directly.

INFRA_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(dirname "$INFRA_DIR")"

if [[ ! -f "$ROOT_DIR/.env" ]]; then
  echo "Missing $ROOT_DIR/.env. Run: cp .env.example .env  and fill it in." >&2
  exit 1
fi
set -a
# shellcheck source=/dev/null
source "$ROOT_DIR/.env"
set +a

: "${PROJECT_ID:?Set PROJECT_ID in .env}"
if [[ "$PROJECT_ID" == "your-project-id" ]]; then
  echo "PROJECT_ID in .env is still the placeholder. Set your real project ID." >&2
  exit 1
fi
REGION="${REGION:-us-central1}"
BUDGET_AMOUNT="${BUDGET_AMOUNT:-50}"

# Resource names (shared conventions for all phases)
UPLOAD_BUCKET="${PROJECT_ID}-uploads"       # originals at raw/{imageId}.{ext}
PROCESSED_BUCKET="${PROJECT_ID}-processed"  # outputs at {imageId}/{variant}.{ext}
UPLOAD_PREFIX="raw/"
TOPIC="image-uploads"
DLQ_TOPIC="image-uploads-dlq"
DLQ_SUB="image-uploads-dlq-sub"             # so dead-lettered messages can be inspected
BUDGET_NAME="${PROJECT_ID}-budget"

WEB_SA="web-sa"
PROCESSOR_SA="processor-sa"
WEB_SA_EMAIL="${WEB_SA}@${PROJECT_ID}.iam.gserviceaccount.com"
PROCESSOR_SA_EMAIL="${PROCESSOR_SA}@${PROJECT_ID}.iam.gserviceaccount.com"

log() { printf '\n==> %s\n' "$*"; }
skip() { printf '    (already exists: %s)\n' "$*"; }

# Retry a command while a newly created resource propagates (e.g. Google-managed
# service agents in a brand-new project can take a minute to appear in IAM).
retry() {
  local attempt
  for attempt in 1 2 3 4 5 6 7 8; do
    "$@" && return 0
    echo "    not ready yet (attempt $attempt/8), retrying in 15s..." >&2
    sleep 15
  done
  return 1
}
