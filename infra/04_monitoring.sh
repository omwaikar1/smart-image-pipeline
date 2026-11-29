#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/config.sh"

SERVICE="${PROCESSOR_FUNCTION:-image-processor}"
LATENCY_METRIC="image_processor_latency_ms"
FAILURE_METRIC="image_processor_failures"
DASHBOARD="Smart Image Pipeline"
POLICY="Image processor failures"

LOG_FILTER="resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"$SERVICE\""
RESOURCE_FILTER="resource.type=\"cloud_run_revision\""
LATENCY_FILTER="$RESOURCE_FILTER AND metric.type=\"logging.googleapis.com/user/$LATENCY_METRIC\""
FAILURE_FILTER="$RESOURCE_FILTER AND metric.type=\"logging.googleapis.com/user/$FAILURE_METRIC\""
INSTANCE_FILTER="$RESOURCE_FILTER AND metric.type=\"run.googleapis.com/container/instance_count\" AND resource.labels.service_name=\"$SERVICE\""

work_dir="$(mktemp -d)"
trap 'rm -rf "$work_dir"' EXIT

log "Creating log-based metrics"
if ! gcloud logging metrics describe "$LATENCY_METRIC" \
  --project="$PROJECT_ID" >/dev/null 2>&1; then
  cat > "$work_dir/latency.yaml" <<YAML
name: $LATENCY_METRIC
description: Successful image processing time in milliseconds
filter: '$LOG_FILTER AND jsonPayload.message="processing complete" AND jsonPayload.processingMs:*'
metricDescriptor:
  metricKind: DELTA
  valueType: DISTRIBUTION
  unit: ms
valueExtractor: EXTRACT(jsonPayload.processingMs)
bucketOptions:
  exponentialBuckets:
    numFiniteBuckets: 30
    growthFactor: 1.5
    scale: 1
YAML
  gcloud logging metrics create "$LATENCY_METRIC" \
    --project="$PROJECT_ID" --config-from-file="$work_dir/latency.yaml"
fi

if ! gcloud logging metrics describe "$FAILURE_METRIC" \
  --project="$PROJECT_ID" >/dev/null 2>&1; then
  gcloud logging metrics create "$FAILURE_METRIC" \
    --project="$PROJECT_ID" \
    --description="Failed processing attempts, including retries" \
    --log-filter="$LOG_FILTER AND severity=ERROR AND jsonPayload.message=\"processing failed\""
fi

log "Creating the dashboard"
dashboard_name="$(gcloud monitoring dashboards list \
  --project="$PROJECT_ID" \
  --filter="displayName='$DASHBOARD'" --format='value(name)')"

if [[ -z "$dashboard_name" ]]; then
  cat > "$work_dir/dashboard.yaml" <<YAML
displayName: $DASHBOARD
gridLayout:
  columns: 2
  widgets:
    - title: Processing latency, p95 (ms)
      xyChart:
        dataSets:
          - timeSeriesQuery:
              timeSeriesFilter:
                filter: '$LATENCY_FILTER'
                aggregation:
                  alignmentPeriod: 60s
                  perSeriesAligner: ALIGN_SUM
                  crossSeriesReducer: REDUCE_PERCENTILE_95
            plotType: LINE
    - title: Failed processing attempts per minute
      xyChart:
        dataSets:
          - timeSeriesQuery:
              timeSeriesFilter:
                filter: '$FAILURE_FILTER'
                aggregation:
                  alignmentPeriod: 60s
                  perSeriesAligner: ALIGN_SUM
                  crossSeriesReducer: REDUCE_SUM
            plotType: STACKED_BAR
    - title: Processor instances
      xyChart:
        dataSets:
          - timeSeriesQuery:
              timeSeriesFilter:
                filter: '$INSTANCE_FILTER'
                aggregation:
                  alignmentPeriod: 60s
                  perSeriesAligner: ALIGN_MAX
                  crossSeriesReducer: REDUCE_SUM
            plotType: LINE
YAML
  gcloud monitoring dashboards create --project="$PROJECT_ID" \
    --config-from-file="$work_dir/dashboard.yaml"
fi

log "Creating the failure alert"
if [[ -z "${MONITORING_CHANNELS:-}" ]]; then
  echo "Metrics and dashboard are ready."
  echo "Set MONITORING_CHANNELS to the team email channel resource name and rerun to create the alert."
  exit 0
fi

policy_name="$(gcloud monitoring policies list \
  --project="$PROJECT_ID" \
  --filter="displayName='$POLICY'" --format='value(name)')"

if [[ -z "$policy_name" ]]; then
  cat > "$work_dir/policy.yaml" <<YAML
displayName: $POLICY
combiner: OR
enabled: true
conditions:
  - displayName: At least one failed processing attempt in five minutes
    conditionThreshold:
      filter: '$FAILURE_FILTER'
      comparison: COMPARISON_GT
      thresholdValue: 0
      duration: 0s
      trigger:
        count: 1
      aggregations:
        - alignmentPeriod: 300s
          perSeriesAligner: ALIGN_SUM
          crossSeriesReducer: REDUCE_SUM
YAML
  gcloud monitoring policies create --project="$PROJECT_ID" \
    --policy-from-file="$work_dir/policy.yaml" \
    --notification-channels="$MONITORING_CHANNELS"
fi

log "Monitoring setup complete"
