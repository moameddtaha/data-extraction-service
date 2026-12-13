"""End-to-end extraction tests.

The HubSpot HTTP API is simulated with ``responses`` so the whole pipeline
(start -> poll status -> fetch results -> remove) runs deterministically. The same
flow against the real provider lives in ``test_live_extraction.py``.
"""

import time

import pytest
import requests
import responses
from django.urls import reverse
from responses import matchers

from extraction.models import ExtractionJob

from .conftest import HUBSPOT_URL, hubspot_page

pytestmark = pytest.mark.django_db

TOKEN = "test-hubspot-token"


def _mock_token_check(rsps, status=200):
    rsps.get(
        HUBSPOT_URL,
        json=hubspot_page(0, 1) if status == 200 else {"message": "error"},
        status=status,
        match=[matchers.query_param_matcher({"limit": "1", "archived": "false"})],
    )


def _contacts_matcher(after=None):
    params = {"limit": "100", "properties": "email,firstname,lastname", "archived": "false"}
    if after:
        params["after"] = after
    return [matchers.query_param_matcher(params)]


@responses.activate
def test_full_extraction_workflow():
    _mock_token_check(responses)
    responses.get(HUBSPOT_URL, json=hubspot_page(1, 100, after="101"), match=_contacts_matcher())
    responses.get(HUBSPOT_URL, json=hubspot_page(101, 50), match=_contacts_matcher("101"))

    from rest_framework.test import APIClient

    api = APIClient()
    start = api.post(reverse("scan-start"), {"api_token": TOKEN}, format="json")
    assert start.status_code == 202
    job_id = start.json()["job_id"]
    assert start["Location"].endswith(f"/api/v1/scan/status/{job_id}")

    status = api.get(reverse("scan-status", args=[job_id])).json()
    assert status["status"] == "completed"
    assert status["record_count"] == 150
    assert status["start_time"] and status["end_time"]

    result = api.get(reverse("scan-result", args=[job_id]), {"limit": 100}).json()
    assert result["count"] == 150
    first = result["results"][0]
    assert first == {
        "id_from_service": "1",
        "email": "c1@example.com",
        "first_name": "Jane1",
        "last_name": "Doe",
    }
    page2 = api.get(result["next"]).json()
    assert len(page2["results"]) == 50 and page2["next"] is None

    removed = api.delete(reverse("scan-remove", args=[job_id]))
    assert removed.status_code == 200
    assert api.get(reverse("scan-status", args=[job_id])).status_code == 404
    assert api.get(reverse("scan-result", args=[job_id])).status_code == 404


@responses.activate
def test_token_is_never_stored(api):
    _mock_token_check(responses)
    responses.get(HUBSPOT_URL, json=hubspot_page(1, 1), match=_contacts_matcher())
    api.post(reverse("scan-start"), {"api_token": TOKEN}, format="json")
    job = ExtractionJob.objects.get()
    assert TOKEN not in job.token_fingerprint
    assert len(job.token_fingerprint) == 64


@responses.activate
def test_records_with_missing_optional_fields(api):
    _mock_token_check(responses)
    responses.get(
        HUBSPOT_URL,
        json={"results": [{"id": "9", "properties": {"email": None}}]},
        match=_contacts_matcher(),
    )
    job_id = api.post(reverse("scan-start"), {"api_token": TOKEN}, format="json").json()["job_id"]
    record = api.get(reverse("scan-result", args=[job_id])).json()["results"][0]
    assert record == {"id_from_service": "9", "email": "", "first_name": "", "last_name": ""}


@responses.activate
def test_rate_limit_is_retried_then_succeeds(api):
    _mock_token_check(responses)
    responses.get(HUBSPOT_URL, status=429, headers={"Retry-After": "0"}, match=_contacts_matcher())
    responses.get(HUBSPOT_URL, json=hubspot_page(1, 5), match=_contacts_matcher())

    job_id = api.post(reverse("scan-start"), {"api_token": TOKEN}, format="json").json()["job_id"]
    status = api.get(reverse("scan-status", args=[job_id])).json()
    assert status["status"] == "completed"
    assert status["record_count"] == 5
    assert status["retry_count"] == 1


