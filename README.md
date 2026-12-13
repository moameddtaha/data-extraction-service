# Data Extraction Service

A Django REST API that extracts contact records (`email`, `first_name`, `last_name`,
`id_from_service`) from a third-party provider in the background. Clients start a scan,
poll its status, page through the results, and cancel or remove jobs.

The API and test suite follow the
[Data Extraction Service API Test Workflow](https://github.com/greentreegroup/policy/blob/main/TEST-GUIDELINES-V1.md):
seeded data tests, real extraction tests and edge case tests.

## Features

- All eight endpoints from the guideline, under `/api/v1/`
- Asynchronous jobs with the lifecycle `pending → in_progress → completed | failed | cancelled`
- Pluggable providers: **HubSpot** (Private App or OAuth token) and an offline **mock** provider
- Provider tokens are checked on start (`401` if rejected) and are never stored; only a SHA-256
  fingerprint is kept to block duplicate concurrent scans
- Retries with exponential backoff, honouring `Retry-After` on provider rate limits (`429`)
- Limit/offset pagination on results and job lists, plus filtering and ordering on jobs
- Consistent JSON errors, strict input validation, optional `X-API-Key` protection and request throttling
- OpenAPI 3 schema with Swagger UI and ReDoc
- 100+ automated tests (97% coverage), Ruff linting and GitHub Actions CI

## Tech stack

Python 3.11+, Django 5.2, Django REST framework, drf-spectacular, django-filter,
django-environ, requests. SQLite by default, PostgreSQL via `DATABASE_URL`.

## Project structure

```
config/                 Django settings, root URLs, WSGI/ASGI
extraction/
  models.py             ExtractionJob, ExtractedRecord
  services.py           Job lifecycle: start, run, cancel, remove
  views.py              API endpoints
  serializers.py        Request/response schemas
  providers/            Provider interface, HubSpot, mock, resilient HTTP client
  management/commands/  seed_jobs, fail_stale_jobs
tests/                  Seeded data, real extraction, edge case, live and docs tests
```

## Setup

```bash
git clone <repo-url> && cd data-extraction-service
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt  # or requirements.txt for production only

cp .env.example .env                 # then set DJANGO_SECRET_KEY
python manage.py migrate
python manage.py runserver
```

Generate a secret key with:

```bash
python -c "from django.core.management.utils import get_random_secret_key as k; print(k())"
```

Open the API docs at <http://localhost:8000/api/docs/>.

### Configuration

Every setting comes from environment variables or `.env`; see [`.env.example`](.env.example).
The most important ones:

| Variable | Default | Purpose |
| --- | --- | --- |
| `DJANGO_SECRET_KEY` | required | Django secret key |
| `DEBUG` | `False` | Debug mode |
| `DATABASE_URL` | SQLite | e.g. `postgres://user:pass@host:5432/db` |
| `SERVICE_API_KEY` | empty | If set, clients must send it in `X-API-Key` |
| `EXTRACTION_DEFAULT_PROVIDER` | `hubspot` | `hubspot` or `mock` |
| `EXTRACTION_RUN_MODE` | `thread` | `thread` (background pool) or `sync` (inline) |
| `EXTRACTION_MAX_RETRIES` | `5` | Retries for rate limits and provider errors |
| `THROTTLE_SCAN_START_RATE` | `10/min` | Rate limit on `/scan/start` |

## Usage

### Try it without a real token

Use the mock provider, or seed demo jobs in every state:

```bash
python manage.py seed_jobs --records 25
```

### Workflow

```bash
# 1. Start a scan (202 Accepted)
curl -X POST http://localhost:8000/api/v1/scan/start \
  -H "Content-Type: application/json" \
  -d '{"api_token": "pat-na1-...", "provider": "hubspot"}'
# {"job_id": "3f2c...", "status": "pending", "message": "Extraction job accepted.", "status_url": "..."}

# 2. Poll until status is completed or failed
curl http://localhost:8000/api/v1/scan/status/<job_id>

# 3. Fetch results, 100 at a time
curl "http://localhost:8000/api/v1/scan/result/<job_id>?limit=100&offset=0"

# 4. Clean up
curl -X DELETE http://localhost:8000/api/v1/scan/remove/<job_id>
```

For a local run with the mock provider, send `{"api_token": "demo", "provider": "mock"}`.
Mock tokens starting with `invalid` are rejected, and `fail` simulates a provider outage.

### Endpoints

| Method | Path | Description | Success |
| --- | --- | --- | --- |
| POST | `/api/v1/scan/start` | Start an extraction job | `202` |
| GET | `/api/v1/scan/status/<job_id>` | Job status, record count, timings, error | `200` |
| GET | `/api/v1/scan/result/<job_id>` | Extracted records, paginated (`limit`, `offset`) | `200` |
| POST | `/api/v1/scan/cancel/<job_id>` | Cancel a pending or in-progress job | `200` |
| DELETE | `/api/v1/scan/remove/<job_id>` | Delete a finished job and its records | `200` |
| GET | `/api/v1/jobs/jobs` | List jobs; filters `status`, `provider`, `created_after`, `created_before`; `ordering` | `200` |
| GET | `/api/v1/jobs/statistics` | Totals per status, records, average duration, success rate | `200` |
| GET | `/api/v1/health` | Service and database health (always public) | `200` / `503` |

### Error handling

Errors share one shape:

```json
{"error": {"code": "conflict", "message": "Results are not available because the job is pending.",
           "details": {"job_id": "3f2c...", "status": "pending"}}}
```

| Case | Status |
| --- | --- |
| Missing, empty or malformed token, malformed JSON, unknown provider | `400` |
| Malformed job ID (not a UUID, too long, injection attempts) | `400` |
| Token rejected by the provider | `401` |
| Missing or wrong `X-API-Key` (when enabled) | `403` |
| Unknown job ID | `404` |
| Results of an unfinished job, cancelling a finished job, removing an active job, duplicate scan for the same token | `409` |
| Our own rate limit exceeded | `429` |
| Provider unreachable when starting | `502` |

Provider failures during a running job (outage, repeated `429`, bad payload) move the job to
`failed`, and `/scan/status` shows the reason in `error`.

## API documentation

| URL | What |
| --- | --- |
| `/api/docs/` | Swagger UI |
| `/api/redoc/` | ReDoc |
| `/api/schema/` | OpenAPI 3 schema (YAML, or JSON with `Accept: application/json`) |

If `SERVICE_API_KEY` is set, press **Authorize** in Swagger UI and enter the key.

## Testing

```bash
pytest                                  # all offline tests
pytest --cov=extraction                 # with coverage
HUBSPOT_TEST_TOKEN=pat-... pytest -m live   # real extraction against a HubSpot test account
ruff check . && ruff format --check .
```

| File | Covers |
| --- | --- |
| `tests/test_seeded_data.py` | Status, results, pagination, job list, statistics, health, cancel, remove on seeded jobs |
| `tests/test_real_extraction.py` | Full start → poll → result → remove flow with the HubSpot API simulated, retries, outages, background thread mode |
| `tests/test_edge_cases.py` | Invalid tokens, malformed bodies and IDs, wrong states, duplicates, large datasets, API key, throttling |
| `tests/test_live_extraction.py` | The same flow against the real HubSpot API (skipped without a token) |
| `tests/test_docs.py` | OpenAPI schema, Swagger UI and ReDoc |

## Adding a provider

1. Subclass `extraction.providers.base.BaseProvider` and implement `validate_token()` and
   `iter_pages()`, raising `InvalidTokenError` or `ProviderError` on failure.
2. Register it in `EXTRACTION["PROVIDERS"]` in `config/settings.py`.

`ResilientClient` in `extraction/providers/http.py` gives HTTP providers retries and rate limit
handling for free.

## Production notes

- Set `DEBUG=False`, a strong `DJANGO_SECRET_KEY`, `ALLOWED_HOSTS`, `SERVICE_API_KEY` and a
  PostgreSQL `DATABASE_URL`, then run `python manage.py collectstatic`.
- Serve with `gunicorn config.wsgi:application`.
- Jobs run in an in-process thread pool, so they don't survive a restart. Run
  `python manage.py fail_stale_jobs` on startup to mark interrupted jobs as failed. For heavy
  workloads, swap the runner in `extraction/services.py` for a queue such as Celery or RQ.
- Throttling uses Django's cache; configure a shared cache such as Redis when running several
  instances.
