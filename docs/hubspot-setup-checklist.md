# HubSpot setup checklist

These are the steps that need a HubSpot login. The access key must never be committed.

> **Private apps vs service keys.** The assignment asks for a private app. HubSpot developer accounts created since late 2026 no longer offer private ("legacy") apps: the Legacy Apps page says they have been replaced by **service keys** and project-based apps. A service key is created with the same scope and is sent the same way (`Authorization: Bearer pat-...`), so the service works with either. This repo was tested with a service key.

## 1. Developer account

- [ ] Create a free developer account at https://developers.hubspot.com → **Create developer account**.
  New developer accounts include their own CRM, so the deals can live in this account. A separate test account (**Development → Testing**) works too but isn't required.

## 2. Access key

Service key (new accounts):

- [ ] **Development → Keys → Service Keys → Create service key**.
- [ ] Name: **DLT Deals Extractor**.
- [ ] **Add new scope** → `crm.objects.deals.read` → **Update** → **Create**.
- [ ] Copy the key (starts with `pat-`). Copy it on your own computer: a copy made in a remote or shared browser does not reach your clipboard. You can always reopen the key's page under **Service Keys** to copy it again.

Private app (older accounts that still have it): **Settings → Integrations → Private Apps → Create a private app**, name **DLT Deals Extractor**, scope `crm.objects.deals.read`, create, **Show token**, copy.

## 3. Five test deals

**CRM → Deals → Add deals**, five times. Pipeline: *Sales Pipeline*.

| # | Deal name | Stage | Amount | Close date |
|---|---|---|---|---|
| 1 | Acme Corp - Starter Plan | Qualified to Buy | 5,000 | any future date |
| 2 | Globex - Growth Plan | Presentation Scheduled | 25,000 | any future date |
| 3 | Initech - Enterprise Licence | Closed Won | 50,000 | today or earlier |
| 4 | Umbrella - Annual Renewal | Closed Lost | 75,000 | today or earlier |
| 5 | Stark Industries - Platform Deal | Qualified to Buy | 100,000 | any future date |

- [ ] The Deals list shows 5 deals.

## 4. Run the extraction on your computer

Needs Git, Docker Desktop (running) and Python 3.9+.

```bash
git clone https://github.com/moameddtaha/data-extraction-service.git   # or: git pull
cd data-extraction-service
cp .env.example .env              # Windows: copy .env.example .env
```

- [ ] Open `.env` and paste the key after `HUBSPOT_ACCESS_TOKEN=` (no quotes, no spaces). `.env` is git-ignored.
- [ ] Run:

```bash
python scripts/run_extraction_test.py
```

(Instead of `.env` you can `export HUBSPOT_ACCESS_TOKEN=pat-...`, or leave it unset and paste the key when the script asks.)

- [ ] `test-results/SUMMARY.md` shows every check as PASS and **5 deals extracted**.
- [ ] Check the key appears nowhere in the results: `git grep -n "pat-" -- test-results` after `git add`, or `grep -r "pat-" test-results/` before. Both should print nothing.
- [ ] `git status` must **not** list `.env`.
- [ ] Commit and push:

```bash
git add test-results
git commit -m "Add test results from the HubSpot account"
git push
```

- [ ] After the review you can delete or rotate the key under **Service Keys**.

## 5. Or run it on GitHub Actions (nothing on your computer)

- [ ] On GitHub, open the repo's **Settings > Secrets and variables > Actions** and add a
      **New repository secret** named `HUBSPOT_ACCESS_TOKEN` whose value is your service key.
- [ ] Open the **Actions** tab, pick **HubSpot extraction test**, press **Run workflow**
      (leave "mock" unticked) and confirm.
- [ ] When the run finishes, its summary shows the checks, and `test-results/` on `main`
      holds the new files, committed by github-actions.
