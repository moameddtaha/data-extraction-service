"""
DLT source for HubSpot deals.

One DLT resource, ``hubspot_deals``, that:
- reads deals page by page with HubSpot's ``after`` cursor
- converts HubSpot's string values to proper types (dates, amounts, booleans)
- adds extraction metadata (_extracted_at, _scan_id, _tenant_id, ...)
- saves a checkpoint every N pages so a paused or interrupted scan can resume
- checks for cancel and pause requests between pages
"""

import os
import time
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, Iterator, List, Optional

import dlt
from dateutil import parser as date_parser

from loki_logger import get_logger
from .hubspot_api_service import (
    DEFAULT_DEAL_PROPERTIES,
    MAX_PAGE_SIZE,
    HubSpotAPIService,
    next_cursor,
)

SOURCE_SERVICE = "hubspot_deals"
RESOURCE_NAME = "hubspot_deals"

# Column hints so Postgres gets real types instead of text everywhere.
DEAL_COLUMNS: Dict[str, Dict[str, Any]] = {
    "id": {"data_type": "text", "nullable": False, "primary_key": True},
    "dealname": {"data_type": "text"},
    "amount": {"data_type": "decimal", "precision": 18, "scale": 2},
    "dealstage": {"data_type": "text"},
    "pipeline": {"data_type": "text"},
    "closedate": {"data_type": "timestamp"},
    "createdate": {"data_type": "timestamp"},
    "hs_lastmodifieddate": {"data_type": "timestamp"},
    "dealtype": {"data_type": "text"},
    "description": {"data_type": "text"},
    "hubspot_owner_id": {"data_type": "text"},
    "hs_priority": {"data_type": "text"},
    "deal_currency_code": {"data_type": "text"},
    "hs_deal_stage_probability": {"data_type": "decimal", "precision": 5, "scale": 4},
    "hs_forecast_amount": {"data_type": "decimal", "precision": 18, "scale": 2},
    "amount_in_home_currency": {"data_type": "decimal", "precision": 18, "scale": 2},
    "days_to_close": {"data_type": "bigint"},
    "num_associated_contacts": {"data_type": "bigint"},
    "hs_is_closed": {"data_type": "bool"},
    "hs_is_closed_won": {"data_type": "bool"},
    "archived": {"data_type": "bool"},
    "created_at": {"data_type": "timestamp"},
    "updated_at": {"data_type": "timestamp"},
    "archived_at": {"data_type": "timestamp"},
    "properties": {"data_type": "json"},
    "_extracted_at": {"data_type": "timestamp", "nullable": False},
    "_scan_id": {"data_type": "text", "nullable": False},
    "_tenant_id": {"data_type": "text", "nullable": False},
    "_page_number": {"data_type": "bigint"},
    "_source_service": {"data_type": "text"},
}

TEXT_PROPERTIES = [
    "dealname", "dealstage", "pipeline", "dealtype", "description",
    "hubspot_owner_id", "hs_priority", "deal_currency_code",
]
DATETIME_PROPERTIES = ["closedate", "createdate", "hs_lastmodifieddate"]
DECIMAL_PROPERTIES = [
    "amount", "hs_deal_stage_probability", "hs_forecast_amount", "amount_in_home_currency",
]
INT_PROPERTIES = ["days_to_close", "num_associated_contacts"]
BOOL_PROPERTIES = ["hs_is_closed", "hs_is_closed_won"]


# ---------------------------------------------------------------------- #
# Type conversion helpers (HubSpot returns every property as a string)
# ---------------------------------------------------------------------- #
def to_datetime(value: Any) -> Optional[datetime]:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).strip()
    if text.isdigit():  # epoch milliseconds
        return datetime.fromtimestamp(int(text) / 1000, tz=timezone.utc)
    try:
        parsed = date_parser.isoparse(text)
    except (ValueError, OverflowError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def to_decimal(value: Any) -> Optional[Decimal]:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None


def to_int(value: Any) -> Optional[int]:
    dec = to_decimal(value)
    return int(dec) if dec is not None else None


def to_bool(value: Any) -> Optional[bool]:
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "1", "yes")


