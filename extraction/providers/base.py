"""Provider interface.

A provider knows how to talk to one third-party service. The rest of the service
only depends on this interface, so adding a new source means adding one class and
registering it in ``settings.EXTRACTION["PROVIDERS"]``.
"""

from __future__ import annotations

import abc
from collections.abc import Iterator
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Record:
    id_from_service: str
    email: str = ""
    first_name: str = ""
    last_name: str = ""


class ProviderError(Exception):
    """The provider failed in a way that should fail the job."""


class InvalidTokenError(ProviderError):
    """The provider rejected the API token (401/403)."""


class RateLimitError(ProviderError):
    """The provider kept rate limiting us after all retries."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class ProviderUnavailableError(ProviderError):
    """The provider is unreachable or returned server errors after all retries."""


class BaseProvider(abc.ABC):
    """Base class for third-party data providers."""

    name: str = ""

    def __init__(self, token: str) -> None:
        self.token = token

    @abc.abstractmethod
    def validate_token(self) -> None:
        """Make a cheap call to confirm the token works.

        Raises ``InvalidTokenError`` if the provider rejects it.
        """

    @abc.abstractmethod
    def iter_pages(self) -> Iterator[list[Record]]:
        """Yield pages of records until the source is exhausted."""