@responses.activate
def test_rate_limit_exhausted_fails_with_clear_error(api):
    _mock_token_check(responses)
    responses.get(HUBSPOT_URL, status=429, headers={"Retry-After": "0"}, match=_contacts_matcher())

    job_id = api.post(reverse("scan-start"), {"api_token": TOKEN}, format="json").json()["job_id"]
    status = api.get(reverse("scan-status", args=[job_id])).json()
    assert status["status"] == "failed"
    assert "rate limit" in status["error"].lower()
    assert status["retry_count"] == 2


@responses.activate
def test_provider_outage_fails_job(api):
    _mock_token_check(responses)
    responses.get(HUBSPOT_URL, status=503, match=_contacts_matcher())

    job_id = api.post(reverse("scan-start"), {"api_token": TOKEN}, format="json").json()["job_id"]
    status = api.get(reverse("scan-status", args=[job_id])).json()
    assert status["status"] == "failed"
    assert "503" in status["error"]
    assert api.get(reverse("scan-result", args=[job_id])).status_code == 409


@responses.activate
def test_provider_unreachable_on_start_returns_502(api):
    responses.get(HUBSPOT_URL, body=requests.ConnectionError("down"))
    res = api.post(reverse("scan-start"), {"api_token": TOKEN}, format="json")
    assert res.status_code == 502
    assert res.json()["error"]["code"] == "provider_unavailable"
    assert ExtractionJob.objects.count() == 0


@responses.activate
def test_provider_error_mid_extraction_fails_job(api):
    _mock_token_check(responses)
    responses.get(HUBSPOT_URL, json=hubspot_page(1, 100, after="101"), match=_contacts_matcher())
    responses.get(HUBSPOT_URL, status=500, match=_contacts_matcher("101"))

    job_id = api.post(reverse("scan-start"), {"api_token": TOKEN}, format="json").json()["job_id"]
    status = api.get(reverse("scan-status", args=[job_id])).json()
    assert status["status"] == "failed"
    assert status["end_time"]


@responses.activate
def test_unexpected_provider_payload_fails_job(api):
    _mock_token_check(responses)
    responses.get(HUBSPOT_URL, json={"unexpected": True}, match=_contacts_matcher())
    job_id = api.post(reverse("scan-start"), {"api_token": TOKEN}, format="json").json()["job_id"]
    status = api.get(reverse("scan-status", args=[job_id])).json()
    assert status["status"] == "failed"
    assert "results" in status["error"]


def test_mock_provider_extraction(api):
    res = api.post(reverse("scan-start"), {"api_token": "demo", "provider": "mock"}, format="json")
    assert res.status_code == 202
    job_id = res.json()["job_id"]
    assert api.get(reverse("scan-status", args=[job_id])).json()["record_count"] == 250


def test_mock_provider_outage(api):
    res = api.post(reverse("scan-start"), {"api_token": "fail", "provider": "mock"}, format="json")
    status = api.get(reverse("scan-status", args=[res.json()["job_id"]])).json()
    assert status["status"] == "failed"
    assert status["error"] == "Simulated provider outage."


@pytest.mark.django_db(transaction=True)
def test_background_thread_mode_with_polling(api, extraction_settings):
    """Real async lifecycle: pending/in_progress -> completed, observed by polling."""
    extraction_settings.EXTRACTION = {**extraction_settings.EXTRACTION, "RUN_MODE": "thread"}
    res = api.post(reverse("scan-start"), {"api_token": "demo", "provider": "mock"}, format="json")
    assert res.status_code == 202
    assert res.json()["status"] in ("pending", "in_progress", "completed")
    job_id = res.json()["job_id"]

    deadline = time.monotonic() + 10
    status = None
    while time.monotonic() < deadline:
        status = api.get(reverse("scan-status", args=[job_id])).json()["status"]
        if status in ("completed", "failed"):
            break
        time.sleep(0.05)
    assert status == "completed"
