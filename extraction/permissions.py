import hmac

from django.conf import settings
from rest_framework.permissions import BasePermission


class HasServiceAPIKey(BasePermission):
    """Require the ``X-API-Key`` header when ``SERVICE_API_KEY`` is configured.

    Leaving ``SERVICE_API_KEY`` empty disables the check, which is convenient for
    local development but should never be done in production.
    """

    message = "Missing or invalid X-API-Key header."

    def has_permission(self, request, view) -> bool:
        expected = settings.SERVICE_API_KEY
        if not expected:
            return True
        provided = request.headers.get("X-API-Key", "")
        return hmac.compare_digest(provided.encode(), expected.encode())
