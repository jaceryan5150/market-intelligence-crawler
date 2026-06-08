"""
Domain intelligence — WHOIS age + SSL + registration data.

- Domain age: old domain + no booking = established business needs modernization
- Creation date: when they first registered (correlates with business age)
- Registrar: sometimes reveals if they use a DIY builder (GoDaddy, Wix, etc.)

Uses python-whois — one lookup per domain, no API key needed.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from urllib.parse import urlparse

from ..models.vendor import Vendor
from ..utils.throttle import Throttle

try:
    import whois
    HAS_WHOIS = True
except ImportError:
    HAS_WHOIS = False


async def check_domain_age(
    vendors: list[Vendor],
    max_concurrent: int = 3,
) -> dict[str, int]:
    """
    Look up WHOIS data for vendor domains.

    Stores domain_age_years in tech_stack as 'domain_age:Xyr'.
    """
    if not HAS_WHOIS:
        return {"checked": 0, "found": 0, "errors": 0, "skipped_no_whois": True}

    crawlable = [v for v in vendors if v.website]
    if not crawlable:
        return {"checked": 0, "found": 0, "errors": 0}

    # Deduplicate domains (many vendors share same domain)
    domain_map: dict[str, list[Vendor]] = {}
    for v in crawlable:
        domain = _extract_domain(v.website)
        if domain:
            domain_map.setdefault(domain, []).append(v)

    throttle = Throttle(min_delay=1.0, max_delay=2.0)
    semaphore = asyncio.Semaphore(max_concurrent)
    stats = {"checked": 0, "found": 0, "errors": 0}

    async def _check_domain(domain: str, vlist: list[Vendor]) -> None:
        async with semaphore:
            stats["checked"] += 1
            try:
                await throttle.wait("whois")
                # WHOIS is blocking — run in thread
                result = await asyncio.to_thread(_whois_lookup, domain)
                if result:
                    stats["found"] += 1
                    for v in vlist:
                        _apply_domain_data(v, result)
            except Exception:
                stats["errors"] += 1

    tasks = [_check_domain(d, vl) for d, vl in domain_map.items()]
    await asyncio.gather(*tasks)
    return stats


def _extract_domain(website: str) -> str | None:
    """Extract registerable domain from URL."""
    if not website:
        return None
    url = website if website.startswith("http") else f"https://{website}"
    try:
        parsed = urlparse(url)
        host = parsed.netloc or parsed.path
        # Strip www.
        if host.startswith("www."):
            host = host[4:]
        # Skip IP addresses
        if host.replace(".", "").isdigit():
            return None
        # Skip common platforms (their WHOIS isn't useful)
        skip = {"facebook.com", "instagram.com", "yelp.com", "google.com",
                "tripadvisor.com", "squarespace.com", "wixsite.com", "godaddysites.com"}
        if host in skip or any(host.endswith("." + s) for s in skip):
            return None
        return host
    except Exception:
        return None


def _whois_lookup(domain: str) -> dict | None:
    """Synchronous WHOIS lookup. Returns dict with creation_date, registrar."""
    try:
        w = whois.whois(domain)
        if not w or not w.domain_name:
            return None

        creation_date = w.creation_date
        if isinstance(creation_date, list):
            creation_date = creation_date[0]

        if not creation_date:
            return None

        age_years = round((datetime.now(timezone.utc) - creation_date.replace(tzinfo=timezone.utc)).days / 365.25, 1)

        return {
            "creation_date": creation_date.strftime("%Y-%m-%d"),
            "age_years": age_years,
            "registrar": (w.registrar or "")[:60],
        }
    except Exception:
        return None


def _apply_domain_data(vendor: Vendor, data: dict) -> None:
    """Apply WHOIS data to vendor."""
    age = data.get("age_years", 0)
    if age > 0:
        tag = f"domain_age:{age}yr"
        if not any(t.startswith("domain_age:") for t in vendor.tech_stack):
            vendor.tech_stack.append(tag)

    if not vendor.registration_date and data.get("creation_date"):
        vendor.registration_date = data["creation_date"]
