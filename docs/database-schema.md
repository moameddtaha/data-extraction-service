# HubSpot Deals ETL: PostgreSQL Database Schema

The service writes to one PostgreSQL database (`hubspot_deals_data_dev` in development). It holds two kinds of tables:

1. **Job tracking** in the `public` schema: `jobs` and `job_checkpoints`, created by SQLAlchemy at startup ([`models/models.py`](../models/models.py)).
2. **Extracted deals**, one schema per tenant: `hubspot_deals_<tenant>.hubspot_deals`, created and loaded by DLT ([`services/data_source.py`](../services/data_source.py)). DLT also adds its own `_dlt_loads`, `_dlt_pipeline_state` and `_dlt_version` tables there.

## Multi-tenant isolation

`organizationId` in the scan request is the tenant ID. Each tenant gets its own Postgres schema:

```
dataset (schema) name = "hubspot_deals_" + lower(organizationId with non [a-z0-9_] characters replaced by "_")

organizationId "tenant-001"  -> schema hubspot_deals_tenant_001
organizationId "Acme Corp"   -> schema hubspot_deals_acme_corp
```

How tenants are kept apart:

- **Separate schemas.** Tenant A's deals are never in the same table as tenant B's. Dropping a tenant is `DROP SCHEMA hubspot_deals_<tenant> CASCADE`.
- **`_tenant_id` on every row.** A second guard. Every query and index can filter on it, and it survives exports that flatten schemas.
- **Per-request credentials.** Each scan carries its tenant's HubSpot token (encrypted at rest in `jobs.config`), so one deployment can serve many HubSpot portals.
- **Scoped job queries.** `GET /api/scan/list?organizationId=...` and the statistics endpoint filter on `jobs."organizationId"` (indexed).

## Deals table: `hubspot_deals_<tenant>.hubspot_deals`

One row per HubSpot deal. Write disposition is **merge** on primary key `id`, so running a scan again, or resuming a paused one, updates rows instead of duplicating them.

### HubSpot to PostgreSQL type mapping

HubSpot sends every property as a string. The service converts them before loading.

| HubSpot type (property `type`) | Example value | PostgreSQL type | Conversion |
|---|---|---|---|
| `string` | `"Qualified - Acme"` | `varchar` | as is, `""` becomes `NULL` |
| `enumeration` (stage, pipeline, type) | `"closedwon"` | `varchar` | as is |
| `number` (money) | `"5000"`, `"1,250.50"` | `numeric(18,2)` | `Decimal` |
| `number` (probability 0-1) | `"0.4"` | `numeric(5,4)` | `Decimal` |
| `number` (count) | `"3"` | `bigint` | `int` |
| `datetime` | `"2026-01-15T00:00:00.000Z"` or epoch ms | `timestamptz` | UTC `datetime` |
| `date` | `"2026-01-15"` | `timestamptz` | midnight UTC |
| `bool` / `booleancheckbox` | `"true"` | `boolean` | `bool` |
| record ID | `"18341234567"` | `varchar` | kept as text (IDs exceed 32-bit and must not be summed) |
| all raw properties | object | `jsonb` | stored unchanged in `properties` |

### Columns

