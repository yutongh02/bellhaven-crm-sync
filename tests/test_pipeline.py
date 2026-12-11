"""Offline tests. Run:  python -m pytest -q   (uses fixtures, never touches the real CRM)."""
import copy
import json
import uuid
from pathlib import Path

import pytest

from bellhaven import executor, matcher, store
from bellhaven.normalize import name_similarity, norm_street, zip_close

FIX = Path(__file__).parent / "fixtures"


def load():
    return (json.loads((FIX / "locations.json").read_text()),
            json.loads((FIX / "accounts.json").read_text()),
            json.loads((FIX / "contacts.json").read_text()))


ABOUT = (FIX / "about.txt").read_text()


class FakeCRM:
    """In-memory stand-in for the API so we can test approve -> re-run."""
    def __init__(self, accounts):
        self.acc = {a["account_id"]: copy.deepcopy(a) for a in accounts}

    def list_accounts(self):
        return [copy.deepcopy(a) for a in self.acc.values()]

    def get_account(self, i):
        return copy.deepcopy(self.acc[i])

    def patch_account(self, i, fields):
        self.acc[i].update(fields)
        if "parent_id" in fields:
            self.acc[i]["parent_name"] = self.acc.get(fields["parent_id"], {}).get("name", "")
        return self.acc[i]

    def create_account(self, fields):
        i = "NEW" + uuid.uuid4().hex[:12].upper()
        base = {k: "" for k in ("phone", "note", "chow_current_account", "duplicate_of_account", "care_type")}
        self.acc[i] = {**base, **fields, "account_id": i, "lifetime_revenue": 0, "outstanding_ar": 0,
                       "parent_name": self.acc[fields["parent_id"]]["name"], "created_by_candidate": True}
        return self.acc[i]


# ---------------------------------------------------------------- normalisation
def test_street_normalisation():
    assert norm_street("4850 Northwest Sylvania Avenue") == norm_street("4850 NW Sylvania Ave")
    assert norm_street("3313 Wilmington Pk") == norm_street("3313 Wilmington Pike")
    assert norm_street("199 Barks Road West") == norm_street("199 Barks Rd W")


def test_zip_typo():
    assert zip_close("45662", "45626")      # transposition
    assert not zip_close("45662", "44280")


def test_name_similarity_ignores_brand_noise():
    assert name_similarity("Bellhaven Rehab and Nursing of Grove City",
                           "Bellhaven Rehabilitation & Nursing of Grove City") > 0.9


# ---------------------------------------------------------------- matching
def by_kind(props):
    out = {}
    for p in props:
        out.setdefault(p.kind, []).append(p)
    return out


def test_expected_findings():
    L, A, C = load()
    props = by_kind(matcher.build(L, A, C)["proposals"])
    chow = {p.account["name"] for p in props["chow_split"]}
    assert chow == {"Bellhaven of Marietta", "Bellhaven of Tiffin"}          # revenue AND AR > 0
    reparent = {p.account["name"] for p in props["reparent"]}
    assert "Bellhaven Crossings of Lima" in reparent                           # revenue but AR = 0
    created = {p.create["name"] for p in props["create_account"]}
    assert {"Bellhaven of Batavia", "Bellhaven of Carlisle", "Amberly Manor",
            "Bellhaven Meadows of Findlay"} - created == {"Bellhaven Meadows of Findlay"}  # Findlay exists, unparented
    # same-name Amberly Manor in Colorado must NOT be linked
    am = next(p for p in props["create_account"] if p.create["name"] == "Amberly Manor")
    assert any("Colorado Springs" in e for e in am.evidence)


def test_sop_never_reparents_account_with_revenue_and_ar():
    L, A, C = load()
    for p in matcher.build(L, A, C)["proposals"]:
        if p.kind == "reparent":
            assert not (p.account["lifetime_revenue"] > 0 and p.account["outstanding_ar"] > 0)


# ---------------------------------------------------------------- end to end
def test_approve_everything_then_rerun_converges():
    """After applying every proposal, a fresh run must propose nothing:
    CHOW'd originals and merged duplicates must not be re-proposed."""
    L, A, C = load()
    crm = FakeCRM(A)
    props = matcher.build(L, crm.list_accounts(), C, ABOUT)["proposals"]
    # apply creates/chows first so later edits see the final state
    for p in sorted(props, key=lambda p: p.kind not in ("chow_split", "create_account")):
        executor.apply(p.to_dict(), crm=crm)
    again = [p for p in matcher.build(L, crm.list_accounts(), C, ABOUT)["proposals"]
             if p.kind != "review_only"]          # review-only items never write; their state lives in the store
    assert again == [], [p.title for p in again]
    # CHOW: old account untouched except pointer, still under old parent
    old = next(a for a in crm.acc.values() if a["name"] == "Bellhaven of Tiffin" and a["chow_current_account"])
    orig = next(a for a in A if a["account_id"] == old["account_id"])
    assert old["parent_id"] == orig["parent_id"] and old["note"] == orig["note"]


