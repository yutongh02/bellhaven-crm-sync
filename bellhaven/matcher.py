"""Match website locations to CRM accounts and turn the result into proposals.

Two layers, kept separate on purpose:
  * Finding  — "which CRM account(s) is this location, and how sure are we?"
  * Proposal — "what exact CRM change should a reviewer approve?"
One finding can produce several proposals (e.g. a duplicate cluster produces a
survivor update plus one mark-duplicate per losing copy).

Guiding rule: the website is the current operating roster; the CRM holds
commercial and billing history. Neither a website absence nor a fuzzy name
match is ever treated as permission to overwrite history.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

from . import config
from .normalize import (
    care_types, clean, is_po_box, name_similarity, names_equivalent, norm_phone,
    norm_state, norm_street, norm_zip, street_similarity, zip_close,
)

STREET_MIN = 0.85       # street-name similarity once house numbers agree
POSSIBLE_NAME_MIN = 0.6  # name similarity for an unlinked "possible match" hint


# ----------------------------------------------------------------- helpers
def is_parent_account(a: dict) -> bool:
    return "(parent account)" in a["name"].lower()


def has_billing_history(a: dict) -> bool:
    return (a.get("lifetime_revenue") or 0) > 0


def has_open_ar(a: dict) -> bool:
    return (a.get("outstanding_ar") or 0) > 0


def needs_chow(a: dict) -> bool:
    """SOP: revenue history AND outstanding AR > 0 -> preserve old account."""
    return has_billing_history(a) and has_open_ar(a)


def fingerprint(obj) -> str:
    return hashlib.sha1(json.dumps(obj, sort_keys=True).encode()).hexdigest()[:16]


def money(a: dict) -> str:
    return f"revenue ${a.get('lifetime_revenue') or 0:,.0f} / AR ${a.get('outstanding_ar') or 0:,.0f}"


@dataclass
class Proposal:
    # update_fields | reparent | chow_split | mark_duplicate | create_account |
    # flag_needs_review | review_only (no CRM write: evidence for a human only)
    kind: str
    target: str               # account_id, or location slug for creates
    title: str
    category: str             # finding category, for grouping in the UI
    changes: dict = field(default_factory=dict)   # {field: [before, after]} for PATCHes
    create: dict = field(default_factory=dict)    # fields for POST (create / chow)
    note: str = ""            # text appended to the account note on apply
    evidence: list = field(default_factory=list)
    conflicts: list = field(default_factory=list)  # what does NOT agree — shown in red
    candidates: list = field(default_factory=list) # for review_only: accounts to look at
    website: dict | None = None
    account: dict | None = None
    sop: dict | None = None
    confidence: str = "high"

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.target}"

    @property
    def fp(self) -> str:
        # Only the substance of the change: not the note wording, not dates.
        # review_only items have no change, so their substance is the candidate set.
        return fingerprint({"changes": self.changes, "create": self.create,
                            "candidates": sorted(c["account_id"] for c in self.candidates)})

    def to_dict(self) -> dict:
        d = self.__dict__.copy()
        d.update(key=self.key, fingerprint=self.fp)
        return d


# ----------------------------------------------------------------- matching
def address_match(loc: dict, acc: dict) -> tuple[str | None, list[str], list[str]]:
    """Return (strength, evidence, conflicts).
    strength: exact  = normalised street + ZIP identical      -> strong match
              fuzzy  = same house number & street, but ZIP/street spelling conflicts -> needs review
              po_box = CRM has a PO box; city/ZIP/name agree   -> needs review
    """
    ev, conflicts = [], []
    lnum, lst = norm_street(loc["street"])
    anum, ast = norm_street(acc.get("billing_street", ""))
    lzip, azip = norm_zip(loc["zip"]), norm_zip(acc.get("billing_zip", ""))
    same_city = clean(loc["city"]).lower() == clean(acc.get("billing_city")).lower()
    same_state = norm_state(loc["state"]) == norm_state(acc.get("billing_state", ""))

    if lnum and lnum == anum and same_state:
        ssim = street_similarity(lst, ast)
        if ssim >= STREET_MIN and (lzip == azip or (same_city and zip_close(lzip, azip))):
            ev.append(f"house number {lnum} matches; street '{lst}' vs '{ast}' similarity {ssim}")
            if ssim < 1.0:
                conflicts.append(f"Street name differs after normalisation: '{ast}' (CRM) vs '{lst}' (website)")
            if lzip == azip:
                ev.append(f"ZIP {lzip} matches")
            else:
                conflicts.append(f"ZIP conflict: CRM {azip} vs website {lzip} — looks like a digit typo (same city, house number & street)")
            if not same_city:
                conflicts.append(f"City conflict: CRM {acc.get('billing_city')} vs website {loc['city']}")
            exact = ssim == 1.0 and lzip == azip and same_city
            return ("exact" if exact else "fuzzy"), ev, conflicts
    if is_po_box(acc.get("billing_street", "")) and same_city and same_state and lzip == azip:
        nsim = name_similarity(loc["name"], acc["name"])
        if nsim >= 0.8:
            ev.append(f"Same city/ZIP and name similarity {nsim}")
            conflicts.append(f"CRM billing address is a PO box ('{acc['billing_street']}') — no street address to compare")
            return "po_box", ev, conflicts
    return None, ev, conflicts


def strength_confidence(strength: str) -> str:
    return "high" if strength == "exact" else "medium"


def about_evidence(about_text: str, parent_name: str) -> str | None:
    """Find the About-page sentence that mentions the CRM's current (old) parent."""
    if not about_text or not parent_name:
        return None
    core = " ".join(parent_name.replace("(Parent Account)", "").split()[:2]).lower()
    for sent in re.split(r"(?<=[.!?])\s+", about_text):
        if core and core in sent.lower():
            return f"Bellhaven About page: “{sent.strip()}”"
    return None