| Column | Type | Null | Source |
|---|---|---|---|
| `id` | varchar | NOT NULL | HubSpot record `id`; primary key |
| `dealname` | varchar | yes | `properties.dealname` |
| `amount` | numeric(18,2) | yes | `properties.amount` |
| `dealstage` | varchar | yes | `properties.dealstage` |
| `pipeline` | varchar | yes | `properties.pipeline` |
| `closedate` | timestamptz | yes | `properties.closedate` |
| `createdate` | timestamptz | yes | `properties.createdate` |
| `hs_lastmodifieddate` | timestamptz | yes | `properties.hs_lastmodifieddate` |
| `dealtype` | varchar | yes | `properties.dealtype` |
| `description` | varchar | yes | `properties.description` |
| `hubspot_owner_id` | varchar | yes | `properties.hubspot_owner_id` |
| `hs_priority` | varchar | yes | `properties.hs_priority` |
| `deal_currency_code` | varchar | yes | `properties.deal_currency_code` |
| `hs_deal_stage_probability` | numeric(5,4) | yes | `properties.hs_deal_stage_probability` |
| `hs_forecast_amount` | numeric(18,2) | yes | `properties.hs_forecast_amount` |
| `amount_in_home_currency` | numeric(18,2) | yes | `properties.amount_in_home_currency` |
| `days_to_close` | bigint | yes | `properties.days_to_close` |
| `num_associated_contacts` | bigint | yes | `properties.num_associated_contacts` |
| `hs_is_closed` | boolean | yes | `properties.hs_is_closed` |
| `hs_is_closed_won` | boolean | yes | `properties.hs_is_closed_won` |
| `archived` | boolean | yes | record `archived` |
| `created_at` | timestamptz | yes | record `createdAt` |
| `updated_at` | timestamptz | yes | record `updatedAt` |
| `archived_at` | timestamptz | yes | record `archivedAt` |
| `properties` | jsonb | yes | every raw property, custom ones included |
| `_extracted_at` | timestamptz | NOT NULL | when the page was fetched |
| `_scan_id` | varchar | NOT NULL | the scan (job) that last wrote the row |
| `_tenant_id` | varchar | NOT NULL | `organizationId` of the scan |
| `_page_number` | bigint | yes | HubSpot page the row came from |
| `_source_service` | varchar | yes | always `hubspot_deals` |
| `_dlt_load_id` | varchar | NOT NULL | added by DLT: load package ID |
| `_dlt_id` | varchar | NOT NULL | added by DLT: unique row hash |

### CREATE TABLE

DLT creates the table from the column hints in `DEAL_COLUMNS`. This is the equivalent DDL (from `\d` on a loaded database):

```sql
CREATE SCHEMA IF NOT EXISTS hubspot_deals_tenant_001;

CREATE TABLE IF NOT EXISTS hubspot_deals_tenant_001.hubspot_deals (
    id                        varchar        NOT NULL,
    dealname                  varchar,
    amount                    numeric(18,2),
    dealstage                 varchar,
    pipeline                  varchar,
    closedate                 timestamptz,
    createdate                timestamptz,
    hs_lastmodifieddate       timestamptz,
    dealtype                  varchar,
    description               varchar,
    hubspot_owner_id          varchar,
    hs_priority               varchar,
    deal_currency_code        varchar,
    hs_deal_stage_probability numeric(5,4),
    hs_forecast_amount        numeric(18,2),
    amount_in_home_currency   numeric(18,2),
    days_to_close             bigint,
    num_associated_contacts   bigint,
    hs_is_closed              boolean,
    hs_is_closed_won          boolean,
    archived                  boolean,
    created_at                timestamptz,
    updated_at                timestamptz,
    archived_at               timestamptz,
    properties                jsonb,
    _extracted_at             timestamptz    NOT NULL,
    _scan_id                  varchar        NOT NULL,
    _tenant_id                varchar        NOT NULL,
    _page_number              bigint,
    _source_service           varchar,
    _dlt_load_id              varchar        NOT NULL,
    _dlt_id                   varchar        NOT NULL UNIQUE
);
```

### Indexes

Created after each successful load by `ExtractionService._ensure_deal_indexes()` (idempotent, `IF NOT EXISTS`):

```sql
CREATE UNIQUE INDEX IF NOT EXISTS idx_hubspot_deals_id             ON hubspot_deals_tenant_001.hubspot_deals ("id");
CREATE INDEX        IF NOT EXISTS idx_hubspot_deals_tenant         ON hubspot_deals_tenant_001.hubspot_deals ("_tenant_id");
CREATE INDEX        IF NOT EXISTS idx_hubspot_deals_tenant_stage   ON hubspot_deals_tenant_001.hubspot_deals ("_tenant_id", "dealstage");
CREATE INDEX        IF NOT EXISTS idx_hubspot_deals_closedate      ON hubspot_deals_tenant_001.hubspot_deals ("closedate");
CREATE INDEX        IF NOT EXISTS idx_hubspot_deals_createdate     ON hubspot_deals_tenant_001.hubspot_deals ("createdate");
CREATE INDEX        IF NOT EXISTS idx_hubspot_deals_lastmodified   ON hubspot_deals_tenant_001.hubspot_deals ("hs_lastmodifieddate");
CREATE INDEX        IF NOT EXISTS idx_hubspot_deals_scan           ON hubspot_deals_tenant_001.hubspot_deals ("_scan_id");
```

