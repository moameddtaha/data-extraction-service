"""Unit tests for the deals DLT resource: typing, metadata, checkpoints, pause/resume."""

from datetime import datetime, timezone
from decimal import Decimal

from services.data_source import create_data_source, to_bool, to_datetime, to_decimal, transform_deal

DEALS = [
    {"id": str(i), "archived": False, "createdAt": "2025-12-13T10:00:00.000Z",
     "updatedAt": "2025-12-13T11:00:00Z",
     "properties": {"dealname": f"Deal {i}", "amount": str(amount), "dealstage": stage,
                    "closedate": "2026-01-15T00:00:00.000Z",
                    "createdate": "2025-12-13T10:00:00.000Z", "hs_is_closed_won": "false"}}
    for i, (amount, stage) in enumerate(
        [(5000, "qualifiedtobuy"), (25000, "presentationscheduled"), (50000, "closedwon"),
         (75000, "closedlost"), (100000, "qualifiedtobuy")], start=1)
]


class FakeAPI:
    def __init__(self, deals=DEALS):
        self.deals = deals
        self.calls = []

    def get_deals(self, access_token, limit=100, after=None, properties=None, archived=False):
        self.calls.append(after)
        start = int(after or 0)
        page = {"results": self.deals[start:start + limit]}
        if start + limit < len(self.deals):
            page["paging"] = {"next": {"after": str(start + limit)}}
        return page


def run(api, filters=None, resume_from=None, pause_after_pages=None):
    checkpoints = []
    pages_seen = {"n": 0}

    def on_checkpoint(job_id, data):
        checkpoints.append(data)

    def should_pause(job_id):
        return pause_after_pages is not None and len(api.calls) >= pause_after_pages

    resources = create_data_source(
        job_config={"organizationId": "tenant-1", "scanId": "scan-1"},
        auth_config={"accessToken": "tok-1234567890"},
        filters={"scan_id": "scan-1", **(filters or {})},
        checkpoint_callback=on_checkpoint,
        check_cancel_callback=lambda job_id: False,
        check_pause_callback=should_pause,
        resume_from=resume_from,
        api_service=api,
    )
    rows = list(resources[0])
    pages_seen["n"] = len(api.calls)
    return rows, checkpoints


def test_extracts_all_five_deals_with_types_and_metadata():
    rows, checkpoints = run(FakeAPI(), {"pageSize": 2, "checkpointInterval": 1})
    assert [r["id"] for r in rows] == ["1", "2", "3", "4", "5"]
    assert sum(r["amount"] for r in rows) == Decimal("255000")
    first = rows[0]
    assert isinstance(first["closedate"], datetime) and first["closedate"].tzinfo
    assert first["hs_is_closed_won"] is False
    assert first["_tenant_id"] == "tenant-1" and first["_scan_id"] == "scan-1"
    assert first["_source_service"] == "hubspot_deals"
    assert checkpoints[-1]["phase"] == "main_data_completed"
    assert checkpoints[-1]["records_processed"] == 5


def test_checkpoint_every_n_pages():
    _, checkpoints = run(FakeAPI(), {"pageSize": 1, "checkpointInterval": 2})
    periodic = [c for c in checkpoints if c["phase"] == "main_data"]
    assert [c["page_number"] for c in periodic] == [2, 4]
    assert periodic[0]["cursor"] == "2"


def test_pause_then_resume_from_checkpoint_gets_every_deal_once():
    api = FakeAPI()
    first_rows, checkpoints = run(api, {"pageSize": 1, "checkpointInterval": 1},
                                  pause_after_pages=2)
    pause = checkpoints[-1]
    assert pause["phase"] == "main_data_paused"
    assert [r["id"] for r in first_rows] == ["1", "2"]

    resume_from = {"cursor": pause["cursor"], "page_number": pause["page_number"],
                   "records_processed": pause["records_processed"]}
    api2 = FakeAPI()
    rest, checkpoints2 = run(api2, {"pageSize": 1}, resume_from=resume_from)
    assert api2.calls[0] == "2"
    assert [r["id"] for r in rest] == ["3", "4", "5"]
    assert checkpoints2[-1]["records_processed"] == 5


def test_date_range_filter_on_createdate():
    rows, _ = run(FakeAPI(), {"dateRange": {"startDate": "2026-01-01"}})
    assert rows == []


def test_converters():
    assert to_decimal("1,250.50") == Decimal("1250.50")
    assert to_decimal("") is None
    assert to_bool("true") is True and to_bool("false") is False and to_bool(None) is None
    assert to_datetime("1735689600000") == datetime(2025, 1, 1, tzinfo=timezone.utc)
    assert to_datetime("2025-01-01") == datetime(2025, 1, 1, tzinfo=timezone.utc)
    assert to_datetime("not a date") is None


def test_transform_keeps_raw_properties():
    row = transform_deal(DEALS[0], "scan-1", "tenant-1", 1)
    assert row["properties"]["dealname"] == "Deal 1"
    assert row["amount"] == Decimal("5000")
