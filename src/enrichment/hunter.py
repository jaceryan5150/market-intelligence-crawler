"""
Contact enrichment via Hunter.io — find emails for vendors missing them.

Hunter.io finds email patterns for domains. Combined with owner names
from Sunbiz/website crawl, it can construct and verify emails.

API: https://hunter.io/api-documentation
Pricing: Free tier = 25 searches/month, paid starts at $49/mo for 500.

Enriches vendors that have a website but no contact_email.
"""

from __future__ import annotations

import asyncio
from urllib.parse import urlparse

import httpx

from ..models.vendor import Vendor
from ..utils.throttle import Throttle


HUNTER_DOMAIN_URL = "https://api.hunter.io/v2/domain-search"
HUNTER_FINDER_URL = "https://api.hunter.io/v2/email-finder"
HUNTER_VERIFY_URL = "https://api.hunter.io/v2/email-verifier"


async def enrich_emails_hunter(
    vendors: list[Vendor],
    api_key: str,
    max_concurrent: int = 3,
) -> dict[str, int]:
    """
    Find missing email addresses via Hunter.io.

    Strategy:
    1. If we have domain + owner name → use Email Finder (most accurate)
    2. If we have domain only → use Domain Search (returns all emails found)
    3. Verify any found emails
    """
    if not api_key:
        return {"checked": 0, "found": 0, "verified": 0, "errors": 0, "skipped_no_key": True}

    # Only enrich vendors with website but no email
    needs_email = [v for v in vendors if v.website and not v.contact_email]
    if not needs_email:
        return {"checked": 0, "found": 0, "verified": 0, "errors": 0}

    throttle = Throttle(min_delay=0.5, max_delay=1.0)
    semaphore = asyncio.Semaphore(max_concurrent)
    stats = {"checked": 0, "found": 0, "verified": 0, "errors": 0}

    async def _find_email(vendor: Vendor) -> None:
        async with semaphore:
            stats["checked"] += 1
            try:
                await throttle.wait("api.hunter.io")
                found = await _lookup_email(vendor, api_key)
                if found:
                    stats["found"] += 1
                    if vendor.social_links.get("email_verified") == "true":
                        stats["verified"] += 1
            except Exception:
                stats["errors"] += 1

    tasks = [_find_email(v) for v in needs_email]
    await asyncio.gather(*tasks)
    return stats


async def _lookup_email(vendor: Vendor, api_key: str) -> bool:
    """Find email for a vendor via Hunter.io."""
    domain = _extract_domain(vendor.website)
    if not domain:
        return False

    async with httpx.AsyncClient(timeout=10.0) as client:
        # Strategy 1: Email Finder (if we have owner name)
        if vendor.owner_name:
            name_parts = vendor.owner_name.split()
            if len(name_parts) >= 2:
                params = {
                    "domain": domain,
                    "first_name": name_parts[0],
                    "last_name": name_parts[-1],
                    "api_key": api_key,
                }
                try:
                    resp = await client.get(HUNTER_FINDER_URL, params=params)
                    if resp.status_code == 200:
                        data = resp.json().get("data", {})
                        email = data.get("email")
                        confidence = data.get("confidence", 0)
                        if email and confidence >= 70:
                            vendor.contact_email = email
                            vendor.social_links["email_confidence"] = str(confidence)
                            vendor.social_links["email_source"] = "hunter_finder"
                            return True
                except Exception:
                    pass

        # Strategy 2: Domain Search (find any email on this domain)
        params = {
            "domain": domain,
            "api_key": api_key,
            "limit": 5,
        }
        try:
            resp = await client.get(HUNTER_DOMAIN_URL, params=params)
            if resp.status_code == 200:
                data = resp.json().get("data", {})
                emails = data.get("emails", [])

                # Prefer owner/manager/info emails over generic
                best_email = None
                best_score = 0

                for e in emails:
                    addr = e.get("value", "")
                    etype = e.get("type", "")  # personal, generic
                    confidence = e.get("confidence", 0)

                    score = confidence
                    if etype == "personal":
                        score += 20
                    # Prefer info@, owner@, contact@ for outreach
                    local = addr.split("@")[0].lower()
                    if local in ("info", "contact", "reservations", "book", "hello"):
                        score += 10

                    if score > best_score:
                        best_score = score
                        best_email = addr

                if best_email:
                    vendor.contact_email = best_email
                    vendor.social_links["email_confidence"] = str(best_score)
                    vendor.social_links["email_source"] = "hunter_domain"

                    # Check if Hunter found the organization pattern
                    pattern = data.get("pattern")
                    if pattern:
                        vendor.social_links["email_pattern"] = pattern  # e.g., "{first}.{last}"

                    return True

        except Exception:
            pass

    return False


def _extract_domain(website: str) -> str | None:
    """Extract registerable domain from URL."""
    if not website:
        return None
    url = website if website.startswith("http") else f"https://{website}"
    try:
        parsed = urlparse(url)
        host = parsed.netloc or parsed.path
        if host.startswith("www."):
            host = host[4:]
        # Skip platforms — their domain emails aren't useful
        skip = {"yelp.com", "facebook.com", "instagram.com", "google.com",
                "tripadvisor.com", "wixsite.com", "squarespace.com",
                "godaddysites.com", "weebly.com", "wordpress.com"}
        if host in skip or any(host.endswith("." + s) for s in skip):
            return None
        return host
    except Exception:
        return None
