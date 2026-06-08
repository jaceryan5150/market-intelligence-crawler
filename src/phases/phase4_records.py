"""
Phase 4 — Public Records (AI Browser Agent)

Uses Playwright + Claude to navigate arbitrary county clerk/tax
collector websites and extract business license data.

The AI agent:
1. Receives a screenshot + DOM of the county site
2. Identifies search forms (any layout)
3. Fills vendor names, submits, extracts results
4. Handles pagination, pop-ups, session expiry
5. Caches learned navigation patterns per county

Budget: max 50 actions per county, $3 cost cap
Runtime: 30-60 min first run, ~10 min cached
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from pathlib import Path

import anthropic

from ..config import Config
from ..models.vendor import Vendor, LicenseInfo


@dataclass
class Phase4Result:
    """Result of public records search."""
    vendors_enriched: int
    vendors_skipped: int
    actions_taken: int
    estimated_cost: float
    errors: list[str]


# Known county clerk website URLs (auto-discovered counties can be added)
COUNTY_URLS: dict[str, str] = {
    "okaloosa county": "https://okaloosa.county-taxes.com/public/search/business_tax",
    "galveston county": "https://www.galvestoncountytx.gov/county-clerk",
    "nueces county": "https://www.nuecesco.com/county-services/county-clerk",
    "bay county": "https://bay.county-taxes.com/public/search/business_tax",
}


def _find_county_url(county: str) -> str | None:
    """Fuzzy match county name to known URLs."""
    key = county.lower().replace(", fl", "").replace(", tx", "").replace(", al", "").strip()
    if key in COUNTY_URLS:
        return COUNTY_URLS[key]
    # Partial match
    for known, url in COUNTY_URLS.items():
        if known in key or key in known:
            return url
    return None

AGENT_SYSTEM_PROMPT = """You are a web navigation agent. Your job is to find business license/registration information on county government websites.

You will receive a screenshot and DOM of the current page. Respond with ONE action at a time in JSON format:

Actions:
{"action": "click", "selector": "CSS selector or text content to click"}
{"action": "fill", "selector": "CSS selector", "value": "text to type"}
{"action": "submit", "selector": "CSS selector of form or button"}
{"action": "extract", "data": {"field": "value", ...}}
{"action": "done", "reason": "why we're stopping"}
{"action": "not_found", "reason": "business not found on this site"}

