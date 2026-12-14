# HubSpot Deals ETL (`hubspot-deals-etl`)

A Flask + DLT service that extracts **HubSpot CRM deals** through the CRM v3 API and loads them into **PostgreSQL**, one schema per tenant. It supports cursor pagination, rate limiting with retries, checkpoints with pause and resume, and Swagger docs.

Built for the *HubSpot DLT Integration Test*. The project skeleton was generated with the assessment's `dlt_generator.py` (config in [`hubspot-deals-config.json`](hubspot-deals-config.json)), then customised for deals.

> The earlier Django version of this repo is kept on the [`django-version`](../../tree/django-version) branch.

## Quick start

Requirements: Docker with Docker Compose v2. Python 3.9+ only if you want to run the test script.

```bash
git clone https://github.com/moameddtaha/data-extraction-service.git
cd data-extraction-service
cp .env.example .env            # optional, the defaults work
docker-compose up -d --build    # or: docker compose up -d --build

curl http://localhost:5200/health
# {"status": "healthy", "database": "connected", ...}
```

Swagger UI: **http://localhost:5200/docs/**

Start a scan. The token is a HubSpot **service key** or private app token with the `crm.objects.deals.read` scope, see [docs/hubspot-setup-checklist.md](docs/hubspot-setup-checklist.md):

```bash
curl -X POST http://localhost:5200/api/scan/start \
  -H "Content-Type: application/json" \
  -d '{"config":{"scanId":"deals-001","organizationId":"tenant-001","type":["deals"],
       "auth":{"accessToken":"YOUR_HUBSPOT_TOKEN"}}}'

curl http://localhost:5200/api/scan/deals-001/status
curl "http://localhost:5200/api/results/deals-001/result?tableName=hubspot_deals"
```

Check the data in Postgres:

```bash
docker-compose exec postgres_dev psql -U postgres -d hubspot_deals_data_dev \
  -c "SELECT id, dealname, amount, dealstage, closedate FROM hubspot_deals_tenant_001.hubspot_deals ORDER BY amount;"
```

## Run the full test (produces `test-results/`)

```bash
cp .env.example .env     # then put your key after HUBSPOT_ACCESS_TOKEN= in .env (git-ignored)
python scripts/run_extraction_test.py
```

You can also `export HUBSPOT_ACCESS_TOKEN=pat-...` or paste the key when the script asks.

It builds and starts the stack, checks `/health` and `/docs/`, runs a scan, verifies the 5 deals via the API and directly in Postgres, runs a pause/resume checkpoint test, and saves everything to `test-results/` with a `SUMMARY.md`. The token is only passed in the scan request; it is never written to the results or logs, and the containers never receive it from the environment.

No HubSpot account yet? `python scripts/run_extraction_test.py --mock` runs the same test against a bundled mock of the deals endpoint ([`tests/mock_hubspot_server.py`](tests/mock_hubspot_server.py)) and writes to `test-results/mock-run/`.

Unit tests (no network, no database):

```bash
docker-compose exec hubspot_deals_service_dev sh -c "pip install -q pytest && python -m pytest -q tests"
```

Prefer not to run anything locally? The **HubSpot extraction test** workflow
([`.github/workflows/hubspot-extraction-test.yml`](.github/workflows/hubspot-extraction-test.yml))
runs the same script on GitHub's servers. Add your service key as the repository secret
`HUBSPOT_ACCESS_TOKEN` (Settings > Secrets and variables > Actions), then start the workflow
from the Actions tab with "Run workflow". It commits `test-results/` back to the branch and
refuses to commit if the key appears in any result file.

## How it works

```
POST /api/scan/start ──► job row (pending, token encrypted) ──► worker thread
   worker: validate token (GET /crm/v3/objects/deals?limit=1)
           DLT pipeline "hubspot_deals_extraction"
             resource hubspot_deals:  check pause/cancel ─► GET deals page (after=cursor)
                                      ─► type conversion + metadata ─► yield rows
                                      ─► checkpoint every N pages
           merge into hubspot_deals_<tenant>.hubspot_deals (primary key id), ensure indexes
           job ─► completed (recordsExtracted)
```

| Part | File |
|---|---|
| HubSpot client: auth, `get_deals()`, pagination, 150 req / 10 s limiter, retries, typed errors, credential check | [`services/hubspot_api_service.py`](services/hubspot_api_service.py) |
| DLT resource: primary key, cursor pagination, checkpoints, type conversion, metadata | [`services/data_source.py`](services/data_source.py) |
| Orchestration: jobs, pipeline run, pause/resume, indexes | [`services/extraction_service.py`](services/extraction_service.py) |
| REST API and Swagger | [`api/routes.py`](api/routes.py), [`api/schemas.py`](api/schemas.py), [`api/swagger_schemas.py`](api/swagger_schemas.py) |
| Job and checkpoint tables | [`models/models.py`](models/models.py) |

## Documentation

- [docs/api-integration.md](docs/api-integration.md): HubSpot CRM v3 deals endpoint, auth, query parameters, sample JSON, rate limits, error handling, all deal properties.
- [docs/database-schema.md](docs/database-schema.md): PostgreSQL deals table, HubSpot to Postgres type mapping, metadata columns, indexes, CREATE TABLE statements, multi-tenant isolation.
- [docs/api-documentation.md](docs/api-documentation.md): every REST endpoint with request and response schemas, errors and examples.
- [docs/hubspot-setup-checklist.md](docs/hubspot-setup-checklist.md): creating the HubSpot developer account, private app and the 5 test deals.

## API summary

