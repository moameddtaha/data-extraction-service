# Test results (mock HubSpot dry run)

Run at 2026-12-13T23:36:41.961887+00:00 against http://localhost:5200, tenant `mock-tenant`, scan `deals-test-20261213233620`.

| Check | Result | Detail |
|---|---|---|
| Docker stack builds and starts | PASS | exit code 0 |
| GET /health returns healthy | PASS | healthy |
| Swagger UI served at /docs/ | PASS | HTTP 200 |
| Scan completed | PASS | completed |
| All 5 test deals extracted | PASS | 5 deals |
| Deals stored in PostgreSQL | PASS | 5 rows for this scan |
| Pause / resume from checkpoint | PASS | pause HTTP 200, resume HTTP 202, final completed with 5 deals |

Files: health-check.json, scan-start.json, scan-status.json, extraction-results.json, deal-ids.txt, db-verification.txt, checkpoint-resume-test.json/.txt, service-logs.txt, docker-startup.log.
