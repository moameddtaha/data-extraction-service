import logging
import uuid

from django.conf import settings
from django.db import DatabaseError, connection
from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, Sum
from django.urls import reverse
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import generics, status
from rest_framework.exceptions import NotFound
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from . import services
from .exceptions import ConflictError, InvalidJobId, ProviderAuthError, ProviderUnavailable
from .filters import ExtractionJobFilter
from .models import ACTIVE_STATUSES, ExtractedRecord, ExtractionJob, JobStatus
from .providers import InvalidTokenError, ProviderError, get_provider
from .serializers import (
    ActionResponseSerializer,
    ErrorSerializer,
    HealthSerializer,
    JobSerializer,
    RecordSerializer,
    ScanStartResponseSerializer,
    ScanStartSerializer,
    StatisticsSerializer,
)
from .throttling import ScanStartRateThrottle

logger = logging.getLogger(__name__)

API_VERSION = "1.0.0"
JOB_ID_MAX_LENGTH = 64

ERRORS = {
    400: OpenApiResponse(ErrorSerializer, description="Invalid input or job ID format."),
    404: OpenApiResponse(ErrorSerializer, description="Job not found."),
    409: OpenApiResponse(ErrorSerializer, description="Action not allowed in the job's state."),
}
JOB_ID_PARAM = OpenApiParameter(
    "job_id", str, OpenApiParameter.PATH, description="UUID returned by /scan/start."
)


def get_job_or_error(job_id: str) -> ExtractionJob:
    """Validate the job ID before touching the database (400), then look it up (404)."""
    if len(job_id) > JOB_ID_MAX_LENGTH:
        raise InvalidJobId()
    try:
        parsed = uuid.UUID(job_id)
    except ValueError:
        raise InvalidJobId() from None
    try:
        return ExtractionJob.objects.get(pk=parsed)
    except ExtractionJob.DoesNotExist:
        raise NotFound("Job ID not found.") from None


class ScanStartView(APIView):
    throttle_classes = [ScanStartRateThrottle]

    @extend_schema(
        tags=["scan"],
        summary="Start a new extraction job",
        request=ScanStartSerializer,
        responses={
            202: ScanStartResponseSerializer,
            400: ERRORS[400],
            401: OpenApiResponse(ErrorSerializer, description="Provider rejected the token."),
            409: OpenApiResponse(
                ErrorSerializer, description="An extraction for this token is already running."
            ),
            502: OpenApiResponse(ErrorSerializer, description="Provider unreachable."),
        },
    )
    def post(self, request):
        serializer = ScanStartSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        provider_name = serializer.validated_data["provider"]
        token = serializer.validated_data["api_token"]

        if settings.EXTRACTION["VALIDATE_TOKEN_ON_START"]:
            try:
                get_provider(provider_name, token).validate_token()
            except InvalidTokenError as exc:
                raise ProviderAuthError(str(exc)) from exc
            except ProviderError as exc:
                raise ProviderUnavailable(str(exc)) from exc

        try:
            job = services.start_job(provider_name=provider_name, token=token)
        except services.DuplicateJobError as exc:
            raise ConflictError(
                "An extraction for this token is already pending or in progress.",
                extra={"job_id": str(exc.existing_job.pk), "status": exc.existing_job.status},
            ) from exc

        job.refresh_from_db()
        status_url = request.build_absolute_uri(reverse("scan-status", args=[job.pk]))
        body = {
            "job_id": job.pk,
            "status": job.status,
            "message": "Extraction job accepted.",
            "status_url": status_url,
        }
        return Response(body, status=status.HTTP_202_ACCEPTED, headers={"Location": status_url})


class ScanStatusView(APIView):
    @extend_schema(
        tags=["scan"],
        summary="Get a job's status and metadata",
        parameters=[JOB_ID_PARAM],
        responses={200: JobSerializer, 400: ERRORS[400], 404: ERRORS[404]},
    )
    def get(self, request, job_id: str):
        return Response(JobSerializer(get_job_or_error(job_id)).data)