| Index | Serves |
|---|---|
| `idx_hubspot_deals_id` (unique) | Merge lookups; guarantees one row per deal |
| `idx_hubspot_deals_tenant` | Tenant-scoped reads |
| `idx_hubspot_deals_tenant_stage` | Pipeline reports: deals and totals per stage |
| `idx_hubspot_deals_closedate` / `createdate` | Date range reports (closing this quarter, created last month) |
| `idx_hubspot_deals_lastmodified` | Future incremental loads |
| `idx_hubspot_deals_scan` | "What did scan X load?" |

## Job tracking tables (`public` schema)

### `jobs`

One row per scan. `id` is the `scanId` from the request.

```sql
CREATE TABLE jobs (
    id                 varchar(255) PRIMARY KEY,           -- scanId
    "organizationId"   varchar(255) NOT NULL,              -- tenant
    type               varchar(50)  NOT NULL,              -- "deals"
    status             varchar(50)  NOT NULL,              -- see below
    "startTime"        timestamptz  NOT NULL DEFAULT now(),
    "endTime"          timestamptz,
    "lastHeartbeat"    timestamptz,                        -- crash detection
    "recordsExtracted" integer,
    "errorMessage"     text,
    config             json,                               -- filters, type, encrypted auth
    job_metadata       json                                -- dataset name, row counts, errors
);
CREATE INDEX "ix_jobs_organizationId" ON jobs ("organizationId");
```

Status values: `pending` → `running` → `completed`, or `failed`, `cancelled`, `paused` → `resuming` → `running`, and `crashed` (no heartbeat for 10 minutes, see `POST /api/maintenance/detect-crashed`).

### `job_checkpoints`

Progress snapshots used to resume a scan.

```sql
CREATE TABLE job_checkpoints (
    id                       serial PRIMARY KEY,
    job_id                   varchar(255) NOT NULL REFERENCES jobs(id),
    "createdAt"              timestamptz  NOT NULL DEFAULT now(),
    phase                    varchar(50)  NOT NULL,
    "recordsProcessed"       integer,
    "totalEstimated"         integer,
    cursor                   varchar(500),     -- HubSpot "after" cursor of the next page
    "pageNumber"             integer,
    "batchSize"              integer,          -- deals per page
    "lastProcessedId"        varchar(255),
    "lastProcessedTimestamp" timestamptz,
    checkpoint_data          json
);
CREATE INDEX ix_job_checkpoints_job_id ON job_checkpoints (job_id);
```

| `phase` | Written when |
|---|---|
| `main_data` | Every `CHECKPOINT_INTERVAL_PAGES` pages |
| `main_data_paused` | A pause request is seen between pages |
| `main_data_cancelled` | A cancel request is seen |
| `main_data_error` | A page fails after all retries (cursor = the failed page) |
| `main_data_completed` | The last page is processed (cursor `NULL`) |

Resume reads the latest checkpoint and restarts from its `cursor`, `pageNumber` and `recordsProcessed`. Because the deals table merges on `id`, a page fetched twice never creates duplicates.

## Common queries

```sql
-- Deals per stage for one tenant
SELECT dealstage, COUNT(*) AS deals, SUM(amount) AS total
FROM hubspot_deals_tenant_001.hubspot_deals
WHERE _tenant_id = 'tenant-001'
GROUP BY dealstage ORDER BY total DESC;

-- Won revenue by month
SELECT date_trunc('month', closedate) AS month, SUM(amount) AS won
FROM hubspot_deals_tenant_001.hubspot_deals
WHERE hs_is_closed_won OR dealstage = 'closedwon'
GROUP BY 1 ORDER BY 1;

-- A custom property kept in JSONB
SELECT id, properties->>'my_custom_field' FROM hubspot_deals_tenant_001.hubspot_deals;

-- Progress of a scan
SELECT phase, "recordsProcessed", "pageNumber", "createdAt"
FROM job_checkpoints WHERE job_id = 'deals-test-001' ORDER BY id;
```

## Data retention

- `POST /api/maintenance/cleanup` with `{"daysOld": 7}` removes old job rows and their checkpoints.
- `DELETE /api/scan/{scanId}/remove` removes the job, its checkpoints and the deal rows whose `_scan_id` is that scan.
- Deal rows stay until removed, since later scans merge into them.
