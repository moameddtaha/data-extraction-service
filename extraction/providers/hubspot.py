"""HubSpot CRM contacts provider (Private App access token or OAuth token)."""

from __future__ import annotations

from collections.abc import Iterator

from django.conf import settings

from .base import BaseProvider, ProviderError, Record
from .http import ResilientClient

CONTACT_PROPERTIES = "email,firstname,lastname"
HUBSPOT_MAX_PAGE_SIZE = 100


class HubSpotProvider(BaseProvider):
    name = "hubspot"

    def __init__(self, token: str, on_retry=None) -> None:
        super().__init__(token)
        config = settings.EXTRACTION
        self.base_url = config["HUBSPOT_API_BASE_URL"].rstrip("/")
        self.page_size = min(int(config["PAGE_SIZE"]), HUBSPOT_MAX_PAGE_SIZE)
        self.client = ResilientClient(
            token=token,
            timeout=config["REQUEST_TIMEOUT"],
            max_retries=config["MAX_RETRIES"],
            backoff_seconds=config["BACKOFF_SECONDS"],
            on_retry=on_retry,
        )

    @property
    def contacts_url(self) -> str:
        return f"{self.base_url}/crm/v3/objects/contacts"

    def validate_token(self) -> None:
        self.client.get_json(self.contacts_url, params={"limit": 1, "archived": "false"})

    def iter_pages(self) -> Iterator[list[Record]]:
        after: str | None = None
        while True:
            params = {
                "limit": self.page_size,
                "properties": CONTACT_PROPERTIES,
                "archived": "false",
            }
            if after:
                params["after"] = after
            payload = self.client.get_json(self.contacts_url, params=params)

            results = payload.get("results")
            if not isinstance(results, list):
                raise ProviderError("Provider response is missing the 'results' list.")
            yield [self._to_record(item) for item in results if isinstance(item, dict)]

            after = ((payload.get("paging") or {}).get("next") or {}).get("after")
            if not after:
                return

    @staticmethod
    def _to_record(item: dict) -> Record:
        props = item.get("properties") or {}
        return Record(
            id_from_service=str(item.get("id", "")),
            email=(props.get("email") or "").strip(),
            first_name=(props.get("firstname") or "").strip(),
            last_name=(props.get("lastname") or "").strip(),
        )
