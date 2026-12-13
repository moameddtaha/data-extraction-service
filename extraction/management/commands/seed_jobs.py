"""Seed demo jobs in every state so the API can be explored without a real token."""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from extraction.models import ExtractedRecord, ExtractionJob, JobStatus, fingerprint_token


class Command(BaseCommand):
    help = "Create demo extraction jobs (pending, in progress, completed, failed, cancelled)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--records", type=int, default=25, help="Records for the completed job."
        )
        parser.add_argument("--clear", action="store_true", help="Delete existing jobs first.")

    @transaction.atomic
    def handle(self, *args, records: int, clear: bool, **options):
        if clear:
            ExtractionJob.objects.all().delete()
        now = timezone.now()

        def make(status, idx, **extra):
            return ExtractionJob.objects.create(
                provider="mock",
                status=status,
                token_fingerprint=fingerprint_token(f"seed-{status}-{idx}-{now.timestamp()}"),
                **extra,
            )

        make(JobStatus.PENDING, 1)
        make(JobStatus.IN_PROGRESS, 1, start_time=now)
        completed = make(
            JobStatus.COMPLETED,
            1,
            start_time=now - timedelta(seconds=30),
            end_time=now,
            record_count=records,
        )
        ExtractedRecord.objects.bulk_create(
            ExtractedRecord(
                job=completed,
                id_from_service=str(500 + i),
                email=f"seed{i}@example.com",
                first_name=f"Seed{i}",
                last_name="User",
            )
            for i in range(records)
        )
        make(
            JobStatus.FAILED,
            1,
            start_time=now - timedelta(seconds=5),
            end_time=now,
            error_message="Simulated provider outage.",
        )
        make(JobStatus.CANCELLED, 1, end_time=now)
        self.stdout.write(self.style.SUCCESS(f"Seeded 5 jobs; completed job id: {completed.pk}"))