def test_rejected_proposal_is_not_reproposed(tmp_path):
    L, A, C = load()
    con = store.connect(tmp_path / "t.db")
    props = [p.to_dict() for p in matcher.build(L, A, C)["proposals"]]
    store.upsert_proposals(con, 1, props)
    k = props[0]["key"]
    store.decide(con, k, "rejected", "test")
    counts = store.upsert_proposals(con, 2, props)
    assert counts["n_skipped"] == 1 and store.get(con, k)["status"] == "rejected"
    # material change -> reopened
    props[0]["fingerprint"] = "changed"
    counts = store.upsert_proposals(con, 3, props)
    assert counts["n_reopened"] == 1 and store.get(con, k)["status"] == "pending"


def test_stale_proposal_refused():
    L, A, C = load()
    crm = FakeCRM(A)
    p = next(p for p in matcher.build(L, A, C)["proposals"] if p.kind == "update_fields")
    crm.acc[p.target]["name"] = "Someone edited this meanwhile"
    with pytest.raises(executor.StaleProposal):
        executor.apply(p.to_dict(), crm=crm)


# ---------------------------------------------------------------- review fixes
def test_zip_conflict_is_medium_confidence_with_conflict_listed():
    L, A, C = load()
    p = next(p for p in matcher.build(L, A, C)["proposals"]
             if p.kind == "update_fields" and "billing_zip" in p.changes)
    assert p.confidence == "medium"
    assert any("ZIP conflict" in c for c in p.conflicts)


def test_po_box_match_is_medium():
    L, A, C = load()
    p = next(p for p in matcher.build(L, A, C)["proposals"]
             if p.kind == "update_fields" and "billing_street" in p.changes)
    assert p.confidence == "medium" and any("PO box" in c for c in p.conflicts)


def test_similar_name_different_address_is_review_only_no_write():
    L, A, C = load()
    props = matcher.build(L, A, C)["proposals"]
    ro = [p for p in props if p.kind == "review_only"]
    assert any("Union Square Senior Living" in p.title for p in ro)
    assert all(not p.changes and not p.create for p in ro)
    assert executor.apply(ro[0].to_dict(), crm=None)["crm_write"] is None
    # and nothing else proposes a write to that Juniper Point account
    jp = next(a["account_id"] for a in A if a["name"] == "Union Square Senior Living")
    assert not [p for p in props if p.target == jp]


def test_same_address_different_care_types_is_not_auto_merged():
    L, A, C = load()
    A = copy.deepcopy(A)
    next(a for a in A if a["name"] == "Kettering Care Centre")["care_type"] = "Assisted Living"
    props = matcher.build(L, A, C)["proposals"]
    assert not [p for p in props if p.kind == "mark_duplicate" and "Kettering" in p.title]
    assert any(p.kind == "review_only" and "different care types" in p.title for p in props)


def test_about_page_cited_for_acquired_parent():
    L, A, C = load()
    p = next(p for p in matcher.build(L, A, C, ABOUT)["proposals"]
             if p.kind == "reparent" and "Lima" in p.title)
    assert any("Harborview Care Group family" in e for e in p.evidence)


def test_reopened_proposal_explains_what_changed(tmp_path):
    L, A, C = load()
    con = store.connect(tmp_path / "t.db")
    props = [p.to_dict() for p in matcher.build(L, A, C)["proposals"]]
    p = next(x for x in props if x["kind"] == "update_fields")
    store.upsert_proposals(con, 1, [p])
    store.decide(con, p["key"], "rejected", "not sure")
    p2 = copy.deepcopy(p)
    f = next(iter(p2["changes"]))
    p2["changes"][f][1] = "Something New"
    p2["fingerprint"] = "different"
    store.upsert_proposals(con, 2, [p2])
    payload = json.loads(store.get(con, p["key"])["payload"])
    assert payload["reopened_because"]["previous_decision"] == "rejected"
    assert any("Something New" in w for w in payload["reopened_because"]["what_changed"])


def test_chow_half_failure_retry_does_not_create_twice():
    L, A, C = load()

    class Flaky(FakeCRM):
        fail = True
        def patch_account(self, i, fields):
            if "chow_current_account" in fields and Flaky.fail:
                Flaky.fail = False
                raise RuntimeError("network blip")
            return super().patch_account(i, fields)

    crm = Flaky(A)
    p = next(p for p in matcher.build(L, A, C)["proposals"] if p.kind == "chow_split").to_dict()
    before = len(crm.acc)
    with pytest.raises(executor.PartialFailure) as e:
        executor.apply(p, crm=crm)
    assert e.value.steps[0]["ok"] and not e.value.steps[1]["ok"]
    res = executor.apply(p, crm=crm)                     # retry
    assert len(crm.acc) == before + 1                    # exactly one successor
    assert res["steps"][0]["reused_existing"] is True
