# HubSpot Deals ETL: Integration with the HubSpot CRM v3 API

This document describes how `hubspot_deals` talks to HubSpot: which endpoint it calls, how it authenticates, how it pages through results, how it handles rate limits and errors, and which deal properties it extracts.

Code: [`services/hubspot_api_service.py`](../services/hubspot_api_service.py) (HTTP client) and [`services/data_source.py`](../services/data_source.py) (DLT resource).

## Overview

| Item | Value |
|---|---|
| API | HubSpot CRM API v3, Objects: Deals |
| Base URL | `https://api.hubapi.com` (setting `HUBSPOT_API_BASE_URL`) |
| Endpoint used | `GET /crm/v3/objects/deals` |
| Auth | Private app access token, `Authorization: Bearer <token>` |
| Required scope | `crm.objects.deals.read` |
| Pagination | Cursor based (`after`), up to 100 deals per request |
| Client rate limit | 150 requests per 10 seconds (sliding window) |

### Required endpoint

`GET /crm/v3/objects/deals` returns every deal with the properties asked for. That single endpoint is enough to extract all deal data, so the service uses only that endpoint.

### Optional endpoints (not used, possible extensions)

| Endpoint | Use |
|---|---|
| `GET /crm/v3/objects/deals/{dealId}` | Re-read a single deal |
| `POST /crm/v3/objects/deals/search` | Server-side filtering (for example by `hs_lastmodifieddate` for incremental loads) |
| `GET /crm/v3/properties/deals` | Discover every deal property, including custom ones |
| `GET /crm/v3/pipelines/deals` | Map stage IDs (`closedwon`) to labels ("Closed Won") |
| `GET /crm/v4/objects/deals/{dealId}/associations/{toObjectType}` | Linked contacts and companies |

## Authentication

HubSpot private apps use a static access token (it starts with `pat-`). The token is sent as a Bearer header on every request:

```http
GET /crm/v3/objects/deals?limit=100 HTTP/1.1
Host: api.hubapi.com
Authorization: Bearer pat-na1-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
Accept: application/json
```

How the service treats the token:

- It is **not** read from environment variables or files. Each scan request carries it in `config.auth.accessToken`, so different tenants can use different HubSpot accounts.
- It is encrypted (Fernet, key derived from `CONFIG_PASSWORD`) before it is stored with the job, and is shown as `[redacted]` in every API response.
- It is never written to logs.
- Before a scan starts, the service checks it with one cheap request (`limit=1`). A 401 fails the scan with "Invalid or expired access token". A 403 fails it with "Token is missing the crm.objects.deals.read scope".

### Creating the token

1. In a HubSpot developer test account, go to **Settings → Integrations → Private Apps**.
2. Click **Create a private app**, and name it `DLT Deals Extractor`.
3. On **Scopes**, tick `crm.objects.deals.read`.
4. Create the app and copy the access token.

## The deals endpoint

### Request

`GET https://api.hubapi.com/crm/v3/objects/deals`

| Query parameter | Type | Default | Description |
|---|---|---|---|
| `limit` | integer | 10 | Deals per page, maximum 100. The service sends `HUBSPOT_PAGE_SIZE` (default 100) or the scan's `filters.pageSize`. |
| `after` | string | (none) | Cursor from the previous page's `paging.next.after`. Leave it out for the first page. |
| `properties` | comma separated list | a few defaults | Deal properties to return. The service always asks for the list below, plus any `filters.properties` from the scan request. |
| `archived` | boolean | false | Return archived deals instead of active ones. Set from `filters.includeArchived`. |
| `propertiesWithHistory` | list | (none) | Not used. |
| `associations` | list | (none) | Not used. |

Example:

```bash
curl -s "https://api.hubapi.com/crm/v3/objects/deals?limit=2&properties=dealname,amount,dealstage,closedate" \
  -H "Authorization: Bearer $HUBSPOT_ACCESS_TOKEN"
```

### Response

```json
{
  "results": [
    {
      "id": "18341234567",
      "properties": {
        "amount": "5000",
        "closedate": "2026-01-15T00:00:00Z",
        "createdate": "2025-12-13T10:00:00.000Z",
        "dealname": "Qualified - Acme Corp",
        "dealstage": "qualifiedtobuy",
        "description": "Acme wants a starter plan",
        "hs_lastmodifieddate": "2025-12-13T11:00:00.000Z",
        "hs_object_id": "18341234567",
        "pipeline": "default"
      },
      "createdAt": "2025-12-13T10:00:00.000Z",
      "updatedAt": "2025-12-13T11:00:00.000Z",
      "archived": false
    }
  ],
  "paging": {
    "next": {
      "after": "18341234568",
      "link": "https://api.hubapi.com/crm/v3/objects/deals?after=18341234568"
    }
  }
}
```

Every property value comes back as a **string** (amounts, dates and booleans included). The service converts them; see "Data transformation" below. When `paging` is missing, the last page has been reached.

## Deal properties extracted

The service requests these properties on every call (`DEFAULT_DEAL_PROPERTIES`):