def transform_deal(
    record: Dict[str, Any],
    scan_id: str,
    tenant_id: str,
    page_number: int,
    extracted_at: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Flatten one HubSpot deal into a typed row for the ``hubspot_deals`` table."""
    props = dict(record.get("properties") or {})
    row: Dict[str, Any] = {"id": str(record.get("id") or props.get("hs_object_id"))}

    for name in TEXT_PROPERTIES:
        value = props.get(name)
        row[name] = value if value not in ("",) else None
    for name in DATETIME_PROPERTIES:
        row[name] = to_datetime(props.get(name))
    for name in DECIMAL_PROPERTIES:
        row[name] = to_decimal(props.get(name))
    for name in INT_PROPERTIES:
        row[name] = to_int(props.get(name))
    for name in BOOL_PROPERTIES:
        row[name] = to_bool(props.get(name))

    row["archived"] = bool(record.get("archived", False))
    row["created_at"] = to_datetime(record.get("createdAt"))
    row["updated_at"] = to_datetime(record.get("updatedAt"))
    row["archived_at"] = to_datetime(record.get("archivedAt"))
    # Keep every raw property (including custom ones) as JSONB.
    row["properties"] = props

    row["_extracted_at"] = extracted_at or datetime.now(timezone.utc)
    row["_scan_id"] = scan_id
    row["_tenant_id"] = tenant_id
    row["_page_number"] = page_number
    row["_source_service"] = SOURCE_SERVICE
    return row


def _in_date_range(row: Dict[str, Any], date_range: Optional[Dict[str, Any]]) -> bool:
    """Client-side createdate filter for the optional ``filters.dateRange``."""
    if not date_range:
        return True
    created = row.get("createdate")
    if created is None:
        return True
    created_day: date = created.date()
    start = date_range.get("startDate")
    end = date_range.get("endDate")
    if start and created_day < date.fromisoformat(start):
        return False
    if end and created_day > date.fromisoformat(end):
        return False
    return True


def _int_setting(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(number, high))


# ---------------------------------------------------------------------- #
# DLT source
# ---------------------------------------------------------------------- #
def create_data_source(
    job_config: Dict[str, Any],
    auth_config: Dict[str, Any],
    filters: Dict[str, Any],
    checkpoint_callback: Optional[Callable] = None,
    check_cancel_callback: Optional[Callable] = None,
    check_pause_callback: Optional[Callable] = None,
    resume_from: Optional[Dict[str, Any]] = None,
    api_service: Optional[HubSpotAPIService] = None,
):
    """Create the DLT resource list for a HubSpot deals scan."""
    logger = get_logger(__name__)
    api_service = api_service or HubSpotAPIService()

    access_token = (auth_config or {}).get("accessToken")
    if not access_token:
        raise ValueError("No access token found in auth configuration")

    tenant_id = job_config.get("organizationId")
    if not tenant_id:
        raise ValueError("No organization ID found in job configuration")

    filters = filters or {}
    job_id = filters.get("scan_id") or job_config.get("scanId", "unknown")

    page_size = _int_setting(
        filters.get("pageSize", os.environ.get("HUBSPOT_PAGE_SIZE", MAX_PAGE_SIZE)),
        MAX_PAGE_SIZE, 1, MAX_PAGE_SIZE,
    )
    checkpoint_interval = _int_setting(
        filters.get("checkpointInterval", os.environ.get("CHECKPOINT_INTERVAL_PAGES", 10)),
        10, 1, 1000,
    )
    # Testing aid only: slows extraction so pause/resume can be demonstrated on 5 deals.
    page_delay = float(_int_setting(filters.get("pageDelaySeconds", 0), 0, 0, 10))
    max_pages = _int_setting(os.environ.get("HUBSPOT_MAX_PAGES", 10000), 10000, 1, 1_000_000)

    requested = filters.get("properties") or []
    properties: List[str] = list(dict.fromkeys(DEFAULT_DEAL_PROPERTIES + list(requested)))
    archived = bool(filters.get("includeArchived", False))
    date_range = filters.get("dateRange")

    logger.info(
        "Starting HubSpot deals extraction",
        extra={
            "operation": "data_extraction",
            "job_id": job_id,
            "tenant_id": tenant_id,
            "page_size": page_size,
            "checkpoint_interval": checkpoint_interval,
            "include_archived": archived,
            "resuming": bool(resume_from),
        },
    )

    def save_checkpoint(phase: str, cursor: Optional[str], page_number: int,
                        records: int, data: Dict[str, Any]) -> None:
        if not checkpoint_callback:
            return
        try:
            checkpoint_callback(job_id, {
                "phase": phase,
                "records_processed": records,
                "cursor": cursor,
                "page_number": page_number,
                "batch_size": page_size,
                "checkpoint_data": {"service": SOURCE_SERVICE, **data},
            })
        except Exception as exc:  # checkpoint failure must not kill the extraction
            logger.warning("Failed to save checkpoint",
                           extra={"job_id": job_id, "phase": phase, "error": str(exc)})

    @dlt.resource(
        name=RESOURCE_NAME,
        table_name=RESOURCE_NAME,
        write_disposition="merge",
        primary_key="id",
        columns=DEAL_COLUMNS,
    )
    def hubspot_deals() -> Iterator[Dict[str, Any]]:
        if resume_from:
            after = resume_from.get("cursor")
            page_count = int(resume_from.get("page_number") or 0)
            total_records = int(resume_from.get("records_processed") or 0)
            logger.info("Resuming deals extraction from checkpoint",
                        extra={"operation": "data_extraction", "job_id": job_id,
                               "page_number": page_count + 1, "total_processed": total_records})
        else:
            after, page_count, total_records = None, 0, 0

        while page_count < max_pages:
            # Cancel / pause checks happen before every page.
            if check_cancel_callback and check_cancel_callback(job_id):
                logger.info("Extraction cancelled", extra={"job_id": job_id,
                                                           "page_number": page_count + 1})
                save_checkpoint("main_data_cancelled", after, page_count, total_records,
                                {"cancellation_reason": "user_requested"})
                return
            if check_pause_callback and check_pause_callback(job_id):
                logger.info("Extraction paused", extra={"job_id": job_id,
                                                        "page_number": page_count + 1})
                save_checkpoint("main_data_paused", after, page_count, total_records,
                                {"pause_reason": "user_requested",
                                 "paused_at": datetime.now(timezone.utc).isoformat()})
                return

            try:
                page = api_service.get_deals(access_token, limit=page_size, after=after,
                                             properties=properties, archived=archived)
            except Exception as exc:
                logger.error("Error fetching deals page",
                             extra={"job_id": job_id, "page_number": page_count + 1,
                                    "error": str(exc)})
                save_checkpoint("main_data_error", after, page_count, total_records,
                                {"error": str(exc), "error_type": type(exc).__name__,
                                 "recovery_cursor": after})
                raise

            extracted_at = datetime.now(timezone.utc)
            page_rows = 0
            for record in page.get("results") or []:
                row = transform_deal(record, job_id, str(tenant_id), page_count + 1,
                                     extracted_at)
                if not _in_date_range(row, date_range):
                    continue
                yield row
                page_rows += 1

            total_records += page_rows
            page_count += 1
            after = next_cursor(page)

            logger.debug("Deals page processed",
                         extra={"job_id": job_id, "page_number": page_count,
                                "page_records": page_rows, "total_records": total_records})

            if not after:
                save_checkpoint("main_data_completed", None, page_count, total_records,
                                {"completion_status": "success", "total_pages": page_count})
                logger.info("Deals extraction completed",
                            extra={"job_id": job_id, "total_records": total_records,
                                   "total_pages": page_count})
                return

            if page_count % checkpoint_interval == 0:
                save_checkpoint("main_data", after, page_count, total_records,
                                {"pages_processed": page_count,
                                 "last_page_records": page_rows})

            if page_delay:
                time.sleep(page_delay)

        logger.warning("Reached HUBSPOT_MAX_PAGES safety limit",
                       extra={"job_id": job_id, "max_pages": max_pages})
        save_checkpoint("main_data", after, page_count, total_records,
                        {"stopped_reason": "max_pages_reached"})

    return [hubspot_deals]
