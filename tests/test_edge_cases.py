"""Edge case tests: invalid input, wrong states, missing jobs, abuse."""

import uuid

import pytest
import responses
from django.urls import reverse

from extraction import services
from extraction.models import ExtractedRecord, ExtractionJob, JobStatus

from .conftest import HUBSPOT_URL, hubspot_page, make_job

pytestmark = pytest.mark.django_db

START = "/api/v1/scan/start"


# --- Invalid or missing API token -------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [{}, {"api_token": ""}, {"api_token": "   "}, {"api_token": None}],
    ids=["missing", "empty", "blank", "null"],
)
def test_missing_or_empty_token(api, payload):
    res = api.post(START, payload, format="json")
    assert res.status_code == 400
    err = res.json()["error"]
    assert err["code"] == "validation_error"
    assert "api_token" in err["details"]


@pytest.mark.parametrize("token", ["bad token with spaces", "tok<script>", "x" * 3000, "'; DROP--"])
def test_malformed_token(api, token):
    res = api.post(START, {"api_token": token}, format="json")
    assert res.status_code == 400
    assert ExtractionJob.objects.count() == 0


@responses.activate
def test_unauthorized_token_returns_401(api):
    responses.get(HUBSPOT_URL, status=401, json={"message": "Authentication credentials not found"})
    res = api.post(START, {"api_token": "pat-na1-revoked"}, format="json")
    assert res.status_code == 401
    assert res.json()["error"]["code"] == "invalid_token"
    assert "token" in res.json()["error"]["message"].lower()
    assert ExtractionJob.objects.count() == 0


def test_unauthorized_token_mock_provider(api):
    res = api.post(START, {"api_token": "invalid-token", "provider": "mock"}, format="json")
    assert res.status_code == 401


def test_unknown_provider(api):
    res = api.post(START, {"api_token": "abc", "provider": "salesforce"}, format="json")
    assert res.status_code == 400
    assert "provider" in res.json()["error"]["details"]


# --- Malformed request body --------------------------------------------------


def test_invalid_json_body(api):
    res = api.post(START, data="{not json", content_type="application/json")
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "parse_error"


def test_wrong_content_type(api):
    res = api.post(START, data="api_token=abc", content_type="text/plain")
    assert res.status_code == 415


def test_body_not_an_object(api):
    res = api.post(START, data='["api_token"]', content_type="application/json")
    assert res.status_code == 400


def test_wrong_method(api):
    assert api.get(START).status_code == 405


# --- Non-existent and malformed job IDs -------------------------------------


@pytest.mark.parametrize(
    "name,method",
    [
        ("scan-status", "get"),
        ("scan-result", "get"),
        ("scan-cancel", "post"),
        ("scan-remove", "delete"),
    ],
)
def test_unknown_job_id_returns_404(api, name, method):
    res = getattr(api, method)(reverse(name, args=[uuid.uuid4()]))
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "not_found"


@pytest.mark.parametrize(
    "bad_id",
    ["123", "not-a-uuid", "1' OR '1'='1", "%7B%24ne%3A1%7D", "a" * 500, "..%2F..%2Fetc%2Fpasswd"],
)
@pytest.mark.parametrize(
    "name,method",
    [
        ("scan-status", "get"),
        ("scan-result", "get"),
        ("scan-cancel", "post"),
        ("scan-remove", "delete"),
    ],
)
def test_malformed_job_id_rejected(api, seeded, bad_id, name, method):
    res = getattr(api, method)(f"/api/v1/{name.replace('-', '/')}/{bad_id}")
    assert res.status_code in (400, 404)
    if res.status_code == 400:
        assert res.json()["error"]["code"] == "invalid_job_id"
    # No data was touched.
    assert ExtractionJob.objects.count() == len(seeded)


# --- Results for incomplete jobs --------------------------------------------


@pytest.mark.parametrize("name", ["pending", "in_progress", "failed", "cancelled"])
def test_result_for_non_completed_job(api, seeded, name):
    res = api.get(reverse("scan-result", args=[seeded[name].pk]))
    assert res.status_code == 409
    err = res.json()["error"]
    assert err["code"] == "conflict"
    assert seeded[name].status in err["message"]


# --- Cancelling or removing in the wrong state ------------------------------


@pytest.mark.parametrize("name", ["completed", "failed", "cancelled"])
def test_cancel_finished_job(api, seeded, name):
    res = api.post(reverse("scan-cancel", args=[seeded[name].pk]))
    assert res.status_code == 409
    assert "cannot be cancelled" in res.json()["error"]["message"]
    seeded[name].refresh_from_db()
    assert seeded[name].status == name


@pytest.mark.parametrize("name", ["pending", "in_progress"])
def test_remove_active_job_requires_cancel_first(api, seeded, name):
    res = api.delete(reverse("scan-remove", args=[seeded[name].pk]))
    assert res.status_code == 409
    assert ExtractionJob.objects.filter(pk=seeded[name].pk).exists()