| HubSpot property | Description | Stored as |
|---|---|---|
| `dealname` | Deal name | text |
| `amount` | Deal value | numeric(18,2) |
| `dealstage` | Stage ID, for example `qualifiedtobuy`, `presentationscheduled`, `closedwon`, `closedlost` | text |
| `pipeline` | Pipeline ID (`default` for the sales pipeline) | text |
| `closedate` | Expected or actual close date | timestamptz |
| `createdate` | When the deal was created | timestamptz |
| `hs_lastmodifieddate` | Last modification | timestamptz |
| `dealtype` | `newbusiness` or `existingbusiness` | text |
| `description` | Free text description | text |
| `hubspot_owner_id` | Owner user ID | text |
| `hs_object_id` | Same as the record ID | kept in `properties` |
| `hs_priority` | `low`, `medium`, `high` | text |
| `hs_deal_stage_probability` | Win probability of the stage (0 to 1) | numeric(5,4) |
| `hs_forecast_amount` | Amount × probability | numeric(18,2) |
| `hs_is_closed` | Deal is in a closed stage | boolean |
| `hs_is_closed_won` | Deal is closed won | boolean |
| `amount_in_home_currency` | Amount converted to the portal currency | numeric(18,2) |
| `deal_currency_code` | Currency, for example `USD` | text |
| `days_to_close` | Days between create and close date | bigint |
| `num_associated_contacts` | Number of linked contacts | bigint |

Record-level fields: `id` (deal ID, primary key), `createdAt`, `updatedAt`, `archived`, `archivedAt`.

Every property that HubSpot returns, including custom properties asked for through `filters.properties`, is also kept in its raw form in the `properties` JSONB column. Nothing is lost when a property has no column of its own.

Default deal stages in the sales pipeline: `appointmentscheduled`, `qualifiedtobuy`, `presentationscheduled`, `decisionmakerboughtin`, `contractsent`, `closedwon`, `closedlost`.

## Pagination

HubSpot uses cursor pagination. The extraction loop:

1. Calls the endpoint with no `after`.
2. Yields every deal on the page to DLT.
3. Reads `paging.next.after`. If it is there, the loop calls again with `after=<cursor>`. If not, extraction is finished.

The current cursor is the resume point. It is saved in a checkpoint every `CHECKPOINT_INTERVAL_PAGES` pages (default 10, or the scan's `filters.checkpointInterval`), on pause, on cancel and on error. A resumed scan starts from the saved cursor instead of page 1.

## Rate limits

HubSpot's limits for private apps depend on the subscription. The standard burst limit is **100 to 190 requests per 10 seconds** per app, with a daily cap of 250,000 to 1,000,000. Responses include `X-HubSpot-RateLimit-*` headers.

How the service stays within them:

| Measure | Detail |
|---|---|
| Client-side limiter | Sliding window, at most `HUBSPOT_RATE_LIMIT_REQUESTS` (150) per `HUBSPOT_RATE_LIMIT_WINDOW_SECONDS` (10). Waits are logged. |
| Large pages | 100 deals per request, so 10,000 deals take 100 requests. |
| 429 handling | Waits for `Retry-After` seconds if the header is sent, otherwise exponential backoff (1 s, 2 s, 4 s ...), up to `HUBSPOT_MAX_RETRIES` (5) retries. |

## Error handling

| HTTP status | Meaning | Service behaviour |
|---|---|---|
| 200 | OK | Process the page |
| 400 | Bad request, for example an unknown property | `HubSpotBadRequestError`, scan fails, no retry |
| 401 | Token missing, wrong or revoked | `HubSpotAuthError`, scan fails during credential validation, no retry |
| 403 | Token lacks `crm.objects.deals.read` | `HubSpotPermissionError`, scan fails, no retry |
| 404 | Endpoint or object not found | `HubSpotNotFoundError`, no retry |
| 429 | Rate limit | Retry after `Retry-After` or backoff, then `HubSpotRateLimitError` |
| 5xx | HubSpot problem | Retry with backoff, then `HubSpotServerError` |
| Network error or timeout | Connection reset, DNS, timeout (`HUBSPOT_API_TIMEOUT`, 30 s) | Retry with backoff, then `HubSpotAPIError` |

HubSpot error bodies look like this; the service keeps `message` and `correlationId` on the exception:

```json
{
  "status": "error",
  "message": "Authentication credentials not found.",
  "correlationId": "7f2c1c2a-1b61-4c0b-a3a2-0e7b1f5a8d10",
  "category": "INVALID_AUTHENTICATION"
}
```

When a page fails after all retries, the service saves a `main_data_error` checkpoint with the cursor of the failed page, marks the job `failed`, and stores the error in `errorMessage`.

## Data transformation

`transform_deal()` turns each HubSpot record into one typed row:

| Input | Conversion |
|---|---|
| ISO dates (`2026-01-15T00:00:00.000Z`) or epoch milliseconds | timezone-aware `datetime` (UTC) |
| Amounts (`"5000"`, `"1,250.50"`) | `Decimal` |
| `"true"` / `"false"` | `bool` |
| Integers as strings | `int` |
| Empty strings | `NULL` |

Each row also gets extraction metadata: `_extracted_at`, `_scan_id`, `_tenant_id` (the request's `organizationId`), `_page_number` and `_source_service`. See [database-schema.md](database-schema.md).

## Data extraction flow

```
POST /api/scan/start
  -> job row created (status pending), token encrypted
  -> worker thread: validate token (GET deals?limit=1)
  -> status running
  -> DLT pipeline "hubspot_deals_extraction", dataset hubspot_deals_<tenant>
       loop: check cancel/pause -> GET deals page -> transform -> yield rows
             checkpoint every N pages
  -> DLT normalises and merges rows into <dataset>.hubspot_deals (primary key id)
  -> indexes ensured, job marked completed with recordsExtracted
```
