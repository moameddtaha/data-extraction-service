import hashlib
import uuid

from django.db import models
from django.db.models import Q


class JobStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    IN_PROGRESS = "in_progress", "In progress"
    COMPLETED = "completed", "Completed"
    FAILED = "failed", "Failed"
    CANCELLED = "cancelled", "Cancelled"


ACTIVE_STATUSES = (JobStatus.PENDING, JobStatus.IN_PROGRESS)
TERMINAL_STATUSES = (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED)


def fingerprint_token(token: str) -> str:
    """Return a one-way fingerprint of a provider token.

    The raw token is never stored; the fingerprint is only used to detect duplicate
    concurrent extractions for the same account.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class ExtractionJob(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    provider = models.CharField(max_length=50, db_index=True)
    status = models.CharField(
        max_length=20, choices=JobStatus.choices, default=JobStatus.PENDING, db_index=True
    )
    token_fingerprint = models.CharField(max_length=64, editable=False)
    record_count = models.PositiveIntegerField(default=0)
    error_message = models.TextField(blank=True, default="")
    retry_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    start_time = models.DateTimeField(null=True, blank=True)
    end_time = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            # Only one active job per provider account; enforced by the database so
            # concurrent start requests cannot race past the application check.
            models.UniqueConstraint(
                fields=["provider", "token_fingerprint"],
                condition=Q(status__in=["pending", "in_progress"]),
                name="unique_active_job_per_token",
            )
        ]

    def __str__(self) -> str:
        return f"{self.provider} job {self.id} ({self.status})"

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE_STATUSES

    @property
    def duration_seconds(self) -> float | None:
        if self.start_time and self.end_time:
            return round((self.end_time - self.start_time).total_seconds(), 3)
        return None


class ExtractedRecord(models.Model):
    job = models.ForeignKey(ExtractionJob, on_delete=models.CASCADE, related_name="records")
    id_from_service = models.CharField(max_length=255)
    email = models.CharField(max_length=320, blank=True, default="")
    first_name = models.CharField(max_length=255, blank=True, default="")
    last_name = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["job", "id_from_service"], name="unique_record_per_job"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.id_from_service} <{self.email}>"
