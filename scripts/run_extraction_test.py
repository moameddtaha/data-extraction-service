#!/usr/bin/env python3
"""
End-to-end test for the HubSpot deals ETL service. Produces the files in test-results/.

Real run (uses your HubSpot service key or private app token; the script never writes it
to test-results or logs). Give the token in ONE of these ways:
    - put HUBSPOT_ACCESS_TOKEN=pat-... in .env (git-ignored), or
    - export HUBSPOT_ACCESS_TOKEN=pat-...          # macOS / Linux / Git Bash
      $env:HUBSPOT_ACCESS_TOKEN="pat-..."          # Windows PowerShell
    - or just run the script and paste it when asked (input hidden)
    python scripts/run_extraction_test.py

Dry run against the bundled mock HubSpot (no account needed):
    python scripts/run_extraction_test.py --mock

What it does:
  1. docker compose up -d --build, then waits for GET /health
  2. checks GET /health, GET /api/health and GET /docs/
  3. starts a scan, polls until it finishes, saves status and results
  4. checks that the 5 test deals were extracted
  5. queries PostgreSQL directly (table structure, rows, indexes, checkpoints)
  6. runs a pause / resume test to prove checkpointing
  7. saves the service logs and writes SUMMARY.md

Only the Python standard library and Docker Compose are needed.
"""

import argparse
import getpass
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVICE = "hubspot_deals_service_dev"
POSTGRES = "postgres_dev"
DB_NAME = "hubspot_deals_data_dev"
EXPECTED_DEALS = 5

TOKEN = ""  # filled at runtime, used only for redaction


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def redact(text: str) -> str:
    if TOKEN and TOKEN in text:
        text = text.replace(TOKEN, "[REDACTED-TOKEN]")
    return text


