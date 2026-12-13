"""Job lifecycle: creating jobs and running extractions in the background."""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from django.conf import settings
from django.db import IntegrityError, close_old_connections, transaction
from django.db.models import F
from django.utils import timezone

from .models import ACTIVE_STATUSES, ExtractedRecord, ExtractionJob, JobStatus, fingerprint_token
from .providers import ProviderError, get_provider

logger = logging.getLogger(__name__)

_executor: ThreadPoolExecutor | None = None
_executor_lock = threading.Lock()


class DuplicateJobError(Exception):
    def __init__(self, existing_job: ExtractionJob) -> None:
        super().__init__("An extraction for this token is already running.")
        self.existing_job = existing_job


class InvalidStateError(Exception):
    """The requested action is not allowed in the job's current state."""


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    with _executor_lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(
                max_workers=settings.EXTRACTION["MAX_WORKERS"], thread_name_prefix="extraction"
            )
        return _executor


def start_job(*, provider_name: str, token: str, _attempt: int = 0) -> ExtractionJob:
    """Create a job and schedule it. Raises ``DuplicateJobError`` if one is active."""
    fingerprint = fingerprint_token(token)
    try:
        with transaction.atomic():
            job = ExtractionJob.objects.create(
                provider=provider_name, token_fingerprint=fingerprint
            )
    except IntegrityError:
        existing = ExtractionJob.objects.filter(
            provider=provider_name, token_fingerprint=fingerprint, status__in=ACTIVE_STATUSES
        ).first()
        if existing is None and _attempt == 0:
            # The other job finished between our insert and lookup; try once more.
            return start_job(provider_name=provider_name, token=token, _attempt=1)
        if existing is None:
            raise
        raise DuplicateJobError(existing) from None

    # The token only lives in memory for the duration of the job; it is never persisted.
    if settings.EXTRACTION["RUN_MODE"] == "sync":
        run_job(job.pk, token)
    else:
        transaction.on_commit(lambda: _get_executor().submit(_run_in_thread, job.pk, token))
    return job


def _run_in_thread(job_id, token: str) -> None:
    close_old_connections()
    try:
        run_job(job_id, token)
    finally:
        close_old_connections()


def _is_cancelled(job_id) -> bool:
    return ExtractionJob.objects.filter(pk=job_id, status=JobStatus.CANCELLED).exists()


def run_job(job_id, token: str) -> None:
    """Run one extraction to completion, honouring cancellation between pages."""
    started = ExtractionJob.objects.filter(pk=job_id, status=JobStatus.PENDING).update(
        status=JobStatus.IN_PROGRESS, start_time=timezone.now()
    )
    if not started:
        logger.info("Job %s is no longer pending; skipping.", job_id)
        return

    job = ExtractionJob.objects.get(pk=job_id)
    logger.info("Job %s started (provider=%s)", job_id, job.provider)

    def on_retry(message: str) -> None:
        ExtractionJob.objects.filter(pk=job_id).update(retry_count=F("retry_count") + 1)
        logger.info("Job %s retrying: %s", job_id, message)

    try:
        provider = get_provider(job.provider, token, on_retry=on_retry)
        total = 0
        for page in provider.iter_pages():
            if _is_cancelled(job_id):
                logger.info("Job %s cancelled after %s records", job_id, total)
                return
            if page:
                ExtractedRecord.objects.bulk_create(
                    [ExtractedRecord(job_id=job_id, **_record_fields(r)) for r in page],
                    ignore_conflicts=True,
                )
            total = ExtractedRecord.objects.filter(job_id=job_id).count()
            ExtractionJob.objects.filter(pk=job_id, status=JobStatus.IN_PROGRESS).update(
                record_count=total
            )
    except ProviderError as exc:
        _finish(job_id, JobStatus.FAILED, error=str(exc))
        logger.warning("Job %s failed: %s", job_id, exc)
        return
    except Exception:
        logger.exception("Job %s crashed", job_id)
        _finish(job_id, JobStatus.FAILED, error="Internal error during extraction.")
        return

    _finish(job_id, JobStatus.COMPLETED, record_count=total)
    logger.info("Job %s completed with %s records", job_id, total)


def _record_fields(record) -> dict:
    return {
        "id_from_service": record.id_from_service[:255],
        "email": record.email[:320],
        "first_name": record.first_name[:255],
        "last_name": record.last_name[:255],
    }


def _finish(job_id, status: str, *, error: str = "", record_count: int | None = None) -> None:
    fields = {"status": status, "end_time": timezone.now(), "error_message": error}
    if record_count is not None:
        fields["record_count"] = record_count
    # Only an in-progress job can finish; a concurrent cancel wins.
    ExtractionJob.objects.filter(pk=job_id, status=JobStatus.IN_PROGRESS).update(**fields)


def cancel_job(job: ExtractionJob) -> ExtractionJob:
    updated = ExtractionJob.objects.filter(pk=job.pk, status__in=ACTIVE_STATUSES).update(
        status=JobStatus.CANCELLED, end_time=timezone.now()
    )
    job.refresh_from_db()
    if not updated:
        raise InvalidStateError(f"Job cannot be cancelled because it is already {job.status}.")
    return job


def remove_job(job: ExtractionJob) -> None:
    if job.is_active:
        raise InvalidStateError(f"Job is still {job.status}. Cancel it before removing its data.")
    job.delete()