def test_cancelled_job_is_not_overwritten_by_worker(db):
    job = make_job(JobStatus.PENDING)
    services.cancel_job(job)
    services.run_job(job.pk, "demo")  # A worker picking it up late must not run it.
    job.refresh_from_db()
    assert job.status == JobStatus.CANCELLED
    assert ExtractedRecord.objects.filter(job=job).count() == 0


def test_cancel_during_extraction_stops_job(db, monkeypatch):
    job = make_job(JobStatus.PENDING)
    original = services._is_cancelled
    calls = {"n": 0}

    def cancel_after_first_page(job_id):
        calls["n"] += 1
        if calls["n"] == 2:
            ExtractionJob.objects.filter(pk=job_id).update(status=JobStatus.CANCELLED)
        return original(job_id)

    monkeypatch.setattr(services, "_is_cancelled", cancel_after_first_page)
    services.run_job(job.pk, "demo")
    job.refresh_from_db()
    assert job.status == JobStatus.CANCELLED
    assert ExtractedRecord.objects.filter(job=job).count() == 100


# --- Duplicate / concurrent starts ------------------------------------------


def test_duplicate_start_returns_existing_job(api, extraction_settings, monkeypatch):
    # Keep the first job pending so the second request overlaps it.
    monkeypatch.setattr(services, "run_job", lambda job_id, token: None)
    first = api.post(START, {"api_token": "same", "provider": "mock"}, format="json")
    second = api.post(START, {"api_token": "same", "provider": "mock"}, format="json")
    assert first.status_code == 202
    assert second.status_code == 409
    assert second.json()["error"]["details"]["job_id"] == first.json()["job_id"]
    assert ExtractionJob.objects.count() == 1


def test_same_token_can_start_again_after_completion(api):
    first = api.post(START, {"api_token": "again", "provider": "mock"}, format="json")
    second = api.post(START, {"api_token": "again", "provider": "mock"}, format="json")
    assert first.status_code == second.status_code == 202
    assert first.json()["job_id"] != second.json()["job_id"]


def test_different_tokens_run_in_parallel(api, monkeypatch):
    monkeypatch.setattr(services, "run_job", lambda job_id, token: None)
    assert api.post(START, {"api_token": "a", "provider": "mock"}, format="json").status_code == 202
    assert api.post(START, {"api_token": "b", "provider": "mock"}, format="json").status_code == 202


# --- Large data volumes ------------------------------------------------------


def test_large_result_set_pagination(api, extraction_settings):
    extraction_settings.EXTRACTION = {
        **extraction_settings.EXTRACTION,
        "MOCK_PROVIDER_RECORD_COUNT": 5000,
        "PAGE_SIZE": 500,
    }
    job_id = api.post(START, {"api_token": "big", "provider": "mock"}, format="json").json()[
        "job_id"
    ]
    url = reverse("scan-result", args=[job_id])

    seen, offset = set(), 0
    while True:
        page = api.get(url, {"limit": 1000, "offset": offset}).json()
        assert page["count"] == 5000
        assert all(
            set(r) == {"id_from_service", "email", "first_name", "last_name"}
            for r in page["results"]
        )
        seen.update(r["id_from_service"] for r in page["results"])
        if not page["next"]:
            break
        offset += 1000
    assert len(seen) == 5000


def test_limit_is_capped(api, seeded):
    body = api.get(reverse("scan-result", args=[seeded["completed"].pk]), {"limit": 10**9}).json()
    assert body["count"] == 3


@responses.activate
def test_duplicate_records_from_provider_are_deduplicated(api):
    responses.get(HUBSPOT_URL, json=hubspot_page(1, 1))  # token check
    responses.get(HUBSPOT_URL, json=hubspot_page(1, 3, after="2"))
    responses.get(HUBSPOT_URL, json=hubspot_page(2, 3))  # overlaps ids 2 and 3
    job_id = api.post(START, {"api_token": "dup"}, format="json").json()["job_id"]
    assert api.get(reverse("scan-status", args=[job_id])).json()["record_count"] == 4


# --- Service API key and throttling -----------------------------------------


def test_api_key_required_when_configured(api, settings):
    settings.SERVICE_API_KEY = "secret-key"
    assert api.get(reverse("jobs-list")).status_code == 403
    assert api.get(reverse("jobs-list"), HTTP_X_API_KEY="wrong").status_code == 403
    assert api.get(reverse("jobs-list"), HTTP_X_API_KEY="secret-key").status_code == 200
    # Health stays public for load balancers and uptime checks.
    assert api.get(reverse("health")).status_code == 200


def test_scan_start_is_rate_limited(api, settings):
    settings.REST_FRAMEWORK = {
        **settings.REST_FRAMEWORK,
        "DEFAULT_THROTTLE_RATES": {"anon": "1000/min", "scan_start": "2/min"},
    }
    from rest_framework.throttling import SimpleRateThrottle

    SimpleRateThrottle.THROTTLE_RATES = settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
    try:
        codes = [
            api.post(START, {"api_token": f"t{i}", "provider": "mock"}, format="json").status_code
            for i in range(3)
        ]
    finally:
        from rest_framework.settings import api_settings

        SimpleRateThrottle.THROTTLE_RATES = api_settings.DEFAULT_THROTTLE_RATES
    assert codes == [202, 202, 429]
