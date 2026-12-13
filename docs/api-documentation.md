# HubSpot Deals ETL: REST API Documentation

The service exposes a small REST API to start HubSpot deal extractions, follow their progress, pause, resume or cancel them, and read the extracted deals.

Interactive docs (Swagger UI): **http://localhost:5200/docs/**. The OpenAPI spec is at `/api/swagger.json`.

## Overview

| Item | Value |
|---|---|
| Framework | Flask + Flask-RESTX |
| API prefix | `/api` |
| Format | JSON in and out (`Content-Type: application/json`) |
| Extraction | Runs in a background worker thread; `POST /api/scan/start` answers `202` straight away |
| Version | 1.0.0 |

Features: asynchronous scans, checkpoint-based pause and resume, per-tenant storage, paginated results, crash detection and cleanup.

## Base URLs

| Environment | URL | Start with |
|---|---|---|
| Development | `http://localhost:5200` | `docker-compose up -d --build` |
| Staging | `http://localhost:5201` | `docker-compose --profile stage up -d` |
| Production | `http://localhost:5202` | `docker-compose --profile prod up -d` |

## Authentication

The API itself has no login in this assessment build; run it on a trusted network. The **HubSpot** credentials travel inside each scan request:

```json
"auth": { "accessToken": "pat-na1-..." }
```

- Required scope on the HubSpot private app: `crm.objects.deals.read`.
- The token is checked against HubSpot before the scan starts. A bad token gives a `failed` scan with a clear `errorMessage` (see below).
- The token is encrypted before it is stored and is returned as `"[redacted]"` by every endpoint. It never appears in logs.

## Common response formats

Success:

```json
{ "success": true, "data": { ... } }
```

Validation error (`400`):

```json
{
  "success": false,
  "message": "Configuration validation failed: {...}",
  "error": "Configuration validation failed: {...}",
  "validation_errors": {
    "config": {
      "type": { "0": ["Must be one of: deal, deals."] },
      "auth": { "accessToken": ["Shorter than minimum length 10."] }
    }
  }
}
```

Application error (`404`, `409`, `400`, `500`):

```json
{ "success": false, "message": "No scan found with ID: nope", "error": "No scan found with ID: nope" }
```

Pagination block (list and results endpoints):

```json
"pagination": { "total": 5, "limit": 100, "offset": 0, "hasMore": false, "returned": 5 }
```

## Error codes

| HTTP | When |
|---|---|
| 200 | OK |
| 202 | Scan accepted or resuming in the background |
| 400 | Invalid body or parameters; scan not in a state that allows the action; results asked for before the scan completed |
| 404 | Scan not found |
| 409 | A scan with this `scanId` already exists |
| 500 | Unexpected server error |
| 503 | `GET /health` when the database is down |

HubSpot-side failures do not change the HTTP status of the start call (the scan runs in the background). They show up as `status: "failed"` with an `errorMessage`:

| `errorMessage` starts with | Cause |
|---|---|
| `HubSpot credential validation failed: Invalid or expired access token` | 401 from HubSpot |
| `HubSpot credential validation failed: Token is missing the crm.objects.deals.read scope` | 403 from HubSpot |
| `HubSpot API error 429` | Rate limited after all retries |
| `HubSpot API error 5xx` / `Network error calling HubSpot` | HubSpot down or unreachable after retries |

---

## Health

### `GET /health`

Service and database health. Used by Docker's health check.

```bash
curl http://localhost:5200/health
```

```json
{
  "status": "healthy",
  "timestamp": "2026-12-13T23:31:47.261313+00:00",
  "service": "hubspot_deals_pipeline_dev",
  "source_type": "hubspot_deals",
  "database": "connected",
  "version": "1.0.0"
}
```

`200` when healthy, `503` with `"status": "unhealthy"` when Postgres is unreachable.

### `GET /api/health`

Same check with DLT pipeline details (`pipeline_name`, `destination_type`, `database_health`).

---

## Scans

### 1. Start a scan: `POST /api/scan/start`

Request body:

```json
{
  "config": {
    "scanId": "deals-scan-001",
    "organizationId": "tenant-001",
    "type": ["deals"],
    "auth": {
      "accessToken": "pat-na1-your-private-app-token"
    },
    "filters": {
      "properties": ["hs_next_step"],
      "includeArchived": false,
      "dateRange": { "startDate": "2025-01-01", "endDate": "2026-12-31" },
      "pageSize": 100,
      "checkpointInterval": 10,
      "pageDelaySeconds": 0
    }
  }
}
```

