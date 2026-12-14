# Test results

| Folder | What it is |
|---|---|
| `mock-run/` | A full dry run of `scripts/run_extraction_test.py --mock` against the bundled mock of the HubSpot deals endpoint (`tests/mock_hubspot_server.py`, 5 deals with the assignment's stages and amounts). It proves the Docker stack, API, pagination, rate-limit retry, Postgres load and checkpoint resume work. |
| *(this folder, top level)* | Results from a run against a real HubSpot test account: `python scripts/run_extraction_test.py` with `HUBSPOT_ACCESS_TOKEN` set, locally or through the **HubSpot extraction test** GitHub Actions workflow. See [docs/hubspot-setup-checklist.md](../docs/hubspot-setup-checklist.md). |

Files each run writes:

- `SUMMARY.md`: PASS/FAIL table for every check.
- `docker-startup.log`: output of `docker compose up -d --build`.
- `health-check.json`: `/health`, `/api/health`, `/docs/` and Swagger responses.
- `scan-start.json`, `scan-status.json`: the scan request (token redacted) and final status.
- `extraction-results.json`, `deal-ids.txt`: the extracted deals as returned by the API.
- `db-verification.txt`: table structure, row count, the deals, totals by stage, indexes, job and checkpoint rows straight from PostgreSQL.
- `checkpoint-resume-test.json` / `.txt`: a scan paused mid-way and resumed from its checkpoint.
- `service-logs.txt`: service container logs.

No access token is written to any of these files.

The five test deals created in HubSpot, with their IDs, are listed in
[hubspot-test-deals.md](hubspot-test-deals.md).
