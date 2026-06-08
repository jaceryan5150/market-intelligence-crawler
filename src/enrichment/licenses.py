"""
Florida DBPR license verification — statewide business/professional license search.

Uses the public search at myfloridalicense.com to verify vendor licensing.
More reliable than county-by-county Phase 4 approach — single interface,
covers all Florida markets.

No API key required — public search interface via HTTP POST.
"""

from __future__ import annotations

import asyncio
import re

import httpx
from bs4 import BeautifulSoup

from ..models.vendor import Vendor, LicenseInfo
from ..utils.headers import get_headers
from ..utils.throttle import Throttle


DBPR_SEARCH_URL = "https://www.myfloridalicense.com/wl11.asp"


async def check_florida_licenses(
    vendors: list[Vendor],
    max_concurrent: int = 2,
) -> dict[str, int]:
    """
    Search FL DBPR for business/professional licenses.

    Updates vendor.business_license and vendor.license_status in place.
    Returns stats.
    """
    # Only check Florida vendors
    fl_vendors = [v for v in vendors if _is_florida(v)]
    if not fl_vendors:
        return {"checked": 0, "found": 0, "errors": 0, "skipped_non_fl": len(vendors)}

    throttle = Throttle(min_delay=3.0, max_delay=5.0)
    semaphore = asyncio.Semaphore(max_concurrent)
    stats = {"checked": 0, "found": 0, "errors": 0}

    async def _check_one(vendor: Vendor) -> None:
        async with semaphore:
            stats["checked"] += 1
            try:
                await throttle.wait("myfloridalicense.com")
                found = await _search_dbpr(vendor)
                if found:
                    stats["found"] += 1
            except Exception:
                stats["errors"] += 1

    tasks = [_check_one(v) for v in fl_vendors]
    await asyncio.gather(*tasks)
    return stats


def _is_florida(v: Vendor) -> bool:
    """Check if vendor is in Florida."""
    if v.state and v.state.upper() in ("FL", "FLORIDA"):
        return True
    if v.address and ", FL" in v.address.upper():
        return True
    return False


async def _search_dbpr(vendor: Vendor) -> bool:
    """
    Search FL DBPR for a vendor by business name.
    The search form accepts POST with business name.
    """
    # Clean the business name for search
    search_name = _clean_business_name(vendor.name)
    if not search_name or len(search_name) < 3:
        return False

    try:
        async with httpx.AsyncClient(
            timeout=15.0,
            follow_redirects=True,
            headers=get_headers(),
        ) as client:
            # POST to the search form
            form_data = {
                "SID": "",
                "LicId": "",
                "hSearchType": "Business",
                "BusinessName": search_name,
                "City": vendor.city or "",
                "County": "",
                "LicenseType": "",
                "Status": "",
                "hPage": "1",
            }

            resp = await client.post(DBPR_SEARCH_URL, data=form_data)
            if resp.status_code != 200:
                return False

            soup = BeautifulSoup(resp.text, "lxml")

            # Parse results table
            rows = soup.select("table tr")
            for row in rows:
                cells = row.find_all("td")
                if len(cells) < 4:
                    continue

                result_name = cells[0].get_text(strip=True).lower()
                if not _name_matches(search_name.lower(), result_name):
                    continue

                # Extract license data from the row
                license_info = _extract_license_from_row(cells)
                if license_info:
                    vendor.business_license = license_info
                    vendor.license_status = license_info.status
                    if license_info.owner_name and not vendor.owner_name:
                        vendor.owner_name = license_info.owner_name
                    return True

    except Exception:
        return False

    return False


def _clean_business_name(name: str) -> str:
    """Clean business name for DBPR search — remove common suffixes."""
    n = name.strip()
    for suffix in [" LLC", " Inc", " Corp", " Co", " Ltd", " DBA", " - "]:
        idx = n.upper().find(suffix.upper())
        if idx > 0:
            n = n[:idx].strip()
    return n


def _name_matches(search: str, result: str) -> bool:
    """Check if DBPR result name matches our search."""
    search_words = set(search.lower().split())
    result_words = set(result.lower().split())
    filler = {"the", "a", "an", "and", "of", "in", "llc", "inc", "corp", "co", "ltd", "dba"}
    search_words -= filler
    result_words -= filler

    if not search_words:
        return False

    overlap = search_words & result_words
    return len(overlap) >= min(2, len(search_words))


def _extract_license_from_row(cells: list) -> LicenseInfo | None:
    """Extract license info from a DBPR results table row."""
    try:
        # Typical DBPR columns: Name, License #, Type, Status, Expiry, County
        name_text = cells[0].get_text(strip=True) if len(cells) > 0 else ""
        license_num = cells[1].get_text(strip=True) if len(cells) > 1 else ""
        license_type = cells[2].get_text(strip=True) if len(cells) > 2 else ""
        status_text = cells[3].get_text(strip=True) if len(cells) > 3 else ""
        expiry_text = cells[4].get_text(strip=True) if len(cells) > 4 else ""

        if not license_num:
            return None

        # Normalize status
        status = "unknown"
        status_lower = status_text.lower()
        if "current" in status_lower or "active" in status_lower:
            status = "active"
        elif "expired" in status_lower:
            status = "expired"
        elif "suspended" in status_lower or "revoked" in status_lower:
            status = "suspended"

        return LicenseInfo(
            license_number=license_num,
            license_type=license_type or "business",
            status=status,
            expiry_date=expiry_text if expiry_text else None,
            issuing_authority="Florida DBPR",
            owner_name=name_text if name_text else None,
        )
    except Exception:
        return None