def build(locations: list[dict], accounts: list[dict], contacts: list[dict], about_text: str = "") -> dict:
    """Return {"findings": [...], "proposals": [Proposal], "parent": {...}}."""
    by_id = {a["account_id"]: a for a in accounts}
    parents = [a for a in accounts if is_parent_account(a)
               and a["name"].lower().startswith(config.PARENT_NAME.lower())]
    if len(parents) != 1:
        raise RuntimeError(f"Expected exactly one '{config.PARENT_NAME}' parent, found {len(parents)}")
    bh = parents[0]
    BH = bh["account_id"]

    contacts_by_acc: dict[str, list[dict]] = {}
    for c in contacts:
        contacts_by_acc.setdefault(c["account_id"], []).append(c)

    # Accounts already resolved by an earlier run (or by a human) are history,
    # not candidates: a CHOW'd original points at its successor, and a merged
    # duplicate points at its survivor. Matching them again would re-propose.
    def retired(a):
        return bool(a.get("chow_current_account") or a.get("duplicate_of_account"))

    facilities = [a for a in accounts if not is_parent_account(a)]
    candidates = [a for a in facilities if not retired(a)]

    findings, proposals = [], []
    claimed: set[str] = set()

    for loc in sorted(locations, key=lambda l: l["name"]):
        web_care = care_types(loc["care_offerings"])
        website = {
            "name": loc["name"], "street": loc["street"], "city": loc["city"],
            "state": loc["state"], "zip": loc["zip"], "care": ", ".join(loc["care_offerings"]),
            "administrator": loc["administrator"], "phone": loc["phone"],
            "url": loc["source_url"], "found_on": loc["found_on"],
        }
        matches = []
        for a in candidates:
            strength, ev, conflicts = address_match(loc, a)
            if not strength:
                continue
            if a.get("care_type") and web_care and a["care_type"] in web_care:
                ev.append(f"care type '{a['care_type']}' consistent with website offerings")
            elif a.get("care_type") and web_care:
                conflicts.append(f"Care type conflict: CRM '{a['care_type']}' vs website {', '.join(loc['care_offerings'])}")
            nsim = name_similarity(loc["name"], a["name"])
            ev = list(ev) + [f"name similarity {nsim} ('{loc['name']}' vs '{a['name']}')"]
            admins = [c for c in contacts_by_acc.get(a["account_id"], [])
                      if clean(c["name"]).lower() == clean(loc["administrator"]).lower()]
            if admins:
                ev.append(f"website administrator {loc['administrator']} is a CRM contact on this account ({admins[0]['title']})")
            if loc["phone"] and norm_phone(loc["phone"]) == norm_phone(a.get("phone")):
                ev.append("phone number matches")
            matches.append({"acc": a, "strength": strength, "name_sim": nsim, "evidence": ev,
                            "conflicts": conflicts})

        if not matches:
            # ---------------- location with no CRM account
            hints = []
            for a in facilities:
                nsim = name_similarity(loc["name"], a["name"])
                same_city = clean(a.get("billing_city")).lower() == loc["city"].lower()
                if names_equivalent(a["name"], loc["name"]) and not same_city:
                    hints.append((a, f"Same name but different facility: {a['name']} in {a['billing_city']}, {a['billing_state']} ({a.get('parent_name') or 'no parent'}) — NOT linked"))
                elif same_city and nsim >= POSSIBLE_NAME_MIN:
                    hints.append((a, f"Possible related account in same city: {a['name']} at {a['billing_street']} ({a.get('parent_name') or 'no parent'}), name similarity {nsim} — address differs, so not auto-linked"))
            fid = f"loc:{loc['slug']}"
            findings.append({"id": fid, "category": "new_location", "location": loc["slug"],
                             "accounts": [h[0]["account_id"] for h in hints],
                             "summary": f"{loc['name']} ({loc['city']}, {loc['state']}) is on the website but has no CRM account"})
            ev = [f"No CRM account at {loc['street']}, {loc['city']} {loc['zip']} (address-based search over {len(candidates)} active facility accounts)",
                  f"Listed on website ({loc['found_on']})"] + [h[1] for h in hints]
            create = {
                "name": loc["name"], "parent_id": BH, "billing_street": loc["street"],
                "billing_city": loc["city"], "billing_state": loc["state"], "billing_zip": loc["zip"],
                "care_type": web_care[0] if web_care else "", "phone": loc["phone"], "status": "Active",
            }
            proposals.append(Proposal(
                kind="create_account", target=loc["slug"], category="new_location",
                title=f"Create account: {loc['name']}", create=create, website=website,
                note=f"Created from Bellhaven website listing {loc['source_url']}",
                evidence=ev, confidence="medium" if hints else "high"))
            near = [(a, msg) for a, msg in hints if not names_equivalent(a["name"], loc["name"])]
            if near:
                # Similar name, different address: NOT a match. Show the candidate
                # to a human; propose no CRM write.
                proposals.append(Proposal(
                    kind="review_only", target=f"near:{loc['slug']}", category="ambiguous",
                    title=f"Check by hand: is {', '.join(a['name'] for a, _ in near)} related to {loc['name']}?",
                    website=website, account=near[0][0],
                    candidates=[{k: a.get(k) for k in ("account_id", "name", "parent_name", "billing_street",
                                                       "billing_city", "billing_zip", "care_type", "status")} for a, _ in near],
                    evidence=[m for _, m in near] + ["Name similarity alone is not enough to link accounts — no write is proposed"],
                    conflicts=[f"Address differs: CRM {a['billing_street']} vs website {loc['street']}" for a, _ in near],
                    confidence="low"))
            continue

        # ---------------- several accounts at this address with DIFFERENT care
        # types may be separate licensed communities on one campus (e.g. an AL
        # building and a SNF). Don't guess: show candidates, propose no write.
        cares = {m["acc"].get("care_type") for m in matches if m["acc"].get("care_type")}
        if len(matches) > 1 and len(cares) > 1:
            claimed.update(m["acc"]["account_id"] for m in matches)
            proposals.append(Proposal(
                kind="review_only", target=f"campus:{loc['slug']}", category="ambiguous",
                title=f"Check by hand: {len(matches)} accounts at {loc['street']}, {loc['city']} with different care types",
                website=website,
                candidates=[{k: m["acc"].get(k) for k in ("account_id", "name", "parent_name", "billing_street",
                                                          "billing_city", "billing_zip", "care_type", "status",
                                                          "lifetime_revenue", "outstanding_ar")} for m in matches],
                evidence=[e for m in matches for e in m["evidence"][:1]],
                conflicts=[f"Care types differ at one address: {', '.join(sorted(cares))} — could be duplicates OR separate communities on one campus"],
                confidence="low"))
            findings.append({"id": f"loc:{loc['slug']}", "category": "ambiguous", "location": loc["slug"],
                             "accounts": [m["acc"]["account_id"] for m in matches],
                             "summary": f"{loc['name']}: multiple accounts with different care types"})
            continue

        # ---------------- one or more accounts at this address
        # Survivor: keep billing history first, then the account already under
        # the right parent, then Active, then best name match, then most complete.
        def rank(m):
            a = m["acc"]
            filled = sum(bool(a.get(k)) for k in ("phone", "care_type", "billing_zip", "billing_street"))
            return (has_billing_history(a) or has_open_ar(a), a.get("parent_id") == BH,
                    a.get("status") == "Active", m["name_sim"], filled, a["account_id"])
        matches.sort(key=rank, reverse=True)
        surv, losers = matches[0], matches[1:]
        a = surv["acc"]
        claimed.update(m["acc"]["account_id"] for m in matches)
        acct_view = lambda x: {k: x.get(k) for k in (
            "account_id", "name", "parent_id", "parent_name", "billing_street", "billing_city",
            "billing_state", "billing_zip", "care_type", "status", "phone",
            "lifetime_revenue", "outstanding_ar", "note")}

        cats = []
        surv_ev = surv["evidence"] + [f"match strength: {surv['strength']}"]
        if losers:
            surv_ev.append(f"Chosen as surviving record among {len(matches)} accounts at this address "
                           f"(rule: billing history > correct parent > Active > name match > completeness)")

        # duplicates
        for m in losers:
            x = m["acc"]
            cats.append("duplicate")
            if has_billing_history(x) or has_open_ar(x):
                proposals.append(Proposal(
                    kind="flag_needs_review", target=x["account_id"], category="duplicate",
                    title=f"Possible duplicate WITH billing history: {x['name']}",
                    changes={"status": [x["status"], "Needs Review"]}, account=acct_view(x), website=website,
                    note=f"Same address as {a['name']} ({a['account_id']}) but has {money(x)}; not auto-merged — billing team to decide.",
                    evidence=m["evidence"] + [money(x)], conflicts=m["conflicts"], confidence="medium"))
            else:
                ch = {"duplicate_of_account": [x.get("duplicate_of_account") or "", a["account_id"]]}
                if x["status"] != "Inactive":
                    ch["status"] = [x["status"], "Inactive"]
                proposals.append(Proposal(
                    kind="mark_duplicate", target=x["account_id"], category="duplicate",
                    title=f"Mark duplicate: {x['name']} → {a['name']}",
                    changes=ch, account=acct_view(x), website=website,
                    note=f"Duplicate of {a['account_id']} ({a['name']}) — same facility address {loc['street']}, {loc['city']}.",
                    evidence=m["evidence"] + [f"No billing history ({money(x)}), safe to retire this copy",
                                              f"Survivor: {a['name']} ({a.get('parent_name') or 'no parent'})"],
                    conflicts=m["conflicts"], confidence=strength_confidence(m["strength"])))

        # parent / ownership
        chow = False
        if a.get("parent_id") != BH:
            cats.append("wrong_parent")
            sop = {"lifetime_revenue": a.get("lifetime_revenue") or 0,
                   "outstanding_ar": a.get("outstanding_ar") or 0,
                   "current_parent": a.get("parent_name") or "(none)"}
            about = about_evidence(about_text, a.get("parent_name") or "")
            own_ev = [f"Website lists this community under Bellhaven; CRM parent is {sop['current_parent']}"]
            if about:
                own_ev.append(about)
            elif a.get("parent_name"):
                own_ev.append("No acquisition of the old parent is mentioned on the About page — check how this community moved")
            if needs_chow(a):
                chow = True
                sop["decision"] = "Revenue history AND outstanding AR > 0 → preserve old account untouched, create new account under Bellhaven, link via chow_current_account"
                create = {
                    "name": loc["name"], "parent_id": BH, "billing_street": loc["street"],
                    "billing_city": loc["city"], "billing_state": loc["state"], "billing_zip": loc["zip"],
                    "care_type": (a["care_type"] if a.get("care_type") in web_care else (web_care[0] if web_care else a.get("care_type", ""))),
                    "phone": loc["phone"] or a.get("phone", ""), "status": "Active",
                }
                proposals.append(Proposal(
                    kind="chow_split", target=a["account_id"], category="wrong_parent",
                    title=f"Change of ownership (CHOW): {a['name']} → new account under Bellhaven",
                    create=create, changes={"chow_current_account": [a.get("chow_current_account") or "", "<new account id>"]},
                    account=acct_view(a), website=website, sop=sop,
                    note=f"Change of ownership: facility now operated by Bellhaven Senior Living (was {sop['current_parent']}). Old account preserved for billing; see successor account.",
                    evidence=surv_ev + own_ev + [money(a) + " → SOP requires CHOW, not a re-parent"],
                    conflicts=surv["conflicts"], confidence=strength_confidence(surv["strength"])))
            else:
                why = ("no revenue history" if not has_billing_history(a) else "outstanding AR is 0")
                sop["decision"] = f"{why} → re-parent existing account directly"
                proposals.append(Proposal(
                    kind="reparent", target=a["account_id"], category="wrong_parent",
                    title=f"Re-parent to Bellhaven: {a['name']} (from {sop['current_parent']})",
                    changes={"parent_id": [a.get("parent_id") or "", BH]},
                    account=acct_view(a), website=website, sop=sop,
                    note=f"Re-parented from {sop['current_parent']} to Bellhaven Senior Living (website lists community; {why}).",
                    evidence=surv_ev + own_ev + [money(a)],
                    conflicts=surv["conflicts"], confidence=strength_confidence(surv["strength"])))

        # field corrections (never on a CHOW'd original — it stays exactly as is)
        if not chow:
            ch = {}
            if not names_equivalent(a["name"], loc["name"]):
                ch["name"] = [a["name"], loc["name"]]
            lnum, lst = norm_street(loc["street"])
            anum, ast = norm_street(a.get("billing_street", ""))
            if is_po_box(a.get("billing_street", "")) or (lnum, lst) != (anum, ast):
                ch["billing_street"] = [a.get("billing_street", ""), loc["street"]]
            if clean(a.get("billing_city")).lower() != loc["city"].lower():
                ch["billing_city"] = [a.get("billing_city", ""), loc["city"]]
            if norm_state(a.get("billing_state", "")) != loc["state"]:
                ch["billing_state"] = [a.get("billing_state", ""), loc["state"]]
            if norm_zip(a.get("billing_zip", "")) != loc["zip"]:
                ch["billing_zip"] = [a.get("billing_zip", ""), loc["zip"]]
            if web_care and a.get("care_type") not in web_care:
                ch["care_type"] = [a.get("care_type", ""), web_care[0]]
            if a.get("status") != "Active":
                ch["status"] = [a.get("status"), "Active"]
            if ch:
                cats.append("outdated_fields")
                renamed = "name" in ch and name_similarity(a["name"], loc["name"]) < 0.6
                proposals.append(Proposal(
                    kind="update_fields", target=a["account_id"], category="outdated_fields",
                    title=f"Update {', '.join(ch)}: {a['name']}" + (f" → {loc['name']}" if "name" in ch else ""),
                    changes=ch, account=acct_view(a), website=website,
                    note="Fields synced to Bellhaven website: " + ", ".join(ch) + ".",
                    evidence=surv_ev + (["Rebrand: same address, different name — website name is current"] if renamed else []),
                    conflicts=surv["conflicts"], confidence=strength_confidence(surv["strength"])))

        findings.append({
            "id": f"loc:{loc['slug']}", "category": ",".join(dict.fromkeys(cats)) or "confirmed",
            "location": loc["slug"], "accounts": [m["acc"]["account_id"] for m in matches],
            "survivor": a["account_id"],
            "summary": f"{loc['name']} ↔ {a['name']}" + (f" (+{len(losers)} duplicate)" if losers else ""),
            "evidence": surv_ev,
        })

    # ---------------- Bellhaven accounts no longer on the website
    for a in candidates:
        if a["account_id"] in claimed or a.get("parent_id") != BH:
            continue
        findings.append({"id": f"acc:{a['account_id']}", "category": "not_on_website",
                         "location": None, "accounts": [a["account_id"]],
                         "summary": f"{a['name']} is under Bellhaven in CRM but not on the website"})
        if a.get("status") == "Needs Review":
            continue
        n_contacts = len(contacts_by_acc.get(a["account_id"], []))
        proposals.append(Proposal(
            kind="flag_needs_review", target=a["account_id"], category="not_on_website",
            title=f"Not on website — flag for review: {a['name']}",
            changes={"status": [a["status"], "Needs Review"]}, account=a,
            note="Not listed on Bellhaven website (directory + homepage). May have been sold, closed or renamed — verify before changing parent or status.",
            evidence=[f"No website community at {a['billing_street']}, {a['billing_city']} and no name match",
                      money(a), f"{n_contacts} contact(s) on account",
                      "Website absence alone is not proof of sale/closure → Needs Review, not Inactive"],
            confidence="medium"))

    return {"parent": bh, "findings": findings, "proposals": proposals}
