"""
AI Category Verification — Opus-level check on vendor categorization.

Google Places returns vendors under whatever category we searched for,
not what they actually are. A "Gulfarium Marine Adventure Park" found
in a fishing search gets tagged as "fishing" when it's an aquarium.

This step sends batches of vendors to Claude for category verification:
- Corrects miscategorized vendors (aquarium != fishing)
- Assigns specific subcategory (deep_sea_charter vs inshore_fishing)
- Flags non-tourism businesses that slipped through (banks, gas stations)
- Adds a business_type field (charter, restaurant, attraction, rental, etc.)

Uses batching (20 vendors per API call) for cost efficiency.
"""

from __future__ import annotations

import json

import anthropic

from ..config import Config
from ..models.vendor import Vendor


BATCH_SIZE = 20

CATEGORIZE_PROMPT = """You are a tourism market analyst verifying business categorizations.

For each vendor below, verify and correct their category. Return a JSON array with one object per vendor:

{{"idx": 0, "category": "correct_category", "business_type": "type", "is_tourism": true/false}}

Categories (pick the BEST fit):
- fishing_charter (deep sea, inshore, offshore, fly fishing charters)
- boat_tour (dolphin tours, sunset cruises, sightseeing, eco tours)
- watersport_rental (jet ski, kayak, paddleboard, pontoon boat rentals)
- parasailing
- snorkeling_diving (snorkeling tours, scuba, dive shops)
- aquarium_attraction (aquariums, marine parks, sea life centers)
- amusement_attraction (mini golf, go karts, escape rooms, adventure zones)
- nature_park (state parks, nature preserves, hiking, wildlife areas)
- golf (golf courses, driving ranges)
- resort_hotel (resorts, hotels, vacation rentals, condos)
- seafood_restaurant (seafood-focused restaurants)
- restaurant_other (non-seafood restaurants, bars, grills)
- shopping_entertainment (shops, arcades, entertainment venues)
- spa_wellness (spas, massage, wellness centers)
- marina (marinas, boat docks, boat storage)
- fishing_supply (tackle shops, bait shops)
- tour_operator (general tour companies, travel agents)
- other (anything that doesn't fit above)

business_type values: charter, restaurant, attraction, rental, park, resort, shop, service, marina, tour_operator, other

is_tourism: false if it's clearly NOT a tourism business (banks, hospitals, gas stations, residential)

VENDORS TO CATEGORIZE:
{vendor_list}

Return ONLY the JSON array. No explanation."""


async def verify_categories(
    vendors: list[Vendor],
    config: Config,
) -> dict[str, int]:
    """
    Use Claude to verify and correct vendor categorization.

    Processes in batches of 20 for cost efficiency.
    Updates vendor.primary_category and adds business_type to subcategories.
    """
    api_key = config.anthropic.api_key
    if not api_key:
        return {"checked": 0, "corrected": 0, "flagged_non_tourism": 0, "errors": 0, "skipped_no_key": True}

    client = anthropic.Anthropic(api_key=api_key)
    stats = {"checked": 0, "corrected": 0, "flagged_non_tourism": 0, "errors": 0}

    # Process in batches
    for i in range(0, len(vendors), BATCH_SIZE):
        batch = vendors[i:i + BATCH_SIZE]
        try:
            results = await _categorize_batch(client, config, batch)
            for r in results:
                idx = r.get("idx", -1)
                if idx < 0 or idx >= len(batch):
                    continue

                v = batch[idx]
                stats["checked"] += 1

                new_cat = r.get("category", "")
                biz_type = r.get("business_type", "")
                is_tourism = r.get("is_tourism", True)

                # Track corrections
                if new_cat and new_cat != v.primary_category:
                    v.primary_category = new_cat
                    stats["corrected"] += 1

                # Add business type
                if biz_type:
                    tag = f"biz_type:{biz_type}"
                    if tag not in v.subcategories:
                        v.subcategories.append(tag)

                # Flag non-tourism
                if not is_tourism:
                    stats["flagged_non_tourism"] += 1
                    if "non_tourism" not in v.subcategories:
                        v.subcategories.append("non_tourism")

            if (i + BATCH_SIZE) % 100 == 0 or i + BATCH_SIZE >= len(vendors):
                print(f"    Categories: {min(i + BATCH_SIZE, len(vendors))}/{len(vendors)} checked...")

        except Exception:
            stats["errors"] += 1

    return stats


async def _categorize_batch(
    client: anthropic.Anthropic,
    config: Config,
    batch: list[Vendor],
) -> list[dict]:
    """Send a batch of vendors to Claude for categorization."""
    vendor_lines = []
    for i, v in enumerate(batch):
        line = f"{i}. {v.name}"
        if v.primary_category:
            line += f" [current: {v.primary_category}]"
        if v.city:
            line += f" — {v.city}, {v.state}"
        if v.google_rating:
            line += f" (★{v.google_rating}, {v.review_count or 0} reviews)"
        vendor_lines.append(line)

    vendor_list = "\n".join(vendor_lines)

    import asyncio
    message = await asyncio.to_thread(
        client.messages.create,
        model=config.anthropic.model,
        max_tokens=2048,
        messages=[{
            "role": "user",
            "content": CATEGORIZE_PROMPT.format(vendor_list=vendor_list),
        }],
    )

    response_text = message.content[0].text.strip()

    # Parse JSON response
    try:
        # Handle markdown fences
        if "```" in response_text:
            import re
            match = re.search(r'```(?:json)?\s*\n?([\s\S]*?)\n?\s*```', response_text)
            if match:
                response_text = match.group(1)
        return json.loads(response_text)
    except json.JSONDecodeError:
        # Try extracting JSON array
        import re
        match = re.search(r'\[[\s\S]*\]', response_text)
        if match:
            return json.loads(match.group(0))
        return []
