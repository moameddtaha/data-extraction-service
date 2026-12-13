# HubSpot setup checklist

These are the steps that need a HubSpot login. Nothing here is automated, and the access token must never be committed.

## 1. Developer account and test account

- [ ] Create a free developer account at https://developers.hubspot.com (Sign up / Create a developer account).
- [ ] In the developer portal, open **Test accounts** and create a test account (CRM test portal). Open that test account for the next steps.

## 2. Private app and token

- [ ] In the test account: **Settings** (gear icon) → **Integrations** → **Private Apps** → **Create a private app**.
- [ ] Basic info: name **DLT Deals Extractor**, description "Extracts deals for the DLT integration test".
- [ ] **Scopes** tab: tick **`crm.objects.deals.read`** (under CRM). Nothing else is needed.
- [ ] **Create app**, confirm, then **Show token** and copy it. It starts with `pat-`.
- [ ] Keep it in a password manager or your shell only. Do not put it in `.env`, code, screenshots or commits.

## 3. Five test deals

**CRM** → **Deals** → **Create deal**, five times. Pipeline: *Sales Pipeline*.

| # | Deal name | Stage | Amount | Close date |
|---|---|---|---|---|
| 1 | Acme Corp - Starter Plan | Qualified to Buy | 5,000 | any future date |
| 2 | Globex - Growth Plan | Presentation Scheduled | 25,000 | any future date |
| 3 | Initech - Enterprise Licence | Closed Won | 50,000 | a past or today's date |
| 4 | Umbrella - Annual Renewal | Closed Lost | 75,000 | a past or today's date |
| 5 | Stark Industries - Platform Deal | Qualified to Buy | 100,000 | any future date |

- [ ] Add a short description to each (optional, it is extracted too).
- [ ] Check the Deals list shows 5 deals.

## 4. Run the extraction and collect the results

```bash
git pull
export HUBSPOT_ACCESS_TOKEN=pat-...           # PowerShell: $env:HUBSPOT_ACCESS_TOKEN="pat-..."
python scripts/run_extraction_test.py         # Docker Desktop must be running
```

- [ ] `test-results/SUMMARY.md` shows every check as PASS and **5 deals extracted**.
- [ ] Look through `test-results/` once: the token must not appear anywhere (the script redacts it, but check).
  `grep -r "pat-" test-results/` should print nothing.
- [ ] Optional: open http://localhost:5200/docs/ and take a screenshot of Swagger into `test-results/`.
- [ ] Commit and push the results:

```bash
git add test-results
git commit -m "Add test results from the HubSpot test account"
git push
```

- [ ] `unset HUBSPOT_ACCESS_TOKEN` when done. You can revoke or rotate the token in the private app's settings after the review.
