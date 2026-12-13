from rest_framework.throttling import AnonRateThrottle


class ScanStartRateThrottle(AnonRateThrottle):
    """Stricter limit for starting scans, which call the third-party provider."""

    scope = "scan_start"
