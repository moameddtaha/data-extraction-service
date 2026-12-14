# HubSpot test deals

The five test deals below were created on 14 Dec 2026 in the HubSpot developer
account (portal 248365729, "Sales Pipeline") so the extraction can be checked
against known data. A real run should return exactly these five records.

| # | Deal name | Stage (dealstage) | Amount | Close date | HubSpot deal ID |
|---|-----------|-------------------|-------:|------------|-----------------|
| 1 | Acme Corp - Starter Plan | Qualified To Buy (`qualifiedtobuy`) | 5,000 | 2027-01-31 | 381053628098 |
| 2 | Globex - Growth Plan | Presentation Scheduled (`presentationscheduled`) | 25,000 | 2027-02-15 | 381061698245 |
| 3 | Initech - Enterprise Licence | Closed Won (`closedwon`) | 50,000 | 2026-12-10 | 381053628100 |
| 4 | Umbrella - Annual Renewal | Closed Lost (`closedlost`) | 75,000 | 2026-12-10 | 381053628106 |
| 5 | Stark Industries - Platform Deal | Qualified To Buy (`qualifiedtobuy`) | 100,000 | 2027-03-31 | 381053628108 |

Total amount: 255,000 across 5 deals (2 open in Qualified To Buy, 1 in
Presentation Scheduled, 1 Closed Won, 1 Closed Lost).

## What to check after a real run

- `SUMMARY.md` reports 5 records extracted.
- Every ID above appears in the extracted `deals` table.
- `dealname`, `dealstage`, `amount` and `closedate` match this table.
- No log or result file contains the service key (search the files for the start of your key; it should find nothing).

The HubSpot UI form has no description field, so the deals carry no
description. Close times may differ by a few minutes from midnight UTC because
of how the HubSpot form stores dates.
