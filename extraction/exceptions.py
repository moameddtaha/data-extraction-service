"""Consistent JSON error envelope: {"error": {"code", "message", "details"}}."""

from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.views import exception_handler


class ConflictError(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The request conflicts with the current state of the resource."
    default_code = "conflict"

    def __init__(self, detail=None, code=None, extra=None):
        super().__init__(detail, code)
        self.extra = extra


class ProviderAuthError(APIException):
    status_code = status.HTTP_401_UNAUTHORIZED
    default_detail = "Invalid API token provided."
    default_code = "invalid_token"


class ProviderUnavailable(APIException):
    status_code = status.HTTP_502_BAD_GATEWAY
    default_detail = "The third-party provider could not be reached."
    default_code = "provider_unavailable"


class InvalidJobId(APIException):
    status_code = status.HTTP_400_BAD_REQUEST
    default_detail = "Invalid job ID format. Expected a UUID."
    default_code = "invalid_job_id"


STATUS_CODES = {404: "not_found", 403: "permission_denied"}


def _first_message(detail) -> str:
    if isinstance(detail, dict):
        for value in detail.values():
            return _first_message(value)
    if isinstance(detail, list) and detail:
        return _first_message(detail[0])
    return str(detail)


def api_exception_handler(exc, context):
    response = exception_handler(exc, context)
    if response is None:
        return None

    if isinstance(exc, ValidationError):
        code = "validation_error"
        message = "Request validation failed: " + _first_message(exc.detail)
        details = exc.detail
    else:
        codes = exc.get_codes() if isinstance(exc, APIException) else None
        code = codes if isinstance(codes, str) else STATUS_CODES.get(response.status_code, "error")
        detail = (
            response.data.get("detail", response.data)
            if isinstance(response.data, dict)
            else response.data
        )
        message = str(detail)
        details = getattr(exc, "extra", None)

    body = {"error": {"code": code, "message": message}}
    if details:
        body["error"]["details"] = details
    response.data = body
    return response