| Field | Type | Required | Rules / meaning |
|---|---|---|---|
| `scanId` | string | yes | 1-255 chars, letters, digits, `_`, `-`. Must be unique. |
| `organizationId` | string | yes | Tenant ID. Decides the Postgres schema `hubspot_deals_<tenant>`. |
| `type` | array of string | yes | `["deals"]` or `["deal"]` |
| `auth.accessToken` | string | yes | HubSpot private app token, at least 10 chars |
| `filters.properties` | array of string | no | Extra deal properties to fetch on top of the defaults |
| `filters.includeArchived` | boolean | no | Fetch archived deals instead of active ones (default `false`) |
| `filters.dateRange` | object | no | `startDate` / `endDate` (`YYYY-MM-DD`) on `createdate` |
| `filters.pageSize` | integer | no | 1-100 deals per HubSpot request (default 100) |
| `filters.checkpointInterval` | integer | no | Save a checkpoint every N pages (default `CHECKPOINT_INTERVAL_PAGES`, 10) |
| `filters.pageDelaySeconds` | integer | no | 0-10. Testing aid that slows the scan so pause and resume can be shown on a few deals |

Example:

```bash
curl -X POST http://localhost:5200/api/scan/start \
  -H "Content-Type: application/json" \
  -d '{"config":{"scanId":"deals-scan-001","organizationId":"tenant-001","type":["deals"],
       "auth":{"accessToken":"'"$HUBSPOT_ACCESS_TOKEN"'"}}}'
```

Response `202`:

```json
{
  "success": true,
  "scanId": "deals-scan-001",
  "status": "pending",
  "message": "Scan initialization accepted and is now processing in the background.",
  "statusUrl": "/api/scan/deals-scan-001/status"
}
```

Other responses: `400` (validation), `409` (`A scan with ID 'deals-scan-001' already exists`), `500`.

### 2. Scan status: `GET /api/scan/{scanId}/status`

```bash
curl http://localhost:5200/api/scan/deals-scan-001/status
```

```json
{
  "success": true,
  "data": {
    "scanId": "deals-scan-001",
    "organizationId": "tenant-001",
    "type": "deals",
    "status": "completed",
    "startTime": "2026-12-13T23:33:00.518415+00:00",
    "endTime": "2026-12-13T23:33:01.801826+00:00",
    "lastHeartbeat": "2026-12-13T23:33:01.640073+00:00",
    "recordsExtracted": 5,
    "errorMessage": null,
    "config": {
      "auth": "[redacted]",
      "filters": { "includeArchived": false, "pageSize": 100, "pageDelaySeconds": 0 },
      "type": ["deals"]
    },
    "metadata": {
      "pipeline_name": "hubspot_deals_extraction",
      "destination": "postgres",
      "dataset_name": "hubspot_deals_tenant_001",
      "source_type": "hubspot_deals",
      "extraction_summary": { "total_records": 5 },
      "table_record_counts": { "hubspot_deals": 5 },
      "completed_at": "2026-12-13T23:33:01.800142+00:00"
    },
    "duration": 1.283411,
    "checkpointInfo": {
      "latestCheckpoint": {
        "phase": "main_data_completed",
        "recordsProcessed": 5,
        "cursor": null,
        "pageNumber": 1,
        "batchSize": 100,
        "checkpoint_data": { "service": "hubspot_deals", "completion_status": "success", "total_pages": 1 }
      },
      "lastCheckpointAt": "2026-12-13T23:33:01.638996+00:00"
    }
  }
}
```

Status values:

| Status | Meaning |
|---|---|
| `pending` | Accepted, worker not started yet |
| `running` | Fetching and loading deals |
| `completed` | All pages loaded |
| `failed` | Token check or extraction failed; see `errorMessage` |
| `paused` | Stopped at a page boundary; can be resumed |
| `resuming` | Resume accepted, worker restarting from the checkpoint |
| `cancelled` | Stopped by the user; cannot be resumed |
| `crashed` | No heartbeat for too long (see maintenance); can be resumed |

`404` when the scan does not exist.

### 3. Pause: `POST /api/scan/{scanId}/pause`

Allowed for `running` or `pending` scans. The worker stops before the next page, saves a `main_data_paused` checkpoint with the next cursor, and loads the deals fetched so far.

```json
{
  "success": true,
  "scanId": "deals-scan-001",
  "message": "Job deals-scan-001 has been paused successfully",
  "data": { "previousStatus": "running", "currentStatus": "paused",
            "progress": { "recordsProcessed": 2, "currentPage": 2, "phase": "main_data" } }
}
```

`400` for other states, `404` if not found.

### 4. Resume: `POST /api/scan/{scanId}/resume`

Allowed for `paused` or `crashed` scans that have a checkpoint. Continues from the checkpoint's cursor; deals already loaded are not fetched again, and the table merges on `id`, so nothing is duplicated.

Response `202`:

```json
{
  "success": true,
  "scanId": "deals-scan-001",
  "message": "Job deals-scan-001 is resuming from checkpoint",
  "data": {
    "previousStatus": "paused",
    "currentStatus": "resuming",
    "resumePoint": { "page": 2, "recordsProcessed": 2, "phase": "main_data_paused", "cursor": "2" }
  }
}
```

`400` (`Cannot resume job with status: completed ...`), `404`.

