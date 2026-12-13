"""Resilient HTTP helper shared by HTTP-based providers.

Retries transient failures (network errors, 5xx) and honours rate limits (429,
``Retry-After``) with exponential backoff, so a throttled extraction pauses and
resumes instead of failing immediately.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

import requests

from .base import InvalidTokenError, ProviderError, ProviderUnavailableError, RateLimitError

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = {500, 502, 503, 504}


class ResilientClient:
    def __init__(
        self,
        *,
        token: str,
        timeout: float,
        max_retries: int,
        backoff_seconds: float,
        on_retry: Callable[[str], None] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.session = requests.Session()
        self.session.headers.update(
            {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        )
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_seconds = backoff_seconds
        self.on_retry = on_retry
        self.sleep = sleep

    def _wait(self, attempt: int, retry_after: float | None) -> None:
        delay = retry_after if retry_after is not None else self.backoff_seconds * (2**attempt)
        self.sleep(min(delay, 60.0))

    def get_json(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        last_error = ""
        for attempt in range(self.max_retries + 1):
            try:
                response = self.session.get(url, params=params, timeout=self.timeout)
            except requests.RequestException as exc:
                last_error = f"Network error contacting provider: {exc.__class__.__name__}"
                logger.warning("%s (attempt %s)", last_error, attempt + 1)
                if attempt < self.max_retries:
                    self._notify(last_error)
                    self._wait(attempt, None)
                    continue
                raise ProviderUnavailableError(last_error) from exc

            if response.status_code in (401, 403):
                raise InvalidTokenError("The provider rejected the API token (unauthorized).")

            if response.status_code == 429:
                retry_after = _parse_retry_after(response.headers.get("Retry-After"))
                last_error = "Provider rate limit reached"
                logger.warning("%s (attempt %s)", last_error, attempt + 1)
                if attempt < self.max_retries:
                    self._notify(last_error)
                    self._wait(attempt, retry_after)
                    continue
                raise RateLimitError(
                    f"Provider rate limit still exceeded after {self.max_retries} retries.",
                    retry_after=retry_after,
                )

            if response.status_code in RETRYABLE_STATUS:
                last_error = f"Provider returned HTTP {response.status_code}"
                logger.warning("%s (attempt %s)", last_error, attempt + 1)
                if attempt < self.max_retries:
                    self._notify(last_error)
                    self._wait(attempt, None)
                    continue
                raise ProviderUnavailableError(f"{last_error} after {self.max_retries} retries.")

            if not response.ok:
                raise ProviderError(f"Provider returned unexpected HTTP {response.status_code}.")

            try:
                return response.json()
            except ValueError as exc:
                raise ProviderError("Provider returned a response that is not valid JSON.") from exc

        raise ProviderUnavailableError(last_error or "Provider request failed.")

    def _notify(self, message: str) -> None:
        if self.on_retry:
            self.on_retry(message)


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(float(value), 0.0)
    except ValueError:
        return None
