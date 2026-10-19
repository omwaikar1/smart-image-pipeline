#!/usr/bin/env bash
# Phase 0: project, billing link, APIs, budget alert.
# Safe to re-run: each step checks whether it is already done.
set -euo pipefail
source "$(dirname "$0")/config.sh"

log "Project: $PROJECT_ID"
if gcloud projects describe "$PROJECT_ID" >/dev/null 2>&1; then
  skip "project $PROJECT_ID"
else
  gcloud projects create "$PROJECT_ID" --name="Smart Image Pipeline"
fi
gcloud config set project "$PROJECT_ID"
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"

log "Billing account link"
: "${BILLING_ACCOUNT_ID:?Set BILLING_ACCOUNT_ID in .env (gcloud billing accounts list)}"
CURRENT_BILLING="$(gcloud billing projects describe "$PROJECT_ID" --format='value(billingAccountName)')"
if [[ "$CURRENT_BILLING" == "billingAccounts/$BILLING_ACCOUNT_ID" ]]; then
  skip "billing link"
else
  gcloud billing projects link "$PROJECT_ID" --billing-account="$BILLING_ACCOUNT_ID"
fi

log "Enabling APIs (takes a minute the first time)"
gcloud services enable \
  run.googleapis.com \
  cloudfunctions.googleapis.com \
  cloudbuild.googleapis.com \
  pubsub.googleapis.com \
  firestore.googleapis.com \
  eventarc.googleapis.com \
  artifactregistry.googleapis.com \
  logging.googleapis.com \
  monitoring.googleapis.com \
  iamcredentials.googleapis.com \
  billingbudgets.googleapis.com

log "Budget alert: \$$BUDGET_AMOUNT (credits excluded, so alerts track credit usage)"
EXISTING_BUDGET="$(gcloud billing budgets list --billing-account="$BILLING_ACCOUNT_ID" \
  --filter="displayName=$BUDGET_NAME" --format='value(name)')"
if [[ -n "$EXISTING_BUDGET" ]]; then
  skip "budget $BUDGET_NAME"
else
  # Alert emails go to the billing account's admins and users (you).
  gcloud billing budgets create \
    --billing-account="$BILLING_ACCOUNT_ID" \
    --display-name="$BUDGET_NAME" \
    --budget-amount="${BUDGET_AMOUNT}USD" \
    --filter-projects="projects/$PROJECT_NUMBER" \
    --credit-types-treatment=exclude-all-credits \
    --threshold-rule=percent=0.25 \
    --threshold-rule=percent=0.5 \
    --threshold-rule=percent=0.9
fi

log "Phase 0 done. Next: infra/01_storage_messaging.sh"
