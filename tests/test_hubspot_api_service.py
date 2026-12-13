"""Unit tests for the HubSpot deals API client (no network)."""

import pytest
import requests

from services.hubspot_api_service import (
    DEFAULT_DEAL_PROPERTIES,
    HubSpotAPIService,
    HubSpotAuthError,
    HubSpotPermissionError,
    HubSpotRateLimitError,
    RateLimiter,
    next_cursor,
)


class FakeResponse:
    def __init__(self, status, body=None, headers=None):
        self.status_code = status
        self._body = body if body is not None else {}
        self.headers = headers or {}
        self.text = str(self._body)

    def json(self):
        return self._body


class FakeSession:
    """Returns queued responses and records each request."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, headers=None, params=None, timeout=None):
        self.calls.append({"method": method, "url": url, "headers": headers, "params": params})
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def make_service(responses):
    session = FakeSession(responses)
    service = HubSpotAPIService(base_url="https://api.example.test", max_retries=2,
                                backoff_factor=0, session=session)
    return service, session


def test_get_deals_sends_auth_header_and_params():
    service, session = make_service([FakeResponse(200, {"results": []})])
    service.get_deals("pat-test-token", limit=500, after="abc", archived=True)

    call = session.calls[0]
    assert call["url"] == "https://api.example.test/crm/v3/objects/deals"
    assert call["headers"]["Authorization"] == "Bearer pat-test-token"
    assert call["params"]["limit"] == 100  # capped at the HubSpot maximum
    assert call["params"]["after"] == "abc"
    assert call["params"]["archived"] == "true"
    assert call["params"]["properties"] == ",".join(DEFAULT_DEAL_PROPERTIES)


def test_iter_deal_pages_follows_cursor_until_done():
    pages = [
        FakeResponse(200, {"results": [{"id": "1"}], "paging": {"next": {"after": "1"}}}),
        FakeResponse(200, {"results": [{"id": "2"}], "paging": {"next": {"after": "2"}}}),
        FakeResponse(200, {"results": [{"id": "3"}]}),
    ]
    service, session = make_service(pages)
    ids = [r["id"] for page in service.iter_deal_pages("tok-1234567890") for r in page["results"]]
    assert ids == ["1", "2", "3"]
    assert [c["params"].get("after") for c in session.calls] == [None, "1", "2"]


def test_retries_on_429_then_succeeds():
    service, session = make_service([
        FakeResponse(429, {"message": "slow down"}, {"Retry-After": "0"}),
        FakeResponse(200, {"results": [{"id": "1"}]}),
    ])
    assert service.get_deals("tok-1234567890")["results"][0]["id"] == "1"
    assert len(session.calls) == 2


def test_retries_on_server_error_and_network_error():
    service, session = make_service([
        FakeResponse(503, {"message": "unavailable"}),
        requests.ConnectionError("boom"),
        FakeResponse(200, {"results": []}),
    ])
    assert service.get_deals("tok-1234567890") == {"results": []}
    assert len(session.calls) == 3


def test_rate_limit_error_after_retries_exhausted():
    service, _ = make_service([FakeResponse(429, {}, {"Retry-After": "0"})] * 3)
    with pytest.raises(HubSpotRateLimitError):
        service.get_deals("tok-1234567890")


@pytest.mark.parametrize("status,error", [(401, HubSpotAuthError), (403, HubSpotPermissionError)])
def test_auth_errors_are_not_retried(status, error):
    service, session = make_service([FakeResponse(status, {"message": "nope"})])
    with pytest.raises(error):
        service.get_deals("tok-1234567890")
    assert len(session.calls) == 1


def test_validate_credentials():
    service, _ = make_service([FakeResponse(200, {"results": []})])
    assert service.validate_credentials("tok-1234567890")["valid"] is True

    service, _ = make_service([FakeResponse(401, {"message": "bad"})])
    result = service.validate_credentials("tok-1234567890")
    assert result["valid"] is False and "Invalid" in result["message"]

    service, _ = make_service([FakeResponse(403, {"message": "scope"})])
    assert "crm.objects.deals.read" in service.validate_credentials("tok-1234567890")["message"]


def test_rate_limiter_blocks_when_window_full():
    limiter = RateLimiter(max_requests=2, window_seconds=0.2)
    assert limiter.acquire() == 0
    assert limiter.acquire() == 0
    assert limiter.acquire() > 0  # third call had to wait for the window


def test_next_cursor():
    assert next_cursor({"paging": {"next": {"after": "42"}}}) == "42"
    assert next_cursor({"results": []}) is None
