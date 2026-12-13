"""
Tiny stand-in for the HubSpot CRM v3 deals endpoint, for local dry runs without a
real HubSpot account. Serves the same 5 deals the assignment asks you to create.

Run inside the service container:
    docker compose exec -d hubspot_deals_service_dev python tests/mock_hubspot_server.py
then point the service at it with HUBSPOT_API_BASE_URL=http://localhost:8999.

Any Bearer token that starts with "mock-" is accepted; anything else gets a 401.
Set MOCK_RATE_LIMIT_ONCE=1 to answer the first deals request with a 429.
"""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PORT = int(os.environ.get("MOCK_HUBSPOT_PORT", 8999))

DEALS = [
    {"id": "1001", "dealname": "Qualified - Acme Corp", "amount": "5000",
     "dealstage": "qualifiedtobuy", "closedate": "2026-01-15T00:00:00.000Z",
     "description": "Acme wants a starter plan"},
    {"id": "1002", "dealname": "Presentation - Globex", "amount": "25000",
     "dealstage": "presentationscheduled", "closedate": "2026-02-15T00:00:00.000Z",
     "description": "Demo booked with Globex leadership"},
    {"id": "1003", "dealname": "Closed Won - Initech", "amount": "50000",
     "dealstage": "closedwon", "closedate": "2025-11-30T00:00:00.000Z",
     "description": "Annual contract signed"},
    {"id": "1004", "dealname": "Closed Lost - Umbrella", "amount": "75000",
     "dealstage": "closedlost", "closedate": "2025-12-01T00:00:00.000Z",
     "description": "Lost to a competitor on price"},
    {"id": "1005", "dealname": "Qualified - Stark Industries", "amount": "100000",
     "dealstage": "qualifiedtobuy", "closedate": "2026-03-31T00:00:00.000Z",
     "description": "Enterprise rollout, large opportunity"},
]

_state = {"rate_limited": False}


def deal_payload(deal):
    props = {
        "dealname": deal["dealname"],
        "amount": deal["amount"],
        "dealstage": deal["dealstage"],
        "pipeline": "default",
        "closedate": deal["closedate"],
        "createdate": "2025-12-13T10:00:00.000Z",
        "hs_lastmodifieddate": "2025-12-13T11:00:00.000Z",
        "description": deal["description"],
        "hs_object_id": deal["id"],
        "hs_is_closed": "true" if deal["dealstage"].startswith("closed") else "false",
        "hs_is_closed_won": "true" if deal["dealstage"] == "closedwon" else "false",
    }
    return {
        "id": deal["id"],
        "properties": props,
        "createdAt": "2025-12-13T10:00:00.000Z",
        "updatedAt": "2025-12-13T11:00:00.000Z",
        "archived": False,
    }


class Handler(BaseHTTPRequestHandler):
    def _send(self, status, body, headers=None):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        url = urlparse(self.path)
        if url.path != "/crm/v3/objects/deals":
            return self._send(404, {"status": "error", "message": "Not found"})

        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer mock-"):
            return self._send(401, {"status": "error", "category": "INVALID_AUTHENTICATION",
                                    "message": "Authentication credentials not found.",
                                    "correlationId": "mock-correlation-id"})

        if os.environ.get("MOCK_RATE_LIMIT_ONCE") == "1" and not _state["rate_limited"]:
            _state["rate_limited"] = True
            return self._send(429, {"status": "error", "category": "RATE_LIMITS",
                                    "message": "You have reached your secondly limit."},
                              {"Retry-After": "1"})

        query = parse_qs(url.query)
        limit = max(1, min(int(query.get("limit", ["100"])[0]), 100))
        start = int(query.get("after", ["0"])[0] or 0)
        page = DEALS[start:start + limit]
        body = {"results": [deal_payload(d) for d in page]}
        if start + limit < len(DEALS):
            body["paging"] = {"next": {"after": str(start + limit),
                                       "link": f"?after={start + limit}"}}
        return self._send(200, body)

    def log_message(self, fmt, *args):
        print("mock-hubspot", fmt % args, flush=True)


if __name__ == "__main__":
    print(f"Mock HubSpot listening on :{PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
