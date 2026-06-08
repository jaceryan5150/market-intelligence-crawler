"""
Phase 2 — Tangential Discovery

Uses Claude to analyze Phase 1 results and discover adjacent
activity categories. Re-runs Phase 1 for each discovered category.

Hard cap: 8 tangential categories. No recursive discovery.

Cost: ~$0.05 per Claude call + Phase 1 costs per category
Runtime: 2-3 minutes per market
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import anthropic

from ..config import Config
from ..models.vendor import Vendor
from ..phases.phase1_scan import scan_market


@dataclass
class TangentialResult:
    """Result of tangential category discovery."""
    categories: list[str]
    weights: dict[str, float]  # category → confidence weight
    new_vendors: list[Vendor]
    api_calls: int
    errors: list[str]


TANGENTIAL_PROMPT = """You are a travel market analyst. Given these {count} {category} businesses in {market}, identify complementary activities that their customers would likely also book on the same trip.

BUSINESSES FOUND:
{vendor_summary}

Return ONLY a JSON array of category keywords (lowercase, underscore-separated).
Examples: "sunset_cruise", "kayak_rental", "mini_golf", "dolphin_tour", "jet_ski_rental", "snorkeling", "paddleboard", "seafood_restaurant", "beach_rental", "parasailing"

Rules:
- Return 5-8 categories maximum
- Only activities that make sense for the same geographic area
- Include both obvious adjacencies and surprising ones
- Do NOT include the original category "{category}"
- Do NOT include generic categories like "tourism" or "entertainment"

Return ONLY the JSON array, nothing else."""


async def discover_tangential(
    market: str,
    primary_category: str,
    phase1_vendors: list[Vendor],
    config: Config,
) -> TangentialResult:
    """
    Discover tangential categories using Claude.

    1. Summarize Phase 1 vendors for Claude
    2. Ask Claude for complementary categories
    3. Re-run Phase 1 for each discovered category
    4. Merge results
    """
    api_key = config.anthropic.api_key
    if not api_key:
        return TangentialResult([], {}, [], 0, ["Anthropic API key not configured"])

    max_categories = config.anthropic.max_tangential_categories
    errors: list[str] = []
    api_calls = 0

    # Step 1: Build vendor summary for Claude
    vendor_summary = _build_vendor_summary(phase1_vendors)

    # Step 2: Ask Claude for tangential categories
    print("  🧠 Asking Claude for tangential categories...")

    try:
        client = anthropic.Anthropic(api_key=api_key)
        message = client.messages.create(
            model=config.anthropic.model,
            max_tokens=256,
            messages=[{
                "role": "user",
                "content": TANGENTIAL_PROMPT.format(
                    count=len(phase1_vendors),
                    category=primary_category,
                    market=market,
                    vendor_summary=vendor_summary,
                ),
            }],
        )
        api_calls += 1

        # Parse response
        response_text = message.content[0].text.strip()
        categories = _parse_categories(response_text, primary_category, max_categories)

    except Exception as e:
        return TangentialResult([], {}, [], api_calls, [f"Claude API error: {e}"])

    if not categories:
        return TangentialResult([], {}, [], api_calls, ["No tangential categories discovered"])

    print(f"  🔍 Discovered {len(categories)} tangential categories: {', '.join(categories)}")

    # Step 3: Weight categories (equal weight for now — Phase 3 link analysis will refine)
    weights = {cat: 1.0 / len(categories) for cat in categories}

    # Step 4: Re-run Phase 1 for each tangential category
    new_vendors: list[Vendor] = []
    existing_ids = {v.google_place_id for v in phase1_vendors if v.google_place_id}

    for i, category in enumerate(categories):
        print(f"\n  📡 Scanning tangential [{i+1}/{len(categories)}]: {category}")
        try:
            result = await scan_market(market, category, config)
            api_calls += result.api_calls
            errors.extend(result.errors)

            # Only add vendors not already found in Phase 1
            for vendor in result.vendors:
                if vendor.google_place_id and vendor.google_place_id in existing_ids:
                    # Already found — just add the tangential tag
                    for existing in phase1_vendors:
                        if existing.google_place_id == vendor.google_place_id:
                            if category not in existing.tangential_tags:
                                existing.tangential_tags.append(category)
                            break
                else:
                    vendor.tangential_tags.append(category)
                    new_vendors.append(vendor)
                    if vendor.google_place_id:
                        existing_ids.add(vendor.google_place_id)

            print(f"    → {len(result.vendors)} found, {sum(1 for v in result.vendors if v.google_place_id not in existing_ids)} new")

        except Exception as e:
            errors.append(f"Tangential scan error for {category}: {e}")

    print(f"\n  ✅ Tangential discovery complete: {len(new_vendors)} new vendors across {len(categories)} categories")

    return TangentialResult(categories, weights, new_vendors, api_calls, errors)


def _build_vendor_summary(vendors: list[Vendor]) -> str:
    """Build a concise summary of vendors for Claude."""
    lines = []
    for v in vendors[:30]:  # Cap at 30 to stay within token budget
        rating = f"★{v.google_rating}" if v.google_rating else "no rating"
        reviews = f"({v.review_count} reviews)" if v.review_count else ""
        price = ""
        if v.pricing and v.pricing.min_price:
            price = f" ${v.pricing.min_price}-${v.pricing.max_price}"
        lines.append(f"- {v.name} | {v.city} | {rating} {reviews}{price}")
    return "\n".join(lines)


def _parse_categories(response: str, exclude: str, max_count: int) -> list[str]:
    """Parse Claude's category response. Returns clean list."""
    try:
        # Try JSON parse
        categories = json.loads(response)
        if not isinstance(categories, list):
            return []
    except json.JSONDecodeError:
        # Try extracting JSON array from text
        import re
        match = re.search(r'\[([^\]]+)\]', response)
        if match:
            try:
                categories = json.loads(f"[{match.group(1)}]")
            except json.JSONDecodeError:
                return []
        else:
            return []

    # Clean and filter
    cleaned = []
    for cat in categories:
        if not isinstance(cat, str):
            continue
        cat = cat.strip().lower().replace(" ", "_").replace("-", "_")
        if cat and cat != exclude and cat not in cleaned:
            cleaned.append(cat)

    return cleaned[:max_count]
