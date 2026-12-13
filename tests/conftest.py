import os
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

from extraction.models import ExtractedRecord, ExtractionJob, JobStatus, fingerprint_token

os.environ.setdefault("DJANGO_SECRET_KEY", "test-secret-key-not-for-production")

HUBSPOT_URL = "https://api.hubapi.com/crm/v3/objects/contacts"


@pytest.fixture(autouse=True)
def extraction_settings(settings):
    """Deterministic, fast defaults for every test."""
    settings.SERVICE_API_KEY = ""
    settings.EXTRACTION = {
        **settings.EXTRACTION,
        "RUN_MODE": "sync",
        "DEFAULT_PROVIDER": "hubspot",
        "VALIDATE_TOKEN_ON_START": True,
        "PAGE_SIZE": 100,
        "MAX_RETRIES": 2,
        "BACKOFF_SECONDS": 0.0,
        "HUBSPOT_API_BASE_URL": "https://api.hubapi.com",
        "MOCK_PROVIDER_RECORD_COUNT": 250,
    }
    cache.clear()
    yield settings
    cache.clear()


@pytest.fixture
def api():
    return APIClient()


def make_job(status, *, records=0, seconds=None, **extra):
    now = timezone.now()
    fields = {"start_time": None, "end_time": None}
    if status != JobStatus.PENDING:
        fields["start_time"] = now - timedelta(seconds=seconds or 10)
    if status in (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED):
        fields["end_time"] = now
    fields.update(extra)
    job = ExtractionJob.objects.create(
        provider="mock",
        status=status,
        token_fingerprint=fingerprint_token(f"{status}-{now.timestamp()}-{extra}-{records}"),
        record_count=records,
        **fields,
    )
    ExtractedRecord.objects.bulk_create(
        ExtractedRecord(
            job=job,
            id_from_service=str(1000 + i),
            email=f"person{i}@example.com",
            first_name=f"First{i}",
            last_name=f"Last{i}",
        )
        for i in range(records)
    )
    return job


@pytest.fixture
def seeded(db):
    """One job per state, plus a completed job with zero records."""
    return {
        "pending": make_job(JobStatus.PENDING),
        "in_progress": make_job(JobStatus.IN_PROGRESS),
        "completed": make_job(JobStatus.COMPLETED, records=3, seconds=20),
        "completed_empty": make_job(JobStatus.COMPLETED, records=0, seconds=10),
        "failed": make_job(JobStatus.FAILED, error_message="Provider returned HTTP 503"),
        "cancelled": make_job(JobStatus.CANCELLED),
    }


def hubspot_page(start, count, after=None):
    body = {
        "results": [
            {
                "id": str(start + i),
                "properties": {
                    "email": f"c{start + i}@example.com",
                    "firstname": f"Jane{start + i}",
                    "lastname": "Doe",
                },
            }
            for i in range(count)
        ]
    }
    if after:
        body["paging"] = {"next": {"after": after}}
    return body
