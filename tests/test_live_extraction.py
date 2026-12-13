"""Real extraction tests against HubSpot.

Skipped unless HUBSPOT_TEST_TOKEN is set. Use a dedicated test account, never
production data:

    HUBSPOT_TEST_TOKEN=pat-... pytest -m live
"""

import os

import pytest
from django.urls import reverse

TOKEN = os.environ.get("HUBSPOT_TEST_TOKEN", "")

pytestmark = [
    pytest.mark.live,
    pytest.mark.django_db,
    pytest.mark.skipif(not TOKEN, reason="HUBSPOT_TEST_TOKEN not set"),
]


@pytest.fixture(autouse=True)
def real_provider(extraction_settings):
    extraction_settings.EXTRACTION = {
        **extraction_settings.EXTRACTION,
        "MAX_RETRIES": 5,
        "BACKOFF_SECONDS": 1.0,
    }


def test_live_extraction_end_to_end(api):
    start = api.post(
        reverse("scan-start"), {"api_token": TOKEN, "provider": "hubspot"}, format="json"
    )
    assert start.status_code == 202, start.json()
    job_id = start.json()["job_id"]

    status = api.get(reverse("scan-status", args=[job_id])).json()
    assert status["status"] == "completed", status

    result = api.get(reverse("scan-result", args=[job_id]), {"limit": 50}).json()
    assert result["count"] == status["record_count"]
    for record in result["results"]:
        assert record["id_from_service"]
        assert set(record) == {"id_from_service", "email", "first_name", "last_name"}

    assert api.delete(reverse("scan-remove", args=[job_id])).status_code == 200
    assert api.get(reverse("scan-status", args=[job_id])).status_code == 404


def test_live_invalid_token(api):
    res = api.post(reverse("scan-start"), {"api_token": "pat-na1-invalid-token"}, format="json")
    assert res.status_code == 401