### 5. Cancel: `POST /api/scan/{scanId}/cancel`

Allowed for any scan that is not `completed`, `failed` or `cancelled`. `400` with `Cannot cancel job with status: completed` otherwise.

### 6. Remove: `DELETE /api/scan/{scanId}/remove`

Deletes the job, its checkpoints and the deal rows whose `_scan_id` is this scan. Active scans must be cancelled first (`400`).

### 7. List scans: `GET /api/scan/list`

| Query | Default | |
|---|---|---|
| `organizationId` | all | Filter by tenant |
| `limit` | 20 | Max 100 |
| `offset` | 0 | |

```json
{
  "success": true,
  "data": {
    "scans": [ { "scanId": "deals-scan-001", "status": "completed", "recordsExtracted": 5, "config": { "auth": "[redacted]" } } ],
    "pagination": { "total": 1, "limit": 20, "offset": 0, "hasMore": false, "returned": 1 }
  }
}
```

### 8. Statistics: `GET /api/scan/statistics?organizationId=`

```json
{
  "success": true,
  "data": {
    "total_jobs": 5,
    "status_breakdown": { "pending": 0, "running": 0, "completed": 4, "paused": 0, "failed": 1,
                          "cancelled": 0, "crashed": 0, "resuming": 0 },
    "recent_jobs_7_days": 5,
    "total_records_extracted": 20
  }
}
```

---

## Results

Results are available once a scan is `completed` (`400` otherwise). They come from the tenant's `hubspot_deals` table.

### 9. Tables: `GET /api/results/{scanId}/tables`

```json
{
  "success": true,
  "data": {
    "scanId": "deals-scan-001",
    "datasetName": "hubspot_deals_tenant_001",
    "tables": [ { "name": "hubspot_deals", "rowCount": 5, "extractedCount": 5 } ],
    "totalTables": 1
  }
}
```

### 10. Deals: `GET /api/results/{scanId}/result`

| Query | Default | |
|---|---|---|
| `tableName` | `hubspot_deals` | Letters, digits and `_` only |
| `limit` | 100 | Max 500 |
| `offset` | 0 | |

```bash
curl "http://localhost:5200/api/results/deals-scan-001/result?tableName=hubspot_deals&limit=2"
```

```json
{
  "success": true,
  "data": {
    "scanId": "deals-scan-001",
    "tableName": "hubspot_deals",
    "records": [
      {
        "id": "1005",
        "dealname": "Qualified - Stark Industries",
        "amount": 100000.0,
        "dealstage": "qualifiedtobuy",
        "pipeline": "default",
        "closedate": "2026-03-31T00:00:00+00:00",
        "createdate": "2025-12-13T10:00:00+00:00",
        "description": "Enterprise rollout, large opportunity",
        "hs_is_closed": false,
        "hs_is_closed_won": false,
        "archived": false,
        "properties": { "dealname": "Qualified - Stark Industries", "amount": "100000", "...": "..." },
        "_extracted_at": "2026-12-13T23:33:01.638347+00:00",
        "_scan_id": "deals-scan-001",
        "_tenant_id": "tenant-001",
        "_page_number": 1,
        "_source_service": "hubspot_deals",
        "_dlt_load_id": "1797204781.610866",
        "_dlt_id": "nXaSczRPZv0thQ"
      }
    ],
    "pagination": { "total": 5, "limit": 2, "offset": 0, "hasMore": true, "returned": 2 },
    "availableTables": ["hubspot_deals"],
    "columns": ["id", "dealname", "amount", "..."]
  }
}
```

---

## Pipeline and maintenance

| Method and path | Purpose |
|---|---|
| `GET /api/pipeline/info` | DLT pipeline name, destination and database health |
| `GET /api/stats` | Service info plus job statistics |
| `POST /api/maintenance/cleanup` | Body `{"daysOld": 7}` (1-365). Deletes jobs older than that |
| `POST /api/maintenance/detect-crashed?timeoutMinutes=10` | Marks running jobs without a recent heartbeat as `crashed`, so they can be resumed |

---

## Typical flow

```bash
BASE=http://localhost:5200

# 1. start
curl -s -X POST $BASE/api/scan/start -H "Content-Type: application/json" \
  -d '{"config":{"scanId":"deals-001","organizationId":"tenant-001","type":["deals"],
       "auth":{"accessToken":"'"$HUBSPOT_ACCESS_TOKEN"'"}}}'

# 2. poll until "completed"
curl -s $BASE/api/scan/deals-001/status

# 3. read the deals
curl -s "$BASE/api/results/deals-001/result?tableName=hubspot_deals"

# Pause and resume (use pageSize 1 and pageDelaySeconds 3 to see it on 5 deals)
curl -s -X POST $BASE/api/scan/deals-002/pause
curl -s -X POST $BASE/api/scan/deals-002/resume
```

`scripts/run_extraction_test.py` runs all of this automatically and writes the output to `test-results/`.
