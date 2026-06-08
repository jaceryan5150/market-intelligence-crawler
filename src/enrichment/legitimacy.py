"""
Business Legitimacy Score — composite trust signal from existing data.

Replaces BBB (which returns 0% — blocked). Uses data we already have
to compute a 0-13 trust score:

  Sunbiz entity status = "active"        (+3)
  Domain age > 5 years                   (+2)
  Google rating > 4.0                    (+2)
  USCG documented vessel                 (+2)
  Has SSL certificate                    (+1)
  Has Wayback history > 3 years          (+1)
  No Reddit pain points                  (+1)
  Schema.org structured data on site     (+1)
                                    Max: 13

Also computes an "urgent opportunity" flag from intent signals:
  - Autocomplete booking demand + no booking = URGENT
  - Hiring booking roles + no booking = URGENT
  - Google Ads pixel + no booking = URGENT
"""

from __future__ import annotations

from ..models.vendor import Vendor


def compute_legitimacy_scores(vendors: list[Vendor]) -> dict[str, int]:
    """
    Compute legitimacy score and urgent opportunity flag for all vendors.

    Stores on vendor:
    - social_links["legitimacy_score"] = "0-13"
    - social_links["legitimacy_breakdown"] = "active_entity,domain_5yr,..."
    - social_links["urgent_opportunity"] = "true" / not set
    - social_links["urgent_reasons"] = "booking_demand+no_booking,..."
    """
    stats = {"scored": 0, "avg_score": 0.0, "urgent": 0, "high_trust": 0}
    scores: list[int] = []

    for v in vendors:
        score, breakdown = _compute_legitimacy(v)
        v.social_links["legitimacy_score"] = str(score)
        v.social_links["legitimacy_breakdown"] = ",".join(breakdown)

        scores.append(score)
        stats["scored"] += 1
        if score >= 9:
            stats["high_trust"] += 1

        # Urgent opportunity flag
        urgent, reasons = _compute_urgency(v)
        if urgent:
            v.social_links["urgent_opportunity"] = "true"
            v.social_links["urgent_reasons"] = ",".join(reasons)
            stats["urgent"] += 1

    if scores:
        stats["avg_score"] = round(sum(scores) / len(scores), 1)

    return stats


def _compute_legitimacy(v: Vendor) -> tuple[int, list[str]]:
    """Compute legitimacy score 0-13."""
    score = 0
    breakdown: list[str] = []
    tech = v.tech_stack or []

    # Sunbiz entity active (+3)
    if v.license_status == "active":
        score += 3
        breakdown.append("active_entity")

    # Domain age > 5 years (+2)
    for t in tech:
        if t.startswith("domain_age:"):
            try:
                age = float(t.split(":")[1].replace("yr", ""))
                if age > 5:
                    score += 2
                    breakdown.append(f"domain_{age:.0f}yr")
            except (ValueError, IndexError):
                pass
            break

    # Google rating > 4.0 (+2)
    if v.google_rating and v.google_rating > 4.0:
        score += 2
        breakdown.append(f"rating_{v.google_rating}")

    # USCG documented vessel (+2)
    if any(s.startswith("vessel:") for s in v.subcategories):
        score += 2
        breakdown.append("uscg_documented")

    # Has SSL certificate (+1)
    if "has_ssl" in tech:
        score += 1
        breakdown.append("has_ssl")

    # Has Wayback history > 3 years (+1)
    wayback_age = v.social_links.get("wayback_age_years")
    if wayback_age:
        try:
            if float(wayback_age) > 3:
                score += 1
                breakdown.append(f"wayback_{wayback_age}yr")
        except ValueError:
            pass

    # No Reddit pain points (+1)
    if not v.pain_points:
        score += 1
        breakdown.append("no_pain_points")

    # Schema.org structured data (+1)
    if "schema_org" in tech:
        score += 1
        breakdown.append("schema_org")

    return score, breakdown


def _compute_urgency(v: Vendor) -> tuple[bool, list[str]]:
    """
    Compute urgent opportunity flag.

    URGENT = vendor shows buying/demand signals but has no booking system.
    Any 1 of these combined with no booking = urgent.
    """
    tech = v.tech_stack or []
    reasons: list[str] = []

    if v.has_online_booking:
        return False, []  # Already has booking — not urgent

    # Signal 1: Autocomplete shows booking demand
    if "autocomplete:booking_demand" in tech:
        reasons.append("customers_searching_booking")

    # Signal 2: Hiring for booking/reservation roles
    if "hiring_booking_role" in tech:
        reasons.append("hiring_booking_staff")

    # Signal 3: Running Google Ads (spending on acquisition)
    if "google_ads" in tech:
        reasons.append("running_google_ads")

    # Signal 4: Has email marketing (invested in customer retention)
    email_tools = ["mailchimp", "constant_contact", "klaviyo", "hubspot"]
    if any(t in tech for t in email_tools):
        reasons.append("has_email_marketing")

    # Signal 5: High review count (popular) but no booking
    if v.review_count and v.review_count >= 50:
        reasons.append("popular_no_booking")

    # Signal 6: Autocomplete shows price shopping
    if "autocomplete:price_shopping" in tech:
        reasons.append("customers_price_shopping")

    # Urgent if ANY demand signal + no booking
    return len(reasons) >= 1, reasons
