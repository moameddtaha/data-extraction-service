"""
HubSpot CRM v3 Deals API client.

Handles:
- Private app token authentication (Bearer token, never logged)
- Cursor pagination through /crm/v3/objects/deals (``after`` cursor)
- Client-side rate limiting (HubSpot private apps: 150 requests per 10 seconds)
- Retries with backoff on 429 (honours Retry-After) and 5xx responses
- Mapping HTTP errors to typed exceptions
- Credential validation
"""

import os
import threading
import time
from collections import deque
from typing import Any, Deque, Dict, Iterator, List, Optional

import requests

from loki_logger import get_logger

# Deal properties requested by default. HubSpot only returns a handful of
# properties unless they are asked for explicitly.
DEFAULT_DEAL_PROPERTIES: List[str] = [
    "dealname",
    "amount",
    "dealstage",
    "pipeline",
    "closedate",
    "createdate",
    "hs_lastmodifieddate",
    "dealtype",
    "description",
    "hubspot_owner_id",
    "hs_object_id",
    "hs_priority",
    "hs_deal_stage_probability",
    "hs_forecast_amount",
    "hs_is_closed",
    "hs_is_closed_won",
    "amount_in_home_currency",
    "deal_currency_code",
    "days_to_close",
    "num_associated_contacts",
]

DEALS_ENDPOINT = "/crm/v3/objects/deals"
MAX_PAGE_SIZE = 100  # HubSpot maximum for the objects endpoint


class HubSpotAPIError(Exception):
    """Base error for HubSpot API failures."""

    def __init__(self, message: str, status_code: Optional[int] = None,
                 correlation_id: Optional[str] = None):
        super().__init__(message)
        self.status_code = status_code
        self.correlation_id = correlation_id


class HubSpotAuthError(HubSpotAPIError):
    """401: token missing, invalid or expired."""


class HubSpotPermissionError(HubSpotAPIError):
    """403: token lacks the crm.objects.deals.read scope."""


class HubSpotNotFoundError(HubSpotAPIError):
    """404: resource does not exist."""


class HubSpotRateLimitError(HubSpotAPIError):
    """429 after all retries were used."""


class HubSpotServerError(HubSpotAPIError):
    """5xx after all retries were used."""


class HubSpotBadRequestError(HubSpotAPIError):
    """400: invalid parameters (for example an unknown property)."""


class RateLimiter:
    """Thread-safe sliding window limiter: at most ``max_requests`` per ``window_seconds``."""

    def __init__(self, max_requests: int = 150, window_seconds: float = 10.0):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._calls: Deque[float] = deque()
        self._lock = threading.Lock()

    def acquire(self) -> float:
        """Block until a request may be sent. Returns the seconds waited."""
        waited = 0.0
        while True:
            with self._lock:
                now = time.monotonic()
                while self._calls and now - self._calls[0] >= self.window_seconds:
                    self._calls.popleft()
                if len(self._calls) < self.max_requests:
                    self._calls.append(now)
                    return waited
                sleep_for = self.window_seconds - (now - self._calls[0])
            sleep_for = max(sleep_for, 0.01)
            time.sleep(sleep_for)
            waited += sleep_for


