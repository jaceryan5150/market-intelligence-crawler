"""
State corporate entity search — FL Sunbiz + AL SOS + extensible.

Searches Secretary of State / Division of Corporations databases to extract:
- Entity name and DBA
- Owner / registered agent name
- Filing date (how long in business)
- Active/inactive/dissolved status
- Entity type (LLC, Corp, etc.)

FL Sunbiz requires stealth browser (Cloudflare protected).
AL SOS works with direct HTTP.

Extensible: add new states by implementing a _search_XX function and
adding to STATE_SEARCHERS.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass

import httpx
from bs4 import BeautifulSoup

from ..models.vendor import Vendor
from ..utils.headers import get_headers
from ..utils.throttle import Throttle


@dataclass
class EntityRecord:
    """A matched corporate entity record."""
    entity_name: str
    entity_id: str
    status: str  # active | inactive | dissolved
    entity_type: str  # LLC | Corp | LP
    city: str | None = None
    state_source: str = ""  # Which state DB found this


# States we can search
SUPPORTED_STATES = {"FL", "AL"}


_CACHE: dict[str, dict] = {}  # In-memory cache: clean_name → {status, dba}


def _load_cache() -> None:
    """Load Sunbiz cache from SQLite if available."""
    from pathlib import Path
    import json as _json
    cache_path = Path("data/sunbiz_cache.json")
    if cache_path.exists():
        try:
            _CACHE.update(_json.loads(cache_path.read_text()))
        except Exception:
            pass


def _save_cache() -> None:
    """Save Sunbiz cache to disk."""
    from pathlib import Path
    import json as _json
    Path("data").mkdir(exist_ok=True)
    Path("data/sunbiz_cache.json").write_text(_json.dumps(_CACHE))


async def enrich_from_sunbiz(
    vendors: list[Vendor],
    max_concurrent: int = 2,
) -> dict[str, int]:
    """
    Search state corporate databases for business entity records.

    Supports FL (Sunbiz) and AL (SOS). Skips vendors in unsupported states.
    Uses stealth browser for Cloudflare-protected sites (FL).
    Caches results to avoid re-searching on subsequent runs.
    """
    _load_cache()

    # Group vendors by state
    by_state: dict[str, list[Vendor]] = {}
    for v in vendors:
        state = _get_state(v)
        if state and state in SUPPORTED_STATES:
            # Check cache first
            cache_key = _clean_name(v.name).lower()
            if cache_key in _CACHE:
                cached = _CACHE[cache_key]
                v.license_status = cached.get("status", "")
                if cached.get("dba"):
                    v.dba_name = cached["dba"]
                continue  # Skip — already cached
            by_state.setdefault(state, []).append(v)

    if not by_state:
        return {"checked": 0, "found": 0, "errors": 0, "skipped_unsupported": len(vendors)}

    stats = {"checked": 0, "found": 0, "errors": 0}

    # FL: Requires stealth browser (Cloudflare)
    if "FL" in by_state:
        fl_stats = await _search_florida_sunbiz(by_state["FL"])
        stats["checked"] += fl_stats["checked"]
        stats["found"] += fl_stats["found"]
        stats["errors"] += fl_stats["errors"]

    # AL: Direct HTTP works
    if "AL" in by_state:
        al_stats = await _search_alabama_sos(by_state["AL"])
        stats["checked"] += al_stats["checked"]
        stats["found"] += al_stats["found"]
        stats["errors"] += al_stats["errors"]

    # Cache all results for next run
    for v in vendors:
        if v.license_status:
            cache_key = _clean_name(v.name).lower()
            _CACHE[cache_key] = {"status": v.license_status, "dba": v.dba_name or ""}
    _save_cache()

    return stats


def _get_state(v: Vendor) -> str | None:
    """Extract 2-letter state code from vendor."""
    if v.state:
        s = v.state.upper().strip()
        if len(s) == 2:
            return s
        state_map = {"FLORIDA": "FL", "ALABAMA": "AL", "TEXAS": "TX", "GEORGIA": "GA"}
        return state_map.get(s)
    if v.address:
        for code in SUPPORTED_STATES:
            if f", {code} " in v.address.upper() or f", {code}" in v.address.upper():
                return code
    return None


# ============================================================
# FLORIDA — Sunbiz (Cloudflare protected, needs stealth browser)
# ============================================================

async def _search_florida_sunbiz(vendors: list[Vendor]) -> dict[str, int]:
    """Search FL Sunbiz using stealth browser for Cloudflare bypass."""
    from ..utils.stealth import stealth_browser, human_type, human_delay

    stats = {"checked": 0, "found": 0, "errors": 0}

    try:
        async with stealth_browser() as (browser, context, page):
            await page.goto(
                "https://search.sunbiz.org/Inquiry/CorporationSearch/ByName",
                timeout=15000,
            )
            await page.wait_for_timeout(3000)

            for vendor in vendors:
                stats["checked"] += 1
                search_name = _clean_name(vendor.name)
                if not search_name or len(search_name) < 3:
                    continue

                try:
                    # Clear and type search
                    search_input = "#SearchTerm"
                    await page.fill(search_input, "")
                    await human_type(page, search_input, search_name)
                    await human_delay(300, 600)
                    await page.keyboard.press("Enter")
                    await page.wait_for_timeout(2500)

                    # Parse results from rendered page
                    rows = await page.evaluate("""() => {
                        const rows = document.querySelectorAll('table tbody tr');
                        return Array.from(rows).slice(0, 10).map(r => {
                            const cells = r.querySelectorAll('td');
                            return Array.from(cells).map(c => c.textContent.trim());
                        });
                    }""")

                    for row in rows:
                        if len(row) < 3:
                            continue
                        entity_name = row[0]
                        if not _name_matches(search_name, entity_name):
                            continue

                        doc_number = row[1] if len(row) > 1 else ""
                        status_text = row[2] if len(row) > 2 else ""

                        status = _normalize_status(status_text)
                        vendor.license_status = status
                        if not vendor.registration_date and len(row) > 3:
                            vendor.registration_date = row[3]
                        if entity_name.lower() != search_name.lower():
                            vendor.dba_name = entity_name

                        stats["found"] += 1
                        break

                    # Go back to search page for next vendor
                    await page.goto(
                        "https://search.sunbiz.org/Inquiry/CorporationSearch/ByName",
                        timeout=10000,
                    )
                    await page.wait_for_timeout(1500)

                except Exception:
                    stats["errors"] += 1

    except Exception as e:
        stats["errors"] += 1

    return stats


# ============================================================
# ALABAMA — Secretary of State (direct HTTP, no Cloudflare)
# ============================================================

AL_SOS_SEARCH_URL = "https://arc-sos.state.al.us/cgi/corpname.mbr/output"


async def _search_alabama_sos(vendors: list[Vendor]) -> dict[str, int]:
    """Search Alabama SOS business entity database."""
    throttle = Throttle(min_delay=2.0, max_delay=4.0)
    stats = {"checked": 0, "found": 0, "errors": 0}

    async with httpx.AsyncClient(
        timeout=15.0,
        follow_redirects=True,
        headers=get_headers(),
    ) as client:
        for vendor in vendors:
            stats["checked"] += 1
            search_name = _clean_name(vendor.name)
            if not search_name or len(search_name) < 3:
                continue

            try:
                await throttle.wait("arc-sos.state.al.us")

                # AL SOS form POSTs to /output
                form_data = {
                    "search": search_name,
                    "type": "ALL",
                    "place": "ALL",
                    "city": vendor.city or "",
                    "stat": "ALL",
                }

                resp = await client.post(AL_SOS_SEARCH_URL, data=form_data)
                if resp.status_code != 200:
                    continue

                soup = BeautifulSoup(resp.text, "lxml")

                # AL SOS results are in a table with columns:
                # Entity ID | Entity Name | City | Type | Status
                rows = soup.select("table tr")
                for row in rows[1:]:  # Skip header
                    cells = row.find_all("td")
                    if len(cells) < 5:
                        continue

                    entity_id = cells[0].get_text(strip=True)
                    entity_name = cells[1].get_text(strip=True)
                    city = cells[2].get_text(strip=True)
                    entity_type = cells[3].get_text(strip=True)
                    status_text = cells[4].get_text(strip=True)

                    if not _name_matches(search_name, entity_name):
                        continue

                    # Apply to vendor
                    status = _normalize_status(status_text)
                    vendor.license_status = status
                    if entity_name.lower() != search_name.lower():
                        vendor.dba_name = entity_name

                    stats["found"] += 1
                    break

            except Exception:
                stats["errors"] += 1

    return stats


# ============================================================
# Shared utilities
# ============================================================

def _clean_name(name: str) -> str:
    """Clean business name for entity search."""
    n = name.strip()
    for suffix in [" LLC", " Inc", " Corp", " Co", " Ltd", " DBA", " - ",
                   " Restaurant", " Seafood", " Charters", " Adventures",
                   " Tours", " Fishing", " Rentals"]:
        idx = n.upper().find(suffix.upper())
        if idx > 0:
            n = n[:idx].strip()
    return n


def _name_matches(search: str, result: str) -> bool:
    """Check if entity name matches search."""
    s_words = set(search.lower().split())
    r_words = set(result.lower().split())
    filler = {"the", "a", "an", "and", "of", "in", "llc", "inc", "corp", "co", "ltd", "lp", "dba"}
    s_words -= filler
    r_words -= filler
    if not s_words:
        return False
    overlap = s_words & r_words
    return len(overlap) >= min(2, len(s_words))


def _normalize_status(status_text: str) -> str:
    """Normalize entity status across states."""
    s = status_text.lower()
    if "active" in s or "exists" in s:
        return "active"
    if "inactive" in s or "dissolved" in s:
        return "inactive"
    if "merged" in s:
        return "merged"
    if "admin" in s:
        return "admin_dissolved"
    return "unknown"
