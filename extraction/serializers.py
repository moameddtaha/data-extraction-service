import re

from django.conf import settings
from rest_framework import serializers

from .models import ExtractedRecord, ExtractionJob
from .providers import available_providers

TOKEN_MAX_LENGTH = 2048
TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9._\-:+/=~]+$")


class ScanStartSerializer(serializers.Serializer):
    api_token = serializers.CharField(
        max_length=TOKEN_MAX_LENGTH,
        trim_whitespace=True,
        write_only=True,
        help_text="API token for the third-party provider (e.g. HubSpot Private App token).",
    )
    provider = serializers.CharField(
        required=False,
        max_length=50,
        help_text="Provider to extract from. Defaults to EXTRACTION_DEFAULT_PROVIDER.",
    )

    def validate_api_token(self, value: str) -> str:
        if not TOKEN_PATTERN.fullmatch(value):
            raise serializers.ValidationError("API token contains invalid characters.")
        return value

    def validate_provider(self, value: str) -> str:
        if value not in available_providers():
            raise serializers.ValidationError(
                f"Unknown provider. Choose one of: {', '.join(available_providers())}."
            )
        return value

    def validate(self, attrs):
        attrs.setdefault("provider", settings.EXTRACTION["DEFAULT_PROVIDER"])
        return attrs


class JobSerializer(serializers.ModelSerializer):
    job_id = serializers.UUIDField(source="id", read_only=True)
    duration_seconds = serializers.FloatField(read_only=True, allow_null=True)
    error = serializers.CharField(source="error_message", read_only=True)

    class Meta:
        model = ExtractionJob
        fields = [
            "job_id",
            "provider",
            "status",
            "record_count",
            "retry_count",
            "error",
            "created_at",
            "start_time",
            "end_time",
            "duration_seconds",
        ]
        read_only_fields = fields


class ScanStartResponseSerializer(serializers.Serializer):
    job_id = serializers.UUIDField()
    status = serializers.CharField()
    message = serializers.CharField()
    status_url = serializers.CharField()


class RecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = ExtractedRecord
        fields = ["id_from_service", "email", "first_name", "last_name"]


class ActionResponseSerializer(serializers.Serializer):
    job_id = serializers.UUIDField()
    status = serializers.CharField(required=False)
    message = serializers.CharField()


class StatisticsSerializer(serializers.Serializer):
    total_jobs = serializers.IntegerField()
    jobs_by_status = serializers.DictField(child=serializers.IntegerField())
    completed_jobs = serializers.IntegerField()
    failed_jobs = serializers.IntegerField()
    active_jobs = serializers.IntegerField()
    total_records_extracted = serializers.IntegerField()
    average_extraction_time_seconds = serializers.FloatField(allow_null=True)
    success_rate = serializers.FloatField(allow_null=True)


class HealthSerializer(serializers.Serializer):
    status = serializers.CharField()
    database = serializers.CharField()
    version = serializers.CharField()
    timestamp = serializers.DateTimeField()


class ErrorDetailSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()
    details = serializers.JSONField(required=False)


class ErrorSerializer(serializers.Serializer):
    error = ErrorDetailSerializer()
