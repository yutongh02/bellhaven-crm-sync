"""Apply ONE approved proposal to the CRM.

Nothing in the pipeline writes to the CRM; only this module does, and only when
called from the review app after a human clicks Approve.

Every apply starts with a freshness check: we re-read the account and confirm
the 'before' values the reviewer saw are still what's in the CRM. If someone
changed the record in the meantime we refuse and ask for a re-run, instead of
silently overwriting their edit.
"""
from __future__ import annotations

from datetime import date

from . import config
from .crm import CRM, CRMError
from .matcher import needs_chow
from .normalize import norm_street, norm_zip


class StaleProposal(RuntimeError):
    pass


class PartialFailure(RuntimeError):
    """A multi-step write stopped half way. `steps` records what DID happen so
    the reviewer sees it and a retry continues instead of starting over."""
    def __init__(self, msg, steps):
        super().__init__(msg)
        self.steps = steps


def _note(existing: str, text: str) -> str:
    line = f"[{date.today().isoformat()} {config.NOTE_TAG}] {text}"
    return f"{existing}\n{line}" if existing else line


def _check_fresh(acc: dict, changes: dict):
    for f, (before, _after) in changes.items():
        if f == "chow_current_account":
            continue
        cur = acc.get(f) or ""
        if (cur or "") != (before or ""):
            raise StaleProposal(f"{f} is now '{cur}' (reviewer saw '{before}'). Re-run the pipeline.")


def _find_existing_at_address(crm: CRM, create: dict) -> dict | None:
    """Guard against double-creating (e.g. a retried click)."""
    num, st = norm_street(create["billing_street"])
    for a in crm.list_accounts():
        if (a.get("parent_id") == create["parent_id"] and norm_zip(a.get("billing_zip")) == create["billing_zip"]
                and norm_street(a.get("billing_street", "")) == (num, st)):
            return a
    return None


def apply(p: dict, crm: CRM | None = None) -> dict:
    kind = p["kind"]
    if kind == "review_only":
        return {"acknowledged": True, "crm_write": None}
    crm = crm or CRM()

    if kind == "create_account":
        existing = _find_existing_at_address(crm, p["create"])
        if existing:
            return {"skipped": "account already exists at this address", "account_id": existing["account_id"]}
        fields = {k: v for k, v in p["create"].items() if v not in (None, "")}
        fields["note"] = _note("", p["note"])
        new = crm.create_account(fields)
        return {"created": new.get("account_id"), "response": new}

    acc = crm.get_account(p["target"])

    if kind == "chow_split":
        # Re-verify the SOP on live data at the moment of writing.
        if not needs_chow(acc):
            raise StaleProposal("Billing data changed: account no longer has revenue AND open AR. Re-run the pipeline.")
        if acc.get("chow_current_account"):
            return {"skipped": "already has chow_current_account", "account_id": acc["chow_current_account"]}
        steps = []
        # Step 1: create the successor — or reuse one a previous, half-finished
        # attempt already created, so a retry never makes a second account.
        existing = _find_existing_at_address(crm, p["create"])
        if existing:
            new_id = existing["account_id"]
            steps.append({"step": "1 create successor", "ok": True, "account_id": new_id,
                          "reused_existing": True})
        else:
            fields = {k: v for k, v in p["create"].items() if v not in (None, "")}
            fields["note"] = _note("", p["note"] + f" Predecessor account: {acc['account_id']} ({acc['name']}).")
            new_id = crm.create_account(fields)["account_id"]
            steps.append({"step": "1 create successor", "ok": True, "account_id": new_id})
        # Step 2: SOP — leave the old account exactly as it is, except the CHOW pointer.
        try:
            crm.patch_account(acc["account_id"], {"chow_current_account": new_id})
        except Exception as e:
            steps.append({"step": "2 link old -> new", "ok": False, "error": str(e)})
            raise PartialFailure(f"Successor {new_id} exists but linking the old account failed: {e}. "
                                 f"Retry will reuse {new_id}.", steps)
        steps.append({"step": "2 link old -> new", "ok": True, "old_account": acc["account_id"]})
        return {"created": new_id, "linked_old": acc["account_id"], "steps": steps}

    _check_fresh(acc, p["changes"])

    if kind == "reparent":
        if needs_chow(acc):
            raise StaleProposal("Account now has revenue AND open AR — SOP requires CHOW, not re-parent. Re-run.")

    fields = {f: after for f, (_b, after) in p["changes"].items()}
    fields["note"] = _note(acc.get("note") or "", p["note"])
    updated = crm.patch_account(acc["account_id"], fields)
    return {"patched": acc["account_id"], "fields": sorted(fields), "response": updated}


__all__ = ["apply", "StaleProposal", "PartialFailure", "CRMError"]
