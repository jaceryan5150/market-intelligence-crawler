"""
Competitor pricing undercut detection.

For vendors already on booking platforms (FareHarbor, Peek, Viator, etc.),
calculates the estimated annual cost they're paying based on:
- Platform commission rates (publicly known)
- Vendor's pricing and estimated booking volume (from review count)
- Market Intelligence Crawler's rate for comparison

Surfaces the exact dollar savings in the vendor record so outreach can say:
"You're paying FareHarbor ~$3,600/year — Market Intelligence Crawler saves you $X."
"""

from __future__ import annotations

from ..models.vendor import Vendor


# Known platform commission rates (public knowledge / industry standard)
PLATFORM_COMMISSIONS = {
    "fareharbor": {"rate": 0.06, "name": "FareHarbor", "model": "per-booking"},
    "peek": {"rate": 0.06, "name": "Peek Pro", "model": "per-booking"},
    "viator": {"rate": 0.20, "name": "Viator", "model": "per-booking"},
    "rezdy": {"rate": 0.0199, "name": "Rezdy", "model": "per-booking"},
    "xola": {"rate": 0.06, "name": "Xola", "model": "per-booking"},
    "bokun": {"rate": 0.015, "name": "Bokun", "model": "per-booking"},
    "checkfront": {"rate": 0.0, "name": "Checkfront", "model": "subscription", "monthly": 99},
    "bookeo": {"rate": 0.0, "name": "Bookeo", "model": "subscription", "monthly": 40},
    "squarespace": {"rate": 0.03, "name": "Squarespace", "model": "transaction", "monthly": 33},
    "shopify": {"rate": 0.029, "name": "Shopify", "model": "transaction", "monthly": 39},
    "toast": {"rate": 0.026, "name": "Toast", "model": "transaction"},
    "opentable": {"rate": 0.0, "name": "OpenTable", "model": "per-cover", "per_cover": 1.00},
    "resy": {"rate": 0.0, "name": "Resy", "model": "subscription", "monthly": 249},
    "tock": {"rate": 0.03, "name": "Tock", "model": "per-booking"},
}

# Market Intelligence Crawler comparison rate
CRAWLER_RATE = 0.03  # 3% — adjust to actual rate


def estimate_competitor_costs(vendors: list[Vendor]) -> dict[str, int]:
    """
    For vendors on known booking platforms, estimate their annual cost
    and Market Intelligence Crawler savings.

    Stores in vendor.social_links:
    - competitor_annual_cost: estimated annual platform cost
    - marketintel_annual_cost: what they'd pay on Market Intelligence Crawler
    - annual_savings: the difference
    - cost_breakdown: human-readable explanation
    """
    stats = {"calculated": 0, "with_savings": 0}

    for v in vendors:
        if not v.booking_platform:
            continue

        platform = PLATFORM_COMMISSIONS.get(v.booking_platform)
        if not platform:
            continue

        # Estimate annual booking volume from review count
        # Heuristic: reviews ≈ 5-10% of actual bookings
        reviews = v.review_count or 0
        est_annual_bookings = max(reviews * 8, 100)  # At least 100/yr assumption

        # Estimate average booking value
        if v.pricing and v.pricing.min_price:
            avg_booking = (v.pricing.min_price + (v.pricing.max_price or v.pricing.min_price)) / 2
        else:
            avg_booking = 150  # Default estimate for tourism activities

        est_annual_revenue = est_annual_bookings * avg_booking

        # Calculate platform cost
        if platform["model"] == "per-booking":
            competitor_cost = est_annual_revenue * platform["rate"]
        elif platform["model"] == "transaction":
            competitor_cost = est_annual_revenue * platform["rate"]
            if "monthly" in platform:
                competitor_cost += platform["monthly"] * 12
        elif platform["model"] == "subscription":
            competitor_cost = platform.get("monthly", 0) * 12
        elif platform["model"] == "per-cover":
            competitor_cost = est_annual_bookings * platform.get("per_cover", 1.0)
        else:
            continue

        # Market Intelligence Crawler cost
        marketintel_cost = est_annual_revenue * CRAWLER_RATE

        savings = competitor_cost - marketintel_cost

        v.social_links["competitor_annual_cost"] = f"{competitor_cost:.0f}"
        v.social_links["marketintel_annual_cost"] = f"{marketintel_cost:.0f}"
        v.social_links["annual_savings"] = f"{savings:.0f}"
        v.social_links["cost_breakdown"] = (
            f"{platform['name']} @ {platform['rate']*100:.1f}% on ~${est_annual_revenue:,.0f} "
            f"annual revenue ({est_annual_bookings} bookings × ${avg_booking:.0f} avg)"
        )

        stats["calculated"] += 1
        if savings > 0:
            stats["with_savings"] += 1

    return stats
