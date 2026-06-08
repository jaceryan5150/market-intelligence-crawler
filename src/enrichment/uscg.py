"""
USCG Vessel Documentation search — charter boat verification.

Uses USCG PSIX (Port State Information eXchange) to verify vessels.
PSIX searches by vessel name — we extract vessel names from:
1. Business name containing vessel-like names ("The Reel Deal", "Miss Kitty")
2. Website crawl data (pages often mention their boat name)

For charter operations, documented vessels indicate legal commercial operation.

Note: PSIX owner search is not publicly available. We search by vessel
name patterns extracted from the business name or website.
"""

from __future__ import annotations

import asyncio
import re

from ..models.vendor import Vendor
from ..utils.stealth import stealth_browser, human_type, human_delay


# Categories that indicate charter/boat operations
BOAT_CATEGORIES = {"fishing", "charter", "boat", "cruise", "snorkeling",
                   "dolphin", "jet_ski", "kayak", "paddleboard", "parasailing",
                   "diving", "scuba", "sailing", "pontoon"}

# Common vessel name patterns in business names
VESSEL_NAME_PATTERNS = [
    r"(?:the\s+)?([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\s+(?:Charter|Charters|Fishing|Tours|Cruises)",
    r"(?:Captain|Capt\.?)\s+\w+(?:'s)?\s+(?:the\s+)?([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)",
    r"(?:aboard|on)\s+(?:the\s+)?([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)",
]


async def check_vessel_documentation(
    vendors: list[Vendor],
    max_concurrent: int = 1,
) -> dict[str, int]:
    """
    Search USCG PSIX for vessel documentation by vessel name.

    Extracts potential vessel names from business names and searches PSIX.
    Only checks vendors in boat-related categories.
    """
    boat_vendors = [v for v in vendors if _is_boat_operator(v)]
    if not boat_vendors:
        return {"checked": 0, "found": 0, "vessels": 0, "errors": 0, "skipped_non_boat": len(vendors)}

    # Extract candidate vessel names
    candidates: list[tuple[Vendor, str]] = []
    for v in boat_vendors:
        names = _extract_vessel_names(v)
        for name in names:
            candidates.append((v, name))

    if not candidates:
        return {"checked": len(boat_vendors), "found": 0, "vessels": 0, "errors": 0}

    stats = {"checked": 0, "found": 0, "vessels": 0, "errors": 0}

    try:
        async with stealth_browser() as (browser, context, page):
            await page.goto("https://cgmix.uscg.mil/psix/psixsearch.aspx", timeout=15000)
            await page.wait_for_timeout(2000)

            for vendor, vessel_name in candidates:
                stats["checked"] += 1
                try:
                    # Clear and type vessel name
                    await page.fill("#TextBoxVesselName", "")
                    await human_type(page, "#TextBoxVesselName", vessel_name)
                    await human_delay(300, 600)

                    # Submit search
                    await page.click("#ButtonSearch")
                    await page.wait_for_timeout(2000)

                    # Check for results — filter by hailing port matching vendor state
                    vendor_state = (vendor.state or "").upper()
                    vendor_city = (vendor.city or "").lower()
                    results = await page.evaluate("""() => {
                        const rows = document.querySelectorAll('table tr');
                        return Array.from(rows).slice(1).map(r => {
                            const cells = r.querySelectorAll('td');
                            return Array.from(cells).map(c => c.textContent.trim());
                        }).filter(r => r.length >= 3);
                    }""")

                    # Filter to vessels with hailing port in the same state/area
                    local_results = []
                    for row in results:
                        hailing_port = row[2] if len(row) > 2 else ""
                        if vendor_state and vendor_state in hailing_port.upper():
                            local_results.append(row)
                        elif vendor_city and vendor_city in hailing_port.lower():
                            local_results.append(row)

                    if local_results:
                        stats["found"] += 1
                        stats["vessels"] += len(local_results)

                        if not vendor.license_status or vendor.license_status == "unknown":
                            vendor.license_status = "documented"
                        # Store first matching vessel name
                        vname = local_results[0][0] if local_results[0] else vessel_name
                        tag = f"vessel:{vname}"
                        if tag not in vendor.subcategories:
                            vendor.subcategories.append(tag)

                    # Go back to search for next
                    await page.goto("https://cgmix.uscg.mil/psix/psixsearch.aspx", timeout=10000)
                    await page.wait_for_timeout(1000)

                except Exception:
                    stats["errors"] += 1

    except Exception:
        stats["errors"] += 1

    return stats


def _is_boat_operator(v: Vendor) -> bool:
    """Check if vendor is likely a boat/charter operator."""
    cat = (v.primary_category or "").lower()
    name = v.name.lower()
    tags = [t.lower() for t in (v.tangential_tags or [])]

    for keyword in BOAT_CATEGORIES:
        if keyword in cat or keyword in name:
            return True
        if any(keyword in t for t in tags):
            return True

    if "capt" in name or "charter" in name or "boat" in name:
        return True

    return False


def _extract_vessel_names(v: Vendor) -> list[str]:
    """Extract potential vessel names from vendor data."""
    names: list[str] = []
    text = v.name

    # Direct business name as vessel name (common for charter boats)
    # e.g. "Miss Kitty Charters" → vessel "Miss Kitty"
    for pattern in VESSEL_NAME_PATTERNS:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            name = match.group(1).strip()
            if len(name) >= 3 and name.lower() not in {"the", "charter", "fishing"}:
                names.append(name)

    # Business name itself (if short/distinctive enough)
    clean = text.strip()
    for suffix in [" Charters", " Charter", " Fishing", " Tours", " Cruises",
                   " Adventures", " LLC", " Inc"]:
        if clean.endswith(suffix):
            clean = clean[:-len(suffix)].strip()
    if 3 <= len(clean.split()) <= 3 and len(clean) <= 25:
        names.append(clean)

    return names[:2]  # Max 2 candidates per vendor
