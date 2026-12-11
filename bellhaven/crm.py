"""Thin client for the CRM sandbox API."""
from __future__ import annotations

import time

import requests

from . import config

MUTABLE = {
    "name", "parent_id", "status", "note", "care_type", "phone",
    "billing_street", "billing_city", "billing_state", "billing_zip",
    "chow_current_account", "duplicate_of_account",
}


class CRMError(RuntimeError):
    pass


class CRM:
    def __init__(self, token: str | None = None, api_base: str = config.API_BASE):
        token = token or config.TOKEN
        if not token:
            raise CRMError("Set BELLHAVEN_TOKEN (see .env.example)")
        self.api = api_base
        self.s = requests.Session()
        self.s.headers.update(Authorization=f"Bearer {token}")

    def _req(self, method: str, path: str, **kw):
        for i in range(3):
            r = self.s.request(method, f"{self.api}{path}", timeout=30, **kw)
            if r.status_code >= 500 and method == "GET":  # only retry safe reads
                time.sleep(1.5 * (i + 1))
                continue
            break
        if r.status_code >= 400:
            raise CRMError(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
        return r.json()

    def _paged(self, path: str, **params) -> list[dict]:
        out, page = [], 1
        while True:
            body = self._req("GET", path, params={**params, "page": page, "page_size": 100})
            out.extend(body["data"])
            if len(out) >= body["total"] or not body["data"]:
                return out
            page += 1

    def list_accounts(self) -> list[dict]:
        return self._paged("/accounts")

    def list_contacts(self) -> list[dict]:
        return self._paged("/contacts")

    def get_account(self, account_id: str) -> dict:
        return self._req("GET", f"/accounts/{account_id}")

    def patch_account(self, account_id: str, fields: dict) -> dict:
        bad = set(fields) - MUTABLE
        if bad:
            raise CRMError(f"Not mutable: {bad}")
        return self._req("PATCH", f"/accounts/{account_id}", json=fields)

    def create_account(self, fields: dict) -> dict:
        bad = set(fields) - MUTABLE
        if bad:
            raise CRMError(f"Not settable: {bad}")
        return self._req("POST", "/accounts", json=fields)