class HubSpotAPIService:
    """Small client for the HubSpot CRM v3 deals endpoint."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        timeout: Optional[int] = None,
        max_retries: Optional[int] = None,
        backoff_factor: Optional[float] = None,
        rate_limit_requests: Optional[int] = None,
        rate_limit_window: Optional[float] = None,
        session: Optional[requests.Session] = None,
    ):
        self.base_url = (base_url or os.environ.get("HUBSPOT_API_BASE_URL",
                                                    "https://api.hubapi.com")).rstrip("/")
        self.timeout = int(timeout or os.environ.get("HUBSPOT_API_TIMEOUT", 30))
        self.max_retries = int(max_retries if max_retries is not None
                               else os.environ.get("HUBSPOT_MAX_RETRIES", 5))
        self.backoff_factor = float(backoff_factor if backoff_factor is not None
                                    else os.environ.get("HUBSPOT_BACKOFF_FACTOR", 1.0))
        self.rate_limiter = RateLimiter(
            max_requests=int(rate_limit_requests
                             or os.environ.get("HUBSPOT_RATE_LIMIT_REQUESTS", 150)),
            window_seconds=float(rate_limit_window
                                 or os.environ.get("HUBSPOT_RATE_LIMIT_WINDOW_SECONDS", 10)),
        )
        self.session = session or requests.Session()
        self.logger = get_logger(__name__)

    # ------------------------------------------------------------------ #
    # HTTP plumbing
    # ------------------------------------------------------------------ #
    @staticmethod
    def _headers(access_token: str) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    @staticmethod
    def _error_message(response: requests.Response) -> (str, Optional[str]):
        try:
            body = response.json()
            return body.get("message") or response.text[:300], body.get("correlationId")
        except ValueError:
            return response.text[:300], None

    def _raise_for_status(self, response: requests.Response) -> None:
        status = response.status_code
        if status < 400:
            return
        message, correlation_id = self._error_message(response)
        error_cls = {
            400: HubSpotBadRequestError,
            401: HubSpotAuthError,
            403: HubSpotPermissionError,
            404: HubSpotNotFoundError,
            429: HubSpotRateLimitError,
        }.get(status, HubSpotServerError if status >= 500 else HubSpotAPIError)
        raise error_cls(f"HubSpot API error {status}: {message}", status, correlation_id)

    def _retry_delay(self, attempt: int, response: Optional[requests.Response]) -> float:
        if response is not None:
            retry_after = response.headers.get("Retry-After")
            if retry_after:
                try:
                    return max(float(retry_after), 0.0)
                except ValueError:
                    pass
        return self.backoff_factor * (2 ** attempt)

    def _request(self, method: str, path: str, access_token: str,
                 params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if not access_token:
            raise HubSpotAuthError("No HubSpot access token provided", 401)

        url = f"{self.base_url}{path}"
        last_response: Optional[requests.Response] = None

        for attempt in range(self.max_retries + 1):
            waited = self.rate_limiter.acquire()
            if waited:
                self.logger.info("Client-side rate limit reached, waited before request",
                                 extra={"operation": "hubspot_request", "waited_seconds": round(waited, 2)})
            try:
                response = self.session.request(
                    method, url, headers=self._headers(access_token),
                    params=params, timeout=self.timeout,
                )
            except (requests.ConnectionError, requests.Timeout) as exc:
                if attempt >= self.max_retries:
                    raise HubSpotAPIError(f"Network error calling HubSpot: {exc}") from exc
                delay = self._retry_delay(attempt, None)
                self.logger.warning("Network error, retrying",
                                    extra={"operation": "hubspot_request", "attempt": attempt + 1,
                                           "delay_seconds": delay, "error": str(exc)})
                time.sleep(delay)
                continue

            last_response = response
            if response.status_code == 429 or response.status_code >= 500:
                if attempt >= self.max_retries:
                    break
                delay = self._retry_delay(attempt, response)
                self.logger.warning("Retryable HubSpot response",
                                    extra={"operation": "hubspot_request",
                                           "status_code": response.status_code,
                                           "attempt": attempt + 1, "delay_seconds": delay})
                time.sleep(delay)
                continue

            self._raise_for_status(response)
            self.logger.debug("HubSpot request succeeded",
                              extra={"operation": "hubspot_request", "path": path,
                                     "status_code": response.status_code})
            return response.json()

        # Retries exhausted
        assert last_response is not None
        self._raise_for_status(last_response)
        raise HubSpotAPIError("HubSpot request failed after retries")  # pragma: no cover

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    def validate_credentials(self, access_token: str) -> Dict[str, Any]:
        """Check that the token works and has the deals read scope.

        Makes one cheap request (limit=1). Returns a dict with ``valid`` and a message;
        raises nothing for auth problems so callers can fail the scan cleanly.
        """
        try:
            self._request("GET", DEALS_ENDPOINT, access_token, params={"limit": 1})
            return {"valid": True, "message": "Token is valid and can read deals"}
        except HubSpotAuthError as exc:
            return {"valid": False, "message": "Invalid or expired access token",
                    "status_code": exc.status_code}
        except HubSpotPermissionError as exc:
            return {"valid": False,
                    "message": "Token is missing the crm.objects.deals.read scope",
                    "status_code": exc.status_code}

    def get_deals(
        self,
        access_token: str,
        limit: int = MAX_PAGE_SIZE,
        after: Optional[str] = None,
        properties: Optional[List[str]] = None,
        archived: bool = False,
    ) -> Dict[str, Any]:
        """Fetch one page of deals.

        Returns the raw HubSpot response: ``{"results": [...], "paging": {"next": {"after": "..."}}}``.
        """
        params: Dict[str, Any] = {
            "limit": max(1, min(int(limit), MAX_PAGE_SIZE)),
            "properties": ",".join(properties or DEFAULT_DEAL_PROPERTIES),
            "archived": str(bool(archived)).lower(),
        }
        if after:
            params["after"] = after
        return self._request("GET", DEALS_ENDPOINT, access_token, params=params)

    def iter_deal_pages(
        self,
        access_token: str,
        limit: int = MAX_PAGE_SIZE,
        after: Optional[str] = None,
        properties: Optional[List[str]] = None,
        archived: bool = False,
    ) -> Iterator[Dict[str, Any]]:
        """Yield pages until HubSpot stops returning a ``paging.next.after`` cursor."""
        cursor = after
        while True:
            page = self.get_deals(access_token, limit=limit, after=cursor,
                                  properties=properties, archived=archived)
            yield page
            cursor = next_cursor(page)
            if not cursor:
                return


def next_cursor(page: Dict[str, Any]) -> Optional[str]:
    """Extract ``paging.next.after`` from a HubSpot list response."""
    return ((page or {}).get("paging") or {}).get("next", {}).get("after")