| Method | Path | |
|---|---|---|
| GET | `/health` | Service + database health |
| GET | `/docs/` | Swagger UI |
| POST | `/api/scan/start` | Start a scan (202) |
| GET | `/api/scan/{id}/status` | Status, progress, latest checkpoint |
| POST | `/api/scan/{id}/pause` | Pause at the next page boundary |
| POST | `/api/scan/{id}/resume` | Resume a paused or crashed scan from its checkpoint |
| POST | `/api/scan/{id}/cancel` | Cancel |
| DELETE | `/api/scan/{id}/remove` | Remove a finished scan |
| GET | `/api/scan/list`, `/api/scan/statistics` | Listing and stats |
| GET | `/api/results/{id}/tables`, `/api/results/{id}/result` | Extracted deals |
| GET | `/api/health`, `/api/pipeline/info`, `/api/stats` | Diagnostics |
| POST | `/api/maintenance/cleanup`, `/api/maintenance/detect-crashed` | Maintenance |

## Configuration

All settings have defaults in `docker-compose.yml`; [`.env.example`](.env.example) lists them. The important ones:

| Variable | Default | |
|---|---|---|
| `HUBSPOT_API_BASE_URL` | `https://api.hubapi.com` | |
| `HUBSPOT_API_TIMEOUT` | 30 | seconds |
| `HUBSPOT_PAGE_SIZE` | 100 | deals per request |
| `HUBSPOT_RATE_LIMIT_REQUESTS` / `_WINDOW_SECONDS` | 150 / 10 | client-side limiter |
| `HUBSPOT_MAX_RETRIES` | 5 | for 429, 5xx, network errors |
| `CHECKPOINT_INTERVAL_PAGES` | 10 | |
| `DB_*`, `DESTINATION__POSTGRES__CREDENTIALS__*` | dev Postgres | |
| `POSTGRES_DEV_PORT` | 5432 | host port, change if 5432 is in use |
| `CONFIG_PASSWORD` | dev value | key for encrypting stored tokens |

Ports: dev 5200, stage 5201 (`--profile stage`), prod 5202 (`--profile prod`).

## Security

- The HubSpot token is never in version control. The service never reads it from the environment; only the test script can read it from your git-ignored `.env`. It is sent per scan, encrypted in the `jobs` table, shown as `[redacted]` in responses and never logged.
- `.env` is git-ignored; only `.env.example` is committed.
- `tableName` on the results endpoint is validated before it reaches SQL.

## Private apps vs service keys

The assignment asks for a HubSpot private app. New HubSpot developer accounts no longer offer private ("legacy") apps and point to **service keys** instead. A service key is created with the same scope (`crm.objects.deals.read`) and used the same way (`Authorization: Bearer ...`), so no code change is needed; the real test run used a service key named "DLT Deals Extractor". Private app tokens from older accounts work unchanged.

## Changes made to the generated template

The generator output needed these fixes. Each one would otherwise break the Docker start or the extraction:

| Problem in the generated code | Fix |
|---|---|
| `requirements.txt` pinned `cryptography==41.0.8`, which does not exist, so `docker-compose up --build` failed | `cryptography==44.0.3`; `dlt[postgres]` pinned to `1.33.0` |
| `docker-compose.yml` project name `Hubspot_Deals DLT Extraction Service` is invalid for Compose v2 (spaces, capitals) | `name: hubspot-deals-etl`, removed obsolete `version:` |
| `LOKI_ENABLED=true` by default with no Loki container | `false` by default |
| Redis started by default but never used | moved to the `dev` profile |
| Dockerfile installed `gcc`, `g++`, `libpq-dev`, `curl` with apt; not needed and fails behind some networks | removed; health check uses Python |
| `POST /scan/start` ran `asyncio.create_task(...)` inside `asyncio.run(...)`, so the scan task was cancelled before it ran | job created synchronously, extraction runs to completion on a worker thread |
| A paused scan was marked `completed` after its partial load; `complete_job` was called twice | paused/cancelled scans keep their status; one completion call |
| No resume endpoint | `POST /api/scan/{id}/resume` |
| Health only at `/api/health`, Swagger at `/docs` without trailing slash | `/health` added, Swagger at `/docs/` |
| Data source logged the whole `auth_config` (the token) | removed; tokens redacted in all responses |
| Data source fetched 1 record per page with a placeholder endpoint | real `/crm/v3/objects/deals`, 100 per page |
| `write_disposition="replace"`, so a resumed scan would wipe rows loaded before the pause | `merge` on `id` |
| Dataset prefix `hubspot_users`, results default table `users`, scan type `user` | `hubspot_deals`, `hubspot_deals`, `deals` |
| `check_database_health()` returns a dict, so `if not check_database_health()` never fired | checks `healthy` |
| `tableName` went straight into SQL | validated |

## Project structure

```
├── app.py                         Flask app, /health, root index
├── config.py                      Settings (HubSpot, DB, DLT, logging)
├── docker-compose.yml             postgres_dev + hubspot_deals_service_dev (stage/prod via profiles)
├── Dockerfile.dev / .stage / .prod
├── hubspot-deals-config.json      dlt_generator.py config used to create this project
├── api/                           routes, validation, Swagger models
├── services/
│   ├── hubspot_api_service.py     HubSpot CRM v3 deals client
│   ├── data_source.py             DLT resource for deals
│   ├── extraction_service.py      pipeline orchestration
│   ├── job_service.py             job + checkpoint persistence
│   └── database_service.py        reading results
├── models/                        SQLAlchemy models (jobs, job_checkpoints)
├── docs/                          api-integration, database-schema, api-documentation, setup checklist
├── scripts/run_extraction_test.py end-to-end test that writes test-results/
├── tests/                         unit tests + mock HubSpot server
└── test-results/                  outputs of the test runs
```
