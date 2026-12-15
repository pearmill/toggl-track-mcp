#!/usr/bin/env bash
# Deploy the Toggl MCP server to Cloud Run (optionally behind a custom domain).
#
#   TOGGL_API_TOKEN=... ./deploy.sh
#
# Idempotent: re-run it to ship new code. The Toggl token is only needed the first
# time (or to rotate it). The access key is generated once and kept in Secret Manager.
set -euo pipefail

PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-us-central1}"
SERVICE="${SERVICE:-nima-toggl-mcp}"
DOMAIN="${DOMAIN:-}"                    # optional, e.g. nima-toggl-mcp.pearmill.com
TOGGL_SECRET="toggl-api-token"
KEY_SECRET="toggl-mcp-access-key"

echo "Project: $PROJECT  Region: $REGION  Service: $SERVICE  Domain: ${DOMAIN:-(run.app URL)}"

gcloud services enable iam.googleapis.com run.googleapis.com secretmanager.googleapis.com \
  cloudbuild.googleapis.com artifactregistry.googleapis.com --project "$PROJECT"

secret_exists() { gcloud secrets describe "$1" --project "$PROJECT" >/dev/null 2>&1; }

# Toggl API token
if [[ -n "${TOGGL_API_TOKEN:-}" ]]; then
  secret_exists "$TOGGL_SECRET" || gcloud secrets create "$TOGGL_SECRET" --project "$PROJECT" --replication-policy automatic
  printf '%s' "$TOGGL_API_TOKEN" | gcloud secrets versions add "$TOGGL_SECRET" --project "$PROJECT" --data-file=-
elif ! secret_exists "$TOGGL_SECRET"; then
  echo "First deploy: set TOGGL_API_TOKEN (https://track.toggl.com/profile)." >&2; exit 1
fi

# Access key that clients must present
if ! secret_exists "$KEY_SECRET"; then
  gcloud secrets create "$KEY_SECRET" --project "$PROJECT" --replication-policy automatic
  openssl rand -hex 32 | tr -d '\n' | gcloud secrets versions add "$KEY_SECRET" --project "$PROJECT" --data-file=-
fi

# Dedicated runtime service account: only this service can read the secrets
SA_NAME="${SERVICE}-run"
RUNTIME_SA="${SA_NAME}@${PROJECT}.iam.gserviceaccount.com"
gcloud iam service-accounts describe "$RUNTIME_SA" --project "$PROJECT" >/dev/null 2>&1 || \
  gcloud iam service-accounts create "$SA_NAME" --project "$PROJECT" --display-name "Toggl MCP runtime"
for s in "$TOGGL_SECRET" "$KEY_SECRET"; do
  gcloud secrets add-iam-policy-binding "$s" --project "$PROJECT" \
    --member "serviceAccount:$RUNTIME_SA" --role roles/secretmanager.secretAccessor >/dev/null
done

# Build from the Dockerfile and deploy. Cloud Run's IAM check is off on purpose:
# the app itself rejects any request without the access key.
gcloud run deploy "$SERVICE" --project "$PROJECT" --region "$REGION" --source . \
  --service-account "$RUNTIME_SA" \
  --allow-unauthenticated --max-instances 2 --memory 512Mi \
  --set-secrets "TOGGL_API_TOKEN=${TOGGL_SECRET}:latest,MCP_ACCESS_KEY=${KEY_SECRET}:latest"

# Cloud Run request logs record full URLs, so drop this service's request logs
# (they would contain the ?key= access key). App/stderr logs are kept.
gcloud logging sinks update _Default --project "$PROJECT" \
  --add-exclusion "name=${SERVICE}-request-logs,filter=resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"${SERVICE}\" AND log_id(\"run.googleapis.com/requests\")" \
  >/dev/null 2>&1 || echo "(request-log exclusion already present)"

URL="$(gcloud run services describe "$SERVICE" --project "$PROJECT" --region "$REGION" --format='value(status.url)')"

# Optional custom domain (needs the domain verified for your Google account, and a
# DNS-only CNAME to ghs.googlehosted.com; only some regions support mappings)
if [[ -n "$DOMAIN" ]]; then
  gcloud beta run domain-mappings describe --domain "$DOMAIN" --project "$PROJECT" --region "$REGION" >/dev/null 2>&1 || \
    gcloud beta run domain-mappings create --service "$SERVICE" --domain "$DOMAIN" --project "$PROJECT" --region "$REGION"
  URL="https://$DOMAIN"
fi

cat <<EOF2

Deployed: ${URL}/mcp
Access key: gcloud secrets versions access latest --secret $KEY_SECRET --project $PROJECT
EOF2