class ScanResultView(generics.ListAPIView):
    serializer_class = RecordSerializer
    filter_backends: list = []

    @extend_schema(
        tags=["scan"],
        summary="Get the extracted records of a completed job (paginated)",
        parameters=[JOB_ID_PARAM],
        responses={200: RecordSerializer(many=True), **ERRORS},
    )
    def get(self, request, *args, **kwargs):
        job = get_job_or_error(self.kwargs["job_id"])
        if job.status != JobStatus.COMPLETED:
            raise ConflictError(
                f"Results are not available because the job is {job.status}.",
                extra={"job_id": str(job.pk), "status": job.status},
            )
        self.job = job
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        return ExtractedRecord.objects.filter(job=self.job).order_by("id")


class ScanCancelView(APIView):
    @extend_schema(
        tags=["scan"],
        summary="Cancel a pending or in-progress job",
        request=None,
        parameters=[JOB_ID_PARAM],
        responses={200: ActionResponseSerializer, **ERRORS},
    )
    def post(self, request, job_id: str):
        job = get_job_or_error(job_id)
        try:
            job = services.cancel_job(job)
        except services.InvalidStateError as exc:
            raise ConflictError(
                str(exc), extra={"job_id": str(job.pk), "status": job.status}
            ) from exc
        return Response(
            {"job_id": job.pk, "status": job.status, "message": "Job cancelled successfully."}
        )


class ScanRemoveView(APIView):
    @extend_schema(
        tags=["scan"],
        summary="Delete a finished job and all its extracted data",
        parameters=[JOB_ID_PARAM],
        responses={200: ActionResponseSerializer, **ERRORS},
    )
    def delete(self, request, job_id: str):
        job = get_job_or_error(job_id)
        job_pk = job.pk
        try:
            services.remove_job(job)
        except services.InvalidStateError as exc:
            raise ConflictError(
                str(exc), extra={"job_id": str(job_pk), "status": job.status}
            ) from exc
        return Response({"job_id": job_pk, "message": "Job and extracted data removed."})


class JobListView(generics.ListAPIView):
    serializer_class = JobSerializer
    queryset = ExtractionJob.objects.all()
    filterset_class = ExtractionJobFilter
    ordering_fields = ["created_at", "start_time", "end_time", "record_count", "status"]
    ordering = ["-created_at"]

    @extend_schema(tags=["jobs"], summary="List all jobs (paginated, filterable)")
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)


class JobStatisticsView(APIView):
    @extend_schema(
        tags=["jobs"], summary="Aggregated job statistics", responses={200: StatisticsSerializer}
    )
    def get(self, request):
        by_status = {choice: 0 for choice in JobStatus.values}
        for row in ExtractionJob.objects.values("status").annotate(n=Count("id")):
            by_status[row["status"]] = row["n"]

        completed = ExtractionJob.objects.filter(
            status=JobStatus.COMPLETED, start_time__isnull=False, end_time__isnull=False
        )
        avg = completed.annotate(
            duration=ExpressionWrapper(
                F("end_time") - F("start_time"), output_field=DurationField()
            )
        ).aggregate(avg=Avg("duration"))["avg"]
        total_records = (
            ExtractionJob.objects.filter(status=JobStatus.COMPLETED).aggregate(
                total=Sum("record_count")
            )["total"]
            or 0
        )

        total = sum(by_status.values())
        finished = by_status[JobStatus.COMPLETED] + by_status[JobStatus.FAILED]
        data = {
            "total_jobs": total,
            "jobs_by_status": by_status,
            "completed_jobs": by_status[JobStatus.COMPLETED],
            "failed_jobs": by_status[JobStatus.FAILED],
            "active_jobs": sum(by_status[s] for s in ACTIVE_STATUSES),
            "total_records_extracted": total_records,
            "average_extraction_time_seconds": round(avg.total_seconds(), 3) if avg else None,
            "success_rate": round(by_status[JobStatus.COMPLETED] / finished, 4)
            if finished
            else None,
        }
        return Response(StatisticsSerializer(data).data)


class HealthView(APIView):
    permission_classes = [AllowAny]
    throttle_classes: list = []

    @extend_schema(
        tags=["health"],
        summary="Service health check",
        auth=[],
        responses={200: HealthSerializer, 503: HealthSerializer},
    )
    def get(self, request):
        db_status = "ok"
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
        except DatabaseError:
            logger.exception("Health check database probe failed")
            db_status = "unavailable"

        healthy = db_status == "ok"
        body = {
            "status": "ok" if healthy else "degraded",
            "database": db_status,
            "version": API_VERSION,
            "timestamp": timezone.now(),
        }
        return Response(
            HealthSerializer(body).data,
            status=status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE,
        )
