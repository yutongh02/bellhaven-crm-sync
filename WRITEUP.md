# Writeup

## Principle

The website is Bellhaven's **current operating roster**; the CRM is our
**commercial and billing history**. The system reconciles the two without ever
treating a website absence or a fuzzy name match as permission to overwrite
history. Every proposal carries its source evidence, the exact fields it would
change, the reviewer's decision, and the run it came from.

## Matching approach

1. **Scrape** all 35 communities. The directory says "34 communities"; the 35th
   (Bellhaven Meadows of Findlay, newly opened) is only featured on the homepage,
   so the scraper also harvests homepage links.
2. **Identity = physical address**, not name. Facilities are renamed and rebranded
   constantly; buildings don't move. A CRM account matches a location when the
   house number agrees, the normalised street is ≥ 0.85 similar (Road/Rd,
   Northwest/NW, Pike/Pk…), and the ZIP is equal — or, within the same city, off by
   one digit / one transposition (caught Portsmouth `45626` → `45662`). A PO-box
   billing address falls back to same city + ZIP + strong name match (Ashtabula).
3. **Evidence tiers, not one fuzzy score.**
   * *Strong* (confidence high): normalised street + ZIP + city identical.
   * *Needs review* (medium): same house number and street, but ZIP / city /
     street-spelling conflicts, or a PO-box billing address. Every conflict is
     listed in red on the card.
   * *Not a match*: similar name, different address → a `review_only` item that
     shows the candidate and proposes **no** write.
   * Several accounts at one address are treated as duplicates only if their care
     types agree; different care types could be separate licensed communities on
     one campus, so that becomes `review_only` too.
4. **Supporting evidence** shown to the reviewer: brand-noise-free name similarity,
   whether the website's administrator is a CRM contact on that account, phone
   match, and the About page ("welcomed Harborview Care Group in 2025… communities
   joining us from Cedar Trail in 2026"), which explains the wrong-parent cluster.
5. **Findings → proposals** (two layers). One finding can yield several proposals,
   e.g. Kettering: one survivor rename + re-parent, two mark-duplicates.

## Decisions on the hard cases

| Case | Decision | Why |
|---|---|---|
| **Marietta, Tiffin** — Cedar Trail parent, revenue > 0 **and** AR > 0 | CHOW: old account untouched, new account under Bellhaven, `chow_current_account` on old | Billing SOP. The SOP is re-checked on live data at apply time. |
| **Lima** — Harborview, revenue $47k, AR $0 | Re-parent directly | SOP requires *both*; AR is 0. |
| **Zanesville, Kettering** — Cedar Trail / Harborview, no billing | Re-parent + rename | No billing history. |
| **Findlay** — no parent at all | Re-parent (SOP checked: AR 0) | Treat "no parent → Bellhaven" with the same rule. |
| **Kettering** (3 accounts), **Monroe** (3), **Erie**, **Port Clinton**, **Owosso** | Keep one survivor; others `duplicate_of_account` + Inactive | Survivor rule: billing history > already under correct parent > Active > name match > completeness. A loser *with* billing history would get Needs Review instead (none here). |
| Riverbend Manor → Bellhaven of Chagrin Falls, Chesterton Senior Commons, Sunny Acres → Bellhaven Willow Creek | Rename | Same address; administrator on website is a contact on the CRM account. |
| **Amberly Manor** (Hudson, OH) | Create new | A same-named Amberly Manor exists in Colorado Springs under Juniper Point — different facility, explicitly *not* linked. |
| **Bellhaven at Union Square** | Create new (medium confidence) + a review-only item showing "Union Square Senior Living" (Juniper Point, 240 Market St) | Same city, similar name, different address → not a match; no write to the Juniper Point account unless a human finds a reason. |
| **Alliance, Coldwater, Sandusky** — under Bellhaven, not on website | Needs Review + note, **not** Inactive | Absence from a marketing site isn't proof of sale/closure; Sandusky also has open AR. |
| Maplewood Senior Care Center (Stonebridge) | Untouched | Same city/ZIP as Bellhaven of Maplewood but a different street address. |

## Safety & re-runs

* **Nothing writes without approval.** The pipeline only reads the CRM; the
  executor is called only from the review app.
* **Idempotent:** each proposal has a *key* (what it's about) and a *fingerprint*
  (the substance of the change). Approved/rejected + same fingerprint ⇒ skipped on
  every later run; a material source change ⇒ re-opened, with the old decision kept
  in history. Pending items no longer produced ⇒ closed as obsolete.
* **Already-resolved records are history, not candidates:** accounts with
  `chow_current_account` or `duplicate_of_account` set are excluded from matching,
  so tomorrow's run doesn't "re-discover" the CHOW original as a duplicate.
  Tested: apply every proposal to an in-memory CRM, re-run → zero proposals.
* **Re-opened items explain themselves:** the card shows the previous decision and
  exactly which proposed values changed since.
* **Half-finished writes are resumable:** a CHOW records each step (create
  successor → link old account). If step 2 fails, the reviewer sees that the
  successor exists, and a retry reuses it instead of creating a second account
  (tested with a simulated network failure).
* **Stale-write guard:** before applying, the executor re-reads the account and
  refuses if the "before" values changed since the proposal was generated.
* **Safety valve:** if the scrape returns < 80% of the last run's locations, the run
  aborts instead of proposing a wave of "not on website" flags.
* **Audit trail:** every write appends `[date bellhaven-sync] reason` to `note`.

## How I used AI tools

I used Claude and ChatGPT as thought partners to break down the CRM reconciliation problem before building the system. It helped me identify edge cases such as renamed facilities, duplicate accounts, incorrect parent links, and locations missing from either source. I then checked those suggestions against the exercise requirements and turned the CHOW billing exception into an explicit decision rule. I made the final decisions about what evidence should support a match and when a case should be left for human review.

Claude also wrote most of the code from my specifications. I verified it in two ways. First, I ran offline tests on a snapshot of the real data, including an end-to-end test that applies every proposal and confirms that a re-run produces nothing new. Second, I read each proposal's evidence in the review app before approving it.

## Result

After review: 31 proposals approved and written back, 1 rejected (the Union Square near-match).
Every one of the 35 website communities now maps to exactly one active CRM account under
Bellhaven Senior Living. Marietta and Tiffin were handled as CHOW (original accounts kept under
Cedar Trail with their billing history, linked to new Bellhaven accounts); 7 duplicates are
Inactive and point to their survivor; Alliance, Coldwater and Sandusky are Needs Review.
Re-running the pipeline afterwards produces zero proposals.

## What I'd build next

* Move contacts with merged duplicates / CHOW (re-point active contacts to the
  surviving or successor account), as a separate reviewed proposal.
* Phone and administrator sync as low-priority proposals (currently evidence only).
* Generalise beyond Bellhaven: a config of operator sites + per-site scrapers,
  and an ownership-change feed (state licensing / CMS CHOW data) as a second source
  of truth, so "not on website" can be confirmed or dismissed automatically.
* Postgres + auth for multi-reviewer use; Slack digest of new proposals each morning.
