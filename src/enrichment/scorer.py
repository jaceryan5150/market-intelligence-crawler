"""
Opportunity score computation — v2.

Overhauled to incorporate all 20+ signals from the enrichment pipeline.
Weighted composite score (0-100) with signal clustering for high-confidence leads.

Changes from v1:
- Autocomplete booking demand is now the highest-weighted single signal
- Hiring booking roles gets its own weight
- Legitimacy score feeds in as a trust multiplier
- Cross-signal clusters identified and boosted
"""

from __future__ import annotations

from ..models.vendor import Vendor


# Weights per factor — total base = 100
WEIGHTS = {
    # Core opportunity (50 pts)
    "no_online_booking": 20,
    "booking_demand": 15,        # NEW: autocomplete shows "booking" searches
    "hiring_booking_role": 10,   # NEW: hiring for reservation/booking staff
    "no_booking_page": 5,        # NEW: sitemap has no /booking page

    # Business quality (25 pts)
    "high_rating": 10,
    "active_reviews": 8,
    "legitimacy": 7,             # NEW: composite legitimacy score

    # Reachability (15 pts)
    "has_email": 5,
    "has_phone": 3,
    "has_owner": 4,
    "social_presence": 3,

    # Digital maturity signals (10 pts)
    "no_ssl": 2,                 # NEW: no SSL = low digital maturity
    "no_schema": 2,              # NEW: no structured data
    "running_ads": 3,            # google_ads pixel on their site
    "has_email_marketing": 3,    # invested in retention
}


def compute_score(vendor: Vendor) -> float:
    """Compute opportunity score 0-100 with signal clustering."""
    tech = vendor.tech_stack or []
    raw_score = 0.0

    # --- Core opportunity ---
    if not vendor.has_online_booking:
        raw_score += WEIGHTS["no_online_booking"]

    if "autocomplete:booking_demand" in tech:
        raw_score += WEIGHTS["booking_demand"]

    if "hiring_booking_role" in tech:
        raw_score += WEIGHTS["hiring_booking_role"]

    if vendor.social_links.get("has_booking_page") == "false":
        raw_score += WEIGHTS["no_booking_page"]

    # --- Business quality ---
    if vendor.google_rating:
        if vendor.google_rating >= 4.5:
            raw_score += WEIGHTS["high_rating"]
        elif vendor.google_rating >= 4.0:
            raw_score += WEIGHTS["high_rating"] * 0.8
        elif vendor.google_rating >= 3.5:
            raw_score += WEIGHTS["high_rating"] * 0.5
        elif vendor.google_rating >= 3.0:
            raw_score += WEIGHTS["high_rating"] * 0.2
    else:
        raw_score += WEIGHTS["high_rating"] * 0.3  # Unknown = slight benefit of doubt

    if vendor.review_count:
        if vendor.review_count >= 100:
            raw_score += WEIGHTS["active_reviews"]
        elif vendor.review_count >= 50:
            raw_score += WEIGHTS["active_reviews"] * 0.8
        elif vendor.review_count >= 20:
            raw_score += WEIGHTS["active_reviews"] * 0.6
        elif vendor.review_count >= 5:
            raw_score += WEIGHTS["active_reviews"] * 0.3

    # Legitimacy (0-13 scale → 0-7 pts)
    leg_score = int(vendor.social_links.get("legitimacy_score", "0"))
    raw_score += WEIGHTS["legitimacy"] * min(leg_score / 13, 1.0)

    # --- Reachability ---
    if vendor.contact_email:
        raw_score += WEIGHTS["has_email"]
    if vendor.phone:
        raw_score += WEIGHTS["has_phone"]
    if vendor.owner_name:
        raw_score += WEIGHTS["has_owner"]

    social_count = sum(1 for k in vendor.social_links
                       if k in ("instagram", "facebook", "yelp", "tiktok", "youtube", "linkedin"))
    raw_score += WEIGHTS["social_presence"] * min(social_count / 3, 1.0)

    # --- Digital maturity ---
    if "no_ssl" in tech:
        raw_score += WEIGHTS["no_ssl"]  # No SSL = opportunity
    if "schema_org" not in tech:
        raw_score += WEIGHTS["no_schema"]  # No schema = opportunity
    if "google_ads" in tech and not vendor.has_online_booking:
        raw_score += WEIGHTS["running_ads"]
    email_tools = ["mailchimp", "constant_contact", "klaviyo", "hubspot"]
    if any(t in tech for t in email_tools):
        raw_score += WEIGHTS["has_email_marketing"]

    # --- Signal cluster bonus (cross-signal patterns) ---
    cluster_bonus = 0

    # Cluster: booking demand + no booking + high reviews = maximum opportunity
    if ("autocomplete:booking_demand" in tech and
            not vendor.has_online_booking and
            vendor.review_count and vendor.review_count >= 20):
        cluster_bonus += 5

    # Cluster: hiring + no booking = actively spending to solve the problem
    if "hiring_booking_role" in tech and not vendor.has_online_booking:
        cluster_bonus += 5

    # Cluster: running ads + no booking + has email = spending but can't convert
    if ("google_ads" in tech and not vendor.has_online_booking and vendor.contact_email):
        cluster_bonus += 3

    raw_score = min(raw_score + cluster_bonus, 100)
    return round(raw_score, 1)
