from django.contrib import admin

from .models import ExtractedRecord, ExtractionJob


@admin.register(ExtractionJob)
class ExtractionJobAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "provider",
        "status",
        "record_count",
        "created_at",
        "start_time",
        "end_time",
    )
    list_filter = ("status", "provider")
    search_fields = ("id",)
    readonly_fields = ("token_fingerprint", "created_at", "updated_at")


@admin.register(ExtractedRecord)
class ExtractedRecordAdmin(admin.ModelAdmin):
    list_display = ("id_from_service", "email", "first_name", "last_name", "job")
    search_fields = ("email", "id_from_service")
    list_select_related = ("job",)