def log(message: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {message}", flush=True)


def http(method: str, url: str, body=None, timeout: int = 30):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode()
            status = resp.status
    except urllib.error.HTTPError as err:
        raw = err.read().decode()
        status = err.code
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, raw


def compose(*args, env=None, check=True, capture=True):
    cmd = ["docker", "compose", *args]
    result = subprocess.run(cmd, cwd=ROOT, env=env, text=True,
                            capture_output=capture)
    if check and result.returncode != 0:
        sys.exit(f"Command failed: {' '.join(cmd)}\n{result.stdout}\n{result.stderr}")
    return result


def psql(sql: str) -> str:
    result = compose("exec", "-T", POSTGRES, "psql", "-U", "postgres", "-d", DB_NAME,
                     "-P", "pager=off", "-c", sql, check=False)
    return (result.stdout or "") + (result.stderr or "")


def save(out_dir: Path, name: str, content) -> None:
    path = out_dir / name
    if not isinstance(content, str):
        content = json.dumps(content, indent=2, default=str)
    path.write_text(redact(content) + ("\n" if not content.endswith("\n") else ""),
                    encoding="utf-8")
    log(f"saved {path.relative_to(ROOT)}")


def wait_for_health(base: str, timeout: int = 180) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            status, body = http("GET", f"{base}/health", timeout=5)
            if status == 200:
                return body
        except (urllib.error.URLError, ConnectionError, OSError):
            pass
        time.sleep(3)
    sys.exit("Service did not become healthy in time. Run: docker compose logs " + SERVICE)


def wait_for_scan(base: str, scan_id: str, timeout: int = 300, until=None) -> dict:
    until = until or {"completed", "failed", "cancelled"}
    deadline = time.time() + timeout
    body = {}
    while time.time() < deadline:
        _, body = http("GET", f"{base}/api/scan/{scan_id}/status")
        state = (body.get("data") or {}).get("status") if isinstance(body, dict) else None
        if state in until:
            return body
        time.sleep(2)
    return body


def scan_request(scan_id: str, org_id: str, token: str, filters=None) -> dict:
    return {"config": {"scanId": scan_id, "organizationId": org_id, "type": ["deals"],
                       "auth": {"accessToken": token}, "filters": filters or {}}}


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def token_from_dotenv() -> str:
    """Read HUBSPOT_ACCESS_TOKEN from the project's .env file, if present."""
    dotenv = ROOT / ".env"
    if not dotenv.is_file():
        return ""
    for line in dotenv.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if line.startswith("HUBSPOT_ACCESS_TOKEN="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def main() -> int:
    global TOKEN
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mock", action="store_true",
                        help="use the bundled mock HubSpot instead of the real API")
    parser.add_argument("--org-id", default=os.environ.get("ORG_ID"),
                        help="tenant id to store the data under (default: hubspot-test, "
                             "or mock-tenant with --mock)")
    parser.add_argument("--base-url", default="http://localhost:5200")
    parser.add_argument("--skip-build", action="store_true",
                        help="do not run docker compose up --build first")
    parser.add_argument("--skip-resume-test", action="store_true")
    args = parser.parse_args()

    base = args.base_url.rstrip("/")
    out_dir = ROOT / "test-results" / ("mock-run" if args.mock else "")
    out_dir.mkdir(parents=True, exist_ok=True)
    org_id = args.org_id or ("mock-tenant" if args.mock else "hubspot-test")

    if args.mock:
        TOKEN = "mock-token-for-local-dry-run"
    else:
        TOKEN = os.environ.get("HUBSPOT_ACCESS_TOKEN", "").strip() or token_from_dotenv()
        if not TOKEN:
            TOKEN = getpass.getpass("HubSpot service key / access token (input hidden): ").strip()
        if not TOKEN:
            sys.exit("No token given. Set HUBSPOT_ACCESS_TOKEN or type it when asked.")

    checks = []  # (name, passed, detail)

    # 1. start the stack ----------------------------------------------------- #
    env = dict(os.environ)
    env.pop("HUBSPOT_ACCESS_TOKEN", None)  # the container never needs it
    if args.mock:
        env["HUBSPOT_API_BASE_URL"] = "http://localhost:8999"
    else:
        env.pop("HUBSPOT_API_BASE_URL", None)

    if not args.skip_build:
        log("docker compose up -d --build (this can take a few minutes the first time)")
        build = compose("up", "-d", "--build", env=env, check=False)
        save(out_dir, "docker-startup.log", (build.stdout or "") + (build.stderr or ""))
        checks.append(("Docker stack builds and starts", build.returncode == 0,
                       f"exit code {build.returncode}"))
        if build.returncode != 0:
            sys.exit("docker compose up failed, see test-results/docker-startup.log")
    else:
        compose("up", "-d", env=env, check=False)

    log("waiting for /health")
    health = wait_for_health(base)
    if args.mock:
        compose("exec", "-d", SERVICE, "python", "tests/mock_hubspot_server.py", check=False)
        time.sleep(2)

    # 2. health + docs -------------------------------------------------------- #
    api_health_status, api_health = http("GET", f"{base}/api/health")
    docs_status, _ = http("GET", f"{base}/docs/")
    swagger_status, swagger = http("GET", f"{base}/api/swagger.json")
    save(out_dir, "health-check.json", {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "GET /health": health,
        "GET /api/health": {"http_status": api_health_status, "body": api_health},
        "GET /docs/": {"http_status": docs_status},
        "GET /api/swagger.json": {"http_status": swagger_status,
                                  "paths": sorted((swagger or {}).get("paths", {}).keys())
                                  if isinstance(swagger, dict) else None},
    })
    checks.append(("GET /health returns healthy", health.get("status") == "healthy",
                   health.get("status")))
    checks.append(("Swagger UI served at /docs/", docs_status == 200, f"HTTP {docs_status}"))

    # 3. full extraction ------------------------------------------------------ #
    scan_id = f"deals-test-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
    log(f"starting scan {scan_id}")
    start_status, start_body = http("POST", f"{base}/api/scan/start",
                                     scan_request(scan_id, org_id, TOKEN))
    save(out_dir, "scan-start.json", {"http_status": start_status, "body": start_body})
    status_body = wait_for_scan(base, scan_id)
    save(out_dir, "scan-status.json", status_body)
    job = status_body.get("data") or {}
    checks.append(("Scan completed", job.get("status") == "completed",
                   job.get("status") if job.get("status") != "failed"
                   else f"failed: {job.get('errorMessage')}"))

    _, tables = http("GET", f"{base}/api/results/{scan_id}/tables")
    _, results = http("GET", f"{base}/api/results/{scan_id}/result?tableName=hubspot_deals&limit=100")
    save(out_dir, "extraction-results.json", {"tables": tables, "results": results})

    records = ((results or {}).get("data") or {}).get("records") or [] \
        if isinstance(results, dict) else []
    lines = ["deal_id\tdealname\tamount\tdealstage\tclosedate"]
    for r in sorted(records, key=lambda r: float(r.get("amount") or 0)):
        lines.append(f"{r.get('id')}\t{r.get('dealname')}\t{r.get('amount')}\t"
                     f"{r.get('dealstage')}\t{r.get('closedate')}")
    save(out_dir, "deal-ids.txt", "\n".join(lines))
    checks.append((f"All {EXPECTED_DEALS} test deals extracted",
                   len(records) >= EXPECTED_DEALS, f"{len(records)} deals"))

    # 4. database verification ----------------------------------------------- #
    dataset = ((job.get("metadata") or {}).get("dataset_name")) or ""
    table = f'"{dataset}"."hubspot_deals"' if dataset else "hubspot_deals"
    db_report = [
        f"-- Database verification, {datetime.now(timezone.utc).isoformat()}",
        f"-- Database: {DB_NAME}   Tenant schema: {dataset}",
        "", "== Table structure ==", psql(f"\\d {table}"),
        "== Row count ==", psql(f"SELECT COUNT(*) AS deals FROM {table};"),
        "== Deals ==", psql(
            f"SELECT id, dealname, amount, dealstage, closedate, pipeline, "
            f"_tenant_id, _scan_id, _extracted_at FROM {table} ORDER BY amount;"),
        "== Totals by stage ==", psql(
            f"SELECT dealstage, COUNT(*) AS deals, SUM(amount) AS total_amount "
            f"FROM {table} GROUP BY dealstage ORDER BY dealstage;"),
        "== Indexes ==", psql(
            f"SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = '{dataset}' "
            f"AND tablename = 'hubspot_deals' ORDER BY indexname;"),
        "== Job record ==", psql(
            f"SELECT id, \"organizationId\", status, \"recordsExtracted\", \"startTime\", "
            f"\"endTime\" FROM jobs WHERE id = '{scan_id}';"),
        "== Checkpoints ==", psql(
            f"SELECT phase, \"recordsProcessed\", cursor, \"pageNumber\", \"createdAt\" "
            f"FROM job_checkpoints WHERE job_id = '{scan_id}' ORDER BY id;"),
    ]
    save(out_dir, "db-verification.txt", "\n".join(db_report))
    count_out = psql(f"SELECT COUNT(*) FROM {table} WHERE _scan_id = '{scan_id}';")
    digits = [int(tok) for tok in count_out.split() if tok.isdigit()]
    db_count = digits[0] if digits else 0
    checks.append(("Deals stored in PostgreSQL", db_count >= EXPECTED_DEALS,
                   f"{db_count} rows for this scan"))

    # 5. checkpoint pause / resume ------------------------------------------- #
    if not args.skip_resume_test and job.get("status") == "completed":
        resume_id = f"{scan_id}-resume"
        log(f"pause/resume test with scan {resume_id} (1 deal per page, 3 s between pages)")
        http("POST", f"{base}/api/scan/start", scan_request(
            resume_id, org_id, TOKEN,
            {"pageSize": 1, "checkpointInterval": 1, "pageDelaySeconds": 3}))
        time.sleep(5)
        pause_status, pause_body = http("POST", f"{base}/api/scan/{resume_id}/pause")
        paused = wait_for_scan(base, resume_id, timeout=30, until={"paused", "completed", "failed"})
        time.sleep(4)  # let the worker save its pause checkpoint and load what it has
        _, paused = http("GET", f"{base}/api/scan/{resume_id}/status")
        rows_at_pause = psql(f"SELECT COUNT(*) FROM {table} WHERE _scan_id = '{resume_id}';")
        resume_status, resume_body = http("POST", f"{base}/api/scan/{resume_id}/resume")
        final = wait_for_scan(base, resume_id)
        checkpoints = psql(
            f"SELECT phase, \"recordsProcessed\", cursor, \"pageNumber\", \"createdAt\" "
            f"FROM job_checkpoints WHERE job_id = '{resume_id}' ORDER BY id;")
        rows_after = psql(f"SELECT COUNT(*) AS rows, COUNT(DISTINCT id) AS distinct_ids "
                          f"FROM {table} WHERE _scan_id = '{resume_id}';")
        save(out_dir, "checkpoint-resume-test.json", {
            "scan_id": resume_id,
            "pause_request": {"http_status": pause_status, "body": pause_body},
            "status_after_pause": paused,
            "resume_request": {"http_status": resume_status, "body": resume_body},
            "final_status": final,
        })
        save(out_dir, "checkpoint-resume-test.txt", "\n".join([
            f"Scan {resume_id}: paused, then resumed from its latest checkpoint.",
            "", "Rows loaded when paused:", rows_at_pause,
            "Checkpoints:", checkpoints, "Rows after resume:", rows_after]))
        final_job = (final or {}).get("data") or {}
        checks.append(("Pause / resume from checkpoint",
                       pause_status == 200 and resume_status == 202
                       and final_job.get("status") == "completed"
                       and (final_job.get("recordsExtracted") or 0) >= EXPECTED_DEALS,
                       f"pause HTTP {pause_status}, resume HTTP {resume_status}, "
                       f"final {final_job.get('status')} with {final_job.get('recordsExtracted')} deals"))

    # 6. logs + summary ------------------------------------------------------- #
    logs = compose("logs", "--no-color", "--tail", "400", SERVICE, check=False)
    save(out_dir, "service-logs.txt", (logs.stdout or "") + (logs.stderr or ""))

    passed = all(ok for _, ok, _ in checks)
    summary = [
        f"# Test results{' (mock HubSpot dry run)' if args.mock else ''}",
        "",
        f"Run at {datetime.now(timezone.utc).isoformat()} against {base}, "
        f"tenant `{org_id}`, scan `{scan_id}`.",
        "",
        "| Check | Result | Detail |",
        "|---|---|---|",
    ]
    summary += [f"| {name} | {'PASS' if ok else 'FAIL'} | {detail} |" for name, ok, detail in checks]
    summary += ["", "Files: health-check.json, scan-start.json, scan-status.json, "
                    "extraction-results.json, deal-ids.txt, db-verification.txt, "
                    "checkpoint-resume-test.json/.txt, service-logs.txt, docker-startup.log."]
    save(out_dir, "SUMMARY.md", "\n".join(summary))

    print()
    for name, ok, detail in checks:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}  ({detail})")
    print(f"\nOverall: {'PASS' if passed else 'FAIL'}. Results are in {out_dir}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
