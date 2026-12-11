# Bellhaven ↔ CRM reconciliation

Keeps the CRM's facility → parent-company links in sync with Bellhaven Senior
Living's public community roster, with a human approving every write.

> The website tells us who Bellhaven operates today; the CRM holds our commercial
> and billing history. The pipeline reconciles the two, but never treats a
> missing website listing or a fuzzy name match as permission to overwrite that
> history.

**Demo video:** https://drive.google.com/file/d/1cEF3-TM7bjM6T7RjC8ZU7xAlJQey_ci7/view?usp=sharing

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # put your sandbox token in .env

python -m bellhaven.pipeline    # scrape + match + queue proposals (read-only on CRM)
python app.py                   # review UI at http://127.0.0.1:5050
                                # (macOS: or double-click start_review_app.command)
python -m pytest -q             # offline tests (no network, no CRM writes)
```

## How it fits together

```
 website ──scraper──┐
                    ├─► matcher ──► proposals ──► SQLite (data/sync.db) ──► review app ──approve──► executor ──► CRM API
 CRM API (read) ────┘     │                                   ▲                         reject ──► recorded, nothing written
                          └── findings (evidence)             └── daily re-run: decided + unchanged ⇒ skipped
```

| File | Role |
|---|---|
| `bellhaven/scraper.py` | Walks every directory page **and** the homepage (new communities can be featured there before the directory lists them). Parses name, address, care offerings, administrator, phone. |
| `bellhaven/normalize.py` | Address normalisation (Road→rd, Northwest→nw, Pk→pike, unit stripping), ZIP-typo tolerance, brand-noise-free name similarity, care-type mapping. |
| `bellhaven/matcher.py` | Findings → proposals. Address is the identity key; name, administrator-contact and phone are supporting evidence. Applies the billing SOP. |
| `bellhaven/store.py` | Runs, proposals, decisions. Key + fingerprint idempotency. |
| `bellhaven/executor.py` | The only code that writes to the CRM. Re-reads the record first and refuses stale proposals. |
| `bellhaven/pipeline.py` | Daily entrypoint, with a safety valve if the scrape comes back suspiciously small. |
| `app.py` | Flask review UI: evidence, side-by-side website vs CRM, SOP box, approve / reject, bulk actions, "run now". |
| `.github/workflows/daily-sync.yml`, `deploy/crontab.txt` | Schedule options. |

## Proposal types

| Kind | When | CRM write on approval |
|---|---|---|
| `update_fields` | Same facility, name / street / ZIP / care type out of date | PATCH changed fields |
| `reparent` | Facility on Bellhaven site, CRM parent is someone else, and NOT (revenue > 0 AND AR > 0) | PATCH `parent_id` |
| `chow_split` | Same, but revenue > 0 AND AR > 0 | POST new account under Bellhaven, then PATCH only `chow_current_account` on the old one |
| `mark_duplicate` | Several accounts at one address; loser has no billing history | PATCH `duplicate_of_account` + `status=Inactive` |
| `create_account` | On website, no CRM account at that address | POST account under Bellhaven |
| `flag_needs_review` | Under Bellhaven but not on website; duplicate that has billing history | PATCH `status=Needs Review` + note |
| `review_only` | Ambiguous: similar name at a different address, or several accounts at one address with different care types | **Nothing.** Shows candidates + conflicts; reviewer marks it reviewed or dismisses it |

Every write also appends a dated, tagged line to the account `note` (audit trail).

See [WRITEUP.md](WRITEUP.md) for the matching approach and decisions.
