"""Deterministic offline provider for local development and demos.

Tokens:
* ``invalid`` or anything starting with ``invalid`` -> rejected (401 on start)
* ``fail`` -> the job fails mid-extraction (simulates provider downtime)
* anything else -> ``MOCK_PROVIDER_RECORD_COUNT`` generated contacts
"""

from __future__ import annotations

from collections.abc import Iterator

from django.conf import settings

from .base import BaseProvider, InvalidTokenError, ProviderUnavailableError, Record


class MockProvider(BaseProvider):
    name = "mock"

    def __init__(self, token: str, on_retry=None) -> None:
        super().__init__(token)
        self.total = int(settings.EXTRACTION["MOCK_PROVIDER_RECORD_COUNT"])
        self.page_size = int(settings.EXTRACTION["PAGE_SIZE"])

    def validate_token(self) -> None:
        if self.token.lower().startswith("invalid"):
            raise InvalidTokenError("The provider rejected the API token (unauthorized).")

    def iter_pages(self) -> Iterator[list[Record]]:
        self.validate_token()
        for start in range(0, self.total, self.page_size):
            if self.token == "fail" and start > 0:
                raise ProviderUnavailableError("Simulated provider outage.")
            stop = min(start + self.page_size, self.total)
            yield [
                Record(
                    id_from_service=str(100000 + i),
                    email=f"user{i}@example.com",
                    first_name=f"First{i}",
                    last_name=f"Last{i}",
                )
                for i in range(start, stop)
            ]
