"""Scrape every Bellhaven community from the public website.

Discovery is deliberately redundant: we walk every page of the /communities
directory AND collect community links from the homepage, because the homepage
can feature a brand-new community (e.g. Bellhaven Meadows of Findlay) before it
is added to the directory listing.
"""
from __future__ import annotations

import re
import time
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from . import config

SESSION = requests.Session()
SESSION.headers["User-Agent"] = "bellhaven-crm-sync/1.0"


def _get(url: str, retries: int = 3) -> str:
    last = None
    for i in range(retries):
        try:
            r = SESSION.get(url, timeout=20)
            r.raise_for_status()
            return r.text
        except requests.RequestException as e:  # pragma: no cover - network
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"GET {url} failed: {last}")


def _community_links(html: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for a in soup.select('a[href^="/communities/"]'):
        href = a["href"].split("?")[0].rstrip("/")
        if href.count("/") == 2:  # /communities/<slug>
            out.append(href)
    return out


def discover_links(base: str = config.BASE_URL) -> dict[str, str]:
    """Return {slug: where_it_was_found}."""
    found: dict[str, str] = {}
    page, seen_pages = 1, 0
    while page and seen_pages < 50:
        html = _get(f"{base}/communities?page={page}")
        seen_pages += 1
        for href in _community_links(html):
            found.setdefault(href.rsplit("/", 1)[1], f"directory p{page}")
        soup = BeautifulSoup(html, "html.parser")
        nxt = soup.find("a", string=re.compile(r"Next", re.I))
        page = page + 1 if nxt else None
    for href in _community_links(_get(f"{base}/")):
        found.setdefault(href.rsplit("/", 1)[1], "homepage only")
    return found


ADDR_RE = re.compile(r"^(?P<city>.+?),\s*(?P<state>[A-Z]{2})\s+(?P<zip>\d{5})(?:-\d{4})?$")


def parse_detail(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    rec: dict = {"name": soup.find("h1").get_text(strip=True)}
    for dt in soup.select("dl.detail dt"):
        dd = dt.find_next_sibling("dd")
        label = dt.get_text(strip=True).lower()
        if label == "address":
            lines = [s.strip() for s in dd.get_text("\n").split("\n") if s.strip()]
            rec["street"] = lines[0]
            m = ADDR_RE.match(lines[-1])
            if m:
                rec.update(city=m["city"].strip(), state=m["state"], zip=m["zip"])
        elif label.startswith("care"):
            rec["care_offerings"] = [b.get_text(strip=True) for b in dd.select(".badge")] or [
                dd.get_text(strip=True)
            ]
        elif label == "administrator":
            rec["administrator"] = dd.get_text(strip=True)
        elif label == "phone":
            rec["phone"] = dd.get_text(strip=True)
    return rec


def scrape_about(base: str = config.BASE_URL) -> str:
    """Corporate About page text — it announces acquisitions, which is the
    best explanation for communities still filed under a former parent."""
    try:
        soup = BeautifulSoup(_get(f"{base}/about"), "html.parser")
    except RuntimeError:
        return ""
    body = soup.select_one(".wrap") or soup.body
    return re.sub(r"\s+", " ", body.get_text(" ")).strip() if body else ""


def scrape(base: str = config.BASE_URL) -> list[dict]:
    locations = []
    for slug, found_on in sorted(discover_links(base).items()):
        url = urljoin(base + "/", f"communities/{slug}")
        rec = parse_detail(_get(url))
        rec.update(slug=slug, source_url=url, found_on=found_on)
        for k in ("street", "city", "state", "zip", "phone", "administrator"):
            rec.setdefault(k, "")
        rec.setdefault("care_offerings", [])
        locations.append(rec)
    return locations


if __name__ == "__main__":
    import json

    data = scrape()
    print(json.dumps(data, indent=2))
    print(f"{len(data)} locations", flush=True)
