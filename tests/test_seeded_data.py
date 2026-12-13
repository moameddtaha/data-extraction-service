"""Seeded data tests: internal API behaviour with no external dependency."""

import uuid

import pytest
from django.urls import reverse

from extraction.models import ExtractedRecord, ExtractionJob, JobStatus

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("name", ["pending", "in_progress", "completed", "failed", "cancelled"])
def test_status_matches_seeded_state(api, seeded, name):
    job = seeded[name]
    res = api.get(reverse("scan-status", args=[job.pk]))
    assert res.status_code == 200
    body = res.json()
    assert body["job_id"] == str(job.pk)
    assert body["status"] == job.status
    assert body["record_count"] == job.record_count
    assert set(body) >= {"start_time", "end_time", "created_at", "duration_seconds", "error"}


def test_status_metadata_for_completed_job(api, seeded):
    body = api.get(reverse("scan-status", args=[seeded["completed"].pk])).json()
    assert body["record_count"] == 3
    assert body["start_time"] and body["end_time"]
    assert body["duration_seconds"] == pytest.approx(20, abs=1)


def test_failed_job_status_exposes_error(api, seeded):
    body = api.get(reverse("scan-status", args=[seeded["failed"].pk])).json()
    assert body["error"] == "Provider returned HTTP 503"


def test_result_returns_seeded_records(api, seeded):
    res = api.get(reverse("scan-result", args=[seeded["completed"].pk]))
    assert res.status_code == 200
    body = res.json()
    assert body["count"] == 3
    assert body["results"][0] == {
        "id_from_service": "1000",
        "email": "person0@example.com",
        "first_name": "First0",
        "last_name": "Last0",
    }


def test_result_for_completed_job_with_zero_records(api, seeded):
    body = api.get(reverse("scan-result", args=[seeded["completed_empty"].pk])).json()
    assert body["count"] == 0
    assert body["results"] == []


def test_result_pagination(api, seeded):
    url = reverse("scan-result", args=[seeded["completed"].pk])
    first = api.get(url, {"limit": 2, "offset": 0}).json()
    assert first["count"] == 3 and len(first["results"]) == 2 and first["next"]
    second = api.get(url, {"limit": 2, "offset": 2}).json()
    assert len(second["results"]) == 1 and second["next"] is None
    ids = [r["id_from_service"] for r in first["results"] + second["results"]]
    assert ids == ["1000", "1001", "1002"]


def test_list_contains_all_seeded_jobs(api, seeded):
    body = api.get(reverse("jobs-list"), {"limit": 100}).json()
    assert body["count"] == len(seeded)
    assert {j["job_id"] for j in body["results"]} == {str(j.pk) for j in seeded.values()}


def test_list_filter_by_status(api, seeded):
    body = api.get(reverse("jobs-list"), {"status": "completed"}).json()
    assert body["count"] == 2
    assert all(j["status"] == "completed" for j in body["results"])


def test_list_invalid_status_filter_is_rejected(api, seeded):
    res = api.get(reverse("jobs-list"), {"status": "bogus"})
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "validation_error"


def test_list_pagination(api, seeded):
    body = api.get(reverse("jobs-list"), {"limit": 2}).json()
    assert body["count"] == len(seeded) and len(body["results"]) == 2 and body["next"]


def test_statistics_reflect_seeded_data(api, seeded):
    body = api.get(reverse("jobs-statistics")).json()
    assert body["total_jobs"] == 6
    assert body["completed_jobs"] == 2
    assert body["failed_jobs"] == 1
    assert body["active_jobs"] == 2
    assert body["jobs_by_status"] == {
        "pending": 1,
        "in_progress": 1,
        "completed": 2,
        "failed": 1,
        "cancelled": 1,
    }
    assert body["total_records_extracted"] == 3
    assert body["average_extraction_time_seconds"] == pytest.approx(15, abs=1)
    assert body["success_rate"] == pytest.approx(2 / 3, abs=1e-3)


def test_statistics_with_no_jobs(api, db):
    body = api.get(reverse("jobs-statistics")).json()
    assert body["total_jobs"] == 0
    assert body["average_extraction_time_seconds"] is None
    assert body["success_rate"] is None


def test_health(api, db):
    res = api.get(reverse("health"))
    assert res.status_code == 200
    assert res.json()["status"] == "ok"
    assert res.json()["database"] == "ok"


@pytest.mark.parametrize("name", ["pending", "in_progress"])
def test_cancel_active_job(api, seeded, name):
    job = seeded[name]
    res = api.post(reverse("scan-cancel", args=[job.pk]))
    assert res.status_code == 200
    assert res.json()["status"] == "cancelled"
    assert "cancelled" in res.json()["message"].lower()
    status = api.get(reverse("scan-status", args=[job.pk])).json()
    assert status["status"] == "cancelled" and status["end_time"]


@pytest.mark.parametrize("name", ["completed", "cancelled", "failed"])
def test_remove_finished_job(api, seeded, name):
    job = seeded[name]
    res = api.delete(reverse("scan-remove", args=[job.pk]))
    assert res.status_code == 200
    assert res.json()["job_id"] == str(job.pk)
    assert not ExtractionJob.objects.filter(pk=job.pk).exists()
    assert not ExtractedRecord.objects.filter(job_id=job.pk).exists()
    assert api.get(reverse("scan-status", args=[job.pk])).status_code == 404
    assert api.get(reverse("scan-result", args=[job.pk])).status_code == 404


def test_job_ids_are_uuids(seeded):
    assert all(isinstance(j.pk, uuid.UUID) for j in seeded.values())
    assert ExtractionJob.objects.filter(status=JobStatus.COMPLETED).count() == 2


def test_fail_stale_jobs_command(seeded):
    from datetime import timedelta

    from django.core.management import call_command
    from django.utils import timezone

    ExtractionJob.objects.filter(pk=seeded["in_progress"].pk).update(
        updated_at=timezone.now() - timedelta(hours=2)
    )
    call_command("fail_stale_jobs", minutes=30)
    seeded["in_progress"].refresh_from_db()
    seeded["pending"].refresh_from_db()
    assert seeded["in_progress"].status == JobStatus.FAILED
    assert seeded["pending"].status == JobStatus.PENDING


def test_seed_jobs_command(db):
    from django.core.management import call_command

    call_command("seed_jobs", records=5)
    assert ExtractionJob.objects.count() == 5
    assert ExtractedRecord.objects.count() == 5
