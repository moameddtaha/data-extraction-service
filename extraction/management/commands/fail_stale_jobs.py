"""Mark jobs left active by a crashed or restarted worker as failed.

Background threads do not survive a process restart, so run this on deploy/startup.
"""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from extraction.models import ACTIVE_STATUSES, ExtractionJob, JobStatus


class Command(BaseCommand):
    help = "Fail pending/in-progress jobs not updated for --minutes (default 30)."

    def add_arguments(self, parser):
        parser.add_argument("--minutes", type=int, default=30)

    def handle(self, *args, minutes: int, **options):
        cutoff = timezone.now() - timedelta(minutes=minutes)
        count = ExtractionJob.objects.filter(
            status__in=ACTIVE_STATUSES, updated_at__lt=cutoff
        ).update(
            status=JobStatus.FAILED,
            end_time=timezone.now(),
            error_message="Job was interrupted (worker stopped before it finished).",
        )
        self.stdout.write(self.style.SUCCESS(f"Marked {count} stale job(s) as failed."))
