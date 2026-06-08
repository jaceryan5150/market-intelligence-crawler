"""
LinkedIn intelligence via ProxyCurl API — decision maker data.

Enriches vendors with:
- Employee count (1 = sole operator, 50+ = established company)
- Company description and specialties
- Decision maker names and titles (founders, owners, managers)
- Industry classification
- Founded year

ProxyCurl API: https://nubela.co/proxycurl/
Pricing: ~$0.01 per company lookup, ~$0.01 per person lookup.
"""

from __future__ import annotations

import asyncio
from urllib.parse import quote_plus

import httpx

from ..models.vendor import Vendor
from ..utils.throttle import Throttle


PROXYCURL_COMPANY_URL = "https://nubela.co/proxycurl/api/linkedin/company"
PROXYCURL_SEARCH_URL = "https://nubela.co/proxycurl/api/search/company"
PROXYCURL_PERSON_URL = "https://nubela.co/proxycurl/api/linkedin/person"


async def enrich_from_linkedin(
    vendors: list[Vendor],
    api_key: str,
    max_concurrent: int = 3,
) -> dict[str, int]:
    """
    Enrich vendors with LinkedIn company data via ProxyCurl.

    Searches for company by name + location, then pulls profile data.
    """
    if not api_key:
        return {"checked": 0, "found": 0, "errors": 0, "skipped_no_key": True}

    throttle = Throttle(min_delay=0.5, max_delay=1.0)
    semaphore = asyncio.Semaphore(max_concurrent)
    stats = {"checked": 0, "found": 0, "decision_makers": 0, "errors": 0}
    headers = {"Authorization": f"Bearer {api_key}"}

    async def _enrich_one(vendor: Vendor) -> None:
        async with semaphore:
            stats["checked"] += 1
            try:
                await throttle.wait("nubela.co")
                found = await _lookup_company(vendor, headers)
                if found:
                    stats["found"] += 1
                    if vendor.owner_name:
                        stats["decision_makers"] += 1
            except Exception:
                stats["errors"] += 1

    searchable = [v for v in vendors if len(v.name.split()) >= 2]
    tasks = [_enrich_one(v) for v in searchable]
    await asyncio.gather(*tasks)
    return stats


async def _lookup_company(vendor: Vendor, headers: dict) -> bool:
    """Search ProxyCurl for a company and enrich vendor."""
    async with httpx.AsyncClient(timeout=15.0, headers=headers) as client:
        # Step 1: Search for company
        params = {
            "name": vendor.name,
            "locality": vendor.city,
            "region": vendor.state,
            "country": "US",
        }
        try:
            resp = await client.get(PROXYCURL_SEARCH_URL, params=params)
            if resp.status_code != 200:
                return False

            data = resp.json()
            results = data.get("results", [])
            if not results:
                return False

            # Use first result
            company = results[0]
            linkedin_url = company.get("linkedin_profile_url", "")

            if not linkedin_url:
                return False

            # Step 2: Get full company profile
            resp2 = await client.get(PROXYCURL_COMPANY_URL, params={
                "url": linkedin_url,
                "use_cache": "if-present",
            })
            if resp2.status_code != 200:
                # Still store the LinkedIn URL even without full profile
                vendor.social_links["linkedin"] = linkedin_url
                return True

            profile = resp2.json()
            _apply_linkedin_data(vendor, profile, linkedin_url)
            return True

        except Exception:
            return False


def _apply_linkedin_data(vendor: Vendor, profile: dict, linkedin_url: str) -> None:
    """Apply LinkedIn company profile data to vendor."""
    # LinkedIn URL
    vendor.social_links["linkedin"] = linkedin_url

    # Employee count
    emp_count = profile.get("company_size_on_linkedin")
    if emp_count:
        tag = f"employees:{emp_count}"
        if not any(t.startswith("employees:") for t in vendor.tech_stack):
            vendor.tech_stack.append(tag)

    # Founded year
    founded = profile.get("founded_year")
    if founded:
        tag = f"founded:{founded}"
        if not any(t.startswith("founded:") for t in vendor.tech_stack):
            vendor.tech_stack.append(tag)

    # Industry
    industry = profile.get("industry")
    if industry and industry not in vendor.subcategories:
        vendor.subcategories.append(industry)

    # Description
    description = profile.get("description", "")
    if description and not vendor.social_links.get("linkedin_desc"):
        vendor.social_links["linkedin_desc"] = description[:200]

    # Specialties
    specialties = profile.get("specialities", [])
    for spec in specialties[:5]:
        if spec and spec not in vendor.subcategories:
            vendor.subcategories.append(spec)

    # Decision makers from associated people
    # ProxyCurl returns featured_employees on some plans
    people = profile.get("featured_employees", [])
    if people and not vendor.owner_name:
        # Look for owner/founder/CEO
        for person in people:
            title = (person.get("title", "") or "").lower()
            if any(t in title for t in ["owner", "founder", "ceo", "president", "captain", "operator"]):
                name = person.get("name", "")
                if name:
                    vendor.owner_name = name
                    break
        # Fallback to first person if no owner found
        if not vendor.owner_name and people:
            vendor.owner_name = people[0].get("name", "")
