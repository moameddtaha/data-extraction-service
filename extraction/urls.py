from django.urls import path

from . import views

urlpatterns = [
    path("scan/start", views.ScanStartView.as_view(), name="scan-start"),
    path("scan/status/<str:job_id>", views.ScanStatusView.as_view(), name="scan-status"),
    path("scan/result/<str:job_id>", views.ScanResultView.as_view(), name="scan-result"),
    path("scan/cancel/<str:job_id>", views.ScanCancelView.as_view(), name="scan-cancel"),
    path("scan/remove/<str:job_id>", views.ScanRemoveView.as_view(), name="scan-remove"),
    path("jobs/jobs", views.JobListView.as_view(), name="jobs-list"),
    path("jobs/statistics", views.JobStatisticsView.as_view(), name="jobs-statistics"),
    path("health", views.HealthView.as_view(), name="health"),
]