Rules:
- Navigate to the business search/license search page
- Search for the business name provided
- Extract: license_number, owner_name, status, issued_date, expiry_date
- If you see a CAPTCHA, respond with {"action": "done", "reason": "CAPTCHA detected — requires human"}
- Do NOT click hidden links or elements that look like traps
- If stuck after 3 attempts, give up with {"action": "done", "reason": "..."}
"""


async def search_public_records(
    vendors: list[Vendor],
    county: str,
    config: Config,
) -> Phase4Result:
    """
    Search county public records for vendor license data.

    Uses Claude as an AI agent to navigate county websites.
    """
    api_key = config.anthropic.api_key
    if not api_key:
        return Phase4Result(0, 0, 0, 0.0, ["Anthropic API key not configured"])

    max_actions = config.anthropic.phase4_max_actions
    max_cost = config.anthropic.phase4_max_cost_per_county
    errors: list[str] = []
    enriched = 0
    skipped = 0
    total_actions = 0
    total_cost = 0.0

    # Find county URL
    county_url = _find_county_url(county)
    if not county_url:
        print(f"  ⚠️ No known URL for {county} — checking for cached adapter")
        adapter_path = Path("adapters") / f"{county.lower().replace(' ', '_').replace(',', '')}.json"
        if adapter_path.exists():
            data = json.loads(adapter_path.read_text())
            county_url = data.get("url")
        if not county_url:
            return Phase4Result(0, len(vendors), 0, 0.0, [f"No URL known for {county}. Add to COUNTY_URLS or adapters/."])

    print(f"  🏛️ Searching {county} records at {county_url}")
    print(f"  📋 Budget: {max_actions} actions, ${max_cost:.2f} max")

    from ..utils.stealth import stealth_browser

    async with stealth_browser() as (browser, context, page):
        try:
            await page.goto(county_url, timeout=15000)
            await page.wait_for_timeout(3000)  # Let JS render
        except Exception as e:
            return Phase4Result(0, len(vendors), 0, 0.0, [f"Failed to load {county_url}: {e}"])

        client = anthropic.Anthropic(api_key=api_key)

        for vendor in vendors:
            if total_actions >= max_actions or total_cost >= max_cost:
                print(f"  ⚡ Budget exhausted ({total_actions} actions, ${total_cost:.2f})")
                skipped += len(vendors) - enriched - skipped
                break

            print(f"  🔍 Searching for: {vendor.name}")

            try:
                license_info = await _search_vendor(
                    page, client, config, vendor.name, county,
                    max_actions - total_actions,
                )
                total_actions += license_info.get("actions_used", 1)
                total_cost += license_info.get("cost", 0.05)

                if license_info.get("found"):
                    vendor.business_license = LicenseInfo(
                        license_number=license_info.get("license_number"),
                        license_type=license_info.get("license_type", "business"),
                        issued_date=license_info.get("issued_date"),
                        expiry_date=license_info.get("expiry_date"),
                        status=license_info.get("status", "unknown"),
                        issuing_authority=county,
                        owner_name=license_info.get("owner_name"),
                    )
                    vendor.license_status = license_info.get("status")
                    if license_info.get("owner_name") and not vendor.owner_name:
                        vendor.owner_name = license_info["owner_name"]
                    if 4 not in vendor.phases_completed:
                        vendor.phases_completed.append(4)
                    enriched += 1
                    print(f"    ✓ Found: {license_info.get('status', '?')} license")
                else:
                    skipped += 1
                    print(f"    ✗ Not found")

            except Exception as e:
                errors.append(f"Error searching {vendor.name}: {e}")
                skipped += 1

    print(f"\n  ✅ Public records: {enriched} found, {skipped} skipped, {total_actions} actions, ${total_cost:.2f}")

    return Phase4Result(enriched, skipped, total_actions, total_cost, errors)


async def _search_vendor(
    page: any,
    client: anthropic.Anthropic,
    config: Config,
    vendor_name: str,
    county: str,
    actions_remaining: int,
) -> dict:
    """
    Use Claude to navigate the current page and search for a vendor.
    Returns dict with license data or {found: False}.
    """
    actions_used = 0
    cost = 0.0

    for step in range(min(actions_remaining, 10)):  # Max 10 steps per vendor
        # Take screenshot
        screenshot_bytes = await page.screenshot(type="png")
        screenshot_b64 = base64.b64encode(screenshot_bytes).decode()

        # Get simplified DOM
        dom_text = await page.evaluate("""() => {
            const forms = document.querySelectorAll('form, input, button, select, table');
            return Array.from(forms).map(el => {
                const tag = el.tagName.toLowerCase();
                const id = el.id ? '#' + el.id : '';
                const name = el.name ? '[name=' + el.name + ']' : '';
                const type = el.type ? '[type=' + el.type + ']' : '';
                const text = el.textContent?.substring(0, 100)?.trim() || '';
                return `<${tag}${id}${name}${type}> ${text}`;
            }).join('\\n');
        }""")

        # Ask Claude what to do
        message = client.messages.create(
            model=config.anthropic.model,
            max_tokens=256,
            system=AGENT_SYSTEM_PROMPT,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "text", "text": f"Search for business: \"{vendor_name}\" in {county}\n\nPage DOM elements:\n{dom_text[:2000]}"},
                    {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": screenshot_b64}},
                ],
            }],
        )
        actions_used += 1
        cost += 0.01  # Approximate per-call cost

        # Parse agent action
        try:
            response_text = message.content[0].text.strip()
            # Extract JSON from response
            if "{" in response_text:
                json_str = response_text[response_text.index("{"):response_text.rindex("}") + 1]
                action = json.loads(json_str)
            else:
                action = {"action": "done", "reason": "Could not parse agent response"}
        except (json.JSONDecodeError, ValueError):
            action = {"action": "done", "reason": "Invalid agent response"}

        action_type = action.get("action", "done")

        if action_type == "click":
            try:
                selector = action.get("selector", "")
                await page.click(selector, timeout=5000)
                await page.wait_for_load_state("networkidle", timeout=5000)
            except Exception:
                pass  # Click failed — agent will see the result

        elif action_type == "fill":
            try:
                selector = action.get("selector", "")
                value = action.get("value", vendor_name)
                await page.fill(selector, value, timeout=5000)
            except Exception:
                pass

        elif action_type == "submit":
            try:
                selector = action.get("selector", "")
                await page.click(selector, timeout=5000)
                await page.wait_for_load_state("networkidle", timeout=5000)
            except Exception:
                pass

        elif action_type == "extract":
            data = action.get("data", {})
            return {
                "found": True,
                "actions_used": actions_used,
                "cost": cost,
                **data,
            }

        elif action_type in ("done", "not_found"):
            return {
                "found": False,
                "actions_used": actions_used,
                "cost": cost,
                "reason": action.get("reason", ""),
            }

    return {"found": False, "actions_used": actions_used, "cost": cost, "reason": "Max steps reached"}
