import pytest

pytestmark = pytest.mark.django_db

EXPECTED_PATHS = {
    "/api/v1/scan/start",
    "/api/v1/scan/status/{job_id}",
    "/api/v1/scan/result/{job_id}",
    "/api/v1/scan/cancel/{job_id}",
    "/api/v1/scan/remove/{job_id}",
    "/api/v1/jobs/jobs",
    "/api/v1/jobs/statistics",
    "/api/v1/health",
}


def test_openapi_schema_lists_all_endpoints(client):
    res = client.get("/api/schema/", HTTP_ACCEPT="application/json")
    assert res.status_code == 200
    assert EXPECTED_PATHS <= set(res.json()["paths"])


def test_swagger_ui_and_redoc_are_served(client):
    assert client.get("/api/docs/").status_code == 200
    assert client.get("/api/redoc/").status_code == 200
