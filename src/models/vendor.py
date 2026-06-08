"""
Vendor data model — the unit of intelligence.

Every vendor discovered by the crawler becomes one of these.
Fields populate progressively across phases.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class PricingInfo:
    """Pricing intelligence for a vendor."""
    min_price: float | None = None
    max_price: float | None = None
    price_unit: str = "per_person"  # per_person | per_group | per_hour
    currency: str = "USD"
    source: str = "unknown"  # website | google | viator


@dataclass
class LicenseInfo:
    """Public records license data (Phase 4)."""
    license_number: str | None = None
    license_type: str = "business"  # business | charter_captain | tour_operator
    issued_date: str | None = None
    expiry_date: str | None = None
    status: str = "unknown"  # active | expired | pending | suspended
    issuing_authority: str = ""
    owner_name: str | None = None


@dataclass
class Vendor:
    """Core vendor record — populated across all 4 phases."""

    # Identity (Must Have)
    name: str = ""
    google_place_id: str | None = None  # PRIMARY dedup key
    phone: str | None = None
    website: str | None = None
    address: str | None = None
    city: str = ""
    state: str = ""
    county: str | None = None
    coordinates: tuple[float, float] | None = None

    # Classification
    primary_category: str = ""
    subcategories: list[str] = field(default_factory=list)
    tangential_tags: list[str] = field(default_factory=list)

    # Intelligence (High Value)
    pricing: PricingInfo | None = None
    google_rating: float | None = None
    review_count: int | None = None
    business_hours: str | None = None
    owner_name: str | None = None
    contact_email: str | None = None

    # Online Presence (Phase 3)
    has_online_booking: bool = False
    booking_platform: str | None = None
    social_links: dict[str, str] = field(default_factory=dict)
    tech_stack: list[str] = field(default_factory=list)

    # Competitor Intelligence (Phase 3)
    platforms_present: list[str] = field(default_factory=list)

    # Public Records (Phase 4)
    business_license: LicenseInfo | None = None
    registration_date: str | None = None
    license_status: str | None = None
    dba_name: str | None = None

    # Review Intelligence (Phase 3)
    sentiment_score: float | None = None
    pain_points: list[str] = field(default_factory=list)
    praise_themes: list[str] = field(default_factory=list)
    review_freshness: str | None = None  # active | stale

    # Computed
    opportunity_score: float = 0.0
    marketintel_match: str | None = None
    match_confidence: float = 0.0
    phases_completed: list[int] = field(default_factory=list)

    # Metadata
    source: str = "google_places"
    first_seen: str = field(default_factory=lambda: datetime.now().isoformat()[:10])
    last_updated: str = field(default_factory=lambda: datetime.now().isoformat()[:10])

    @property
    def data_completeness(self) -> float:
        """0-1.0 ratio of populated fields."""
        key_fields = [
            self.name, self.phone, self.website, self.address,
            self.google_rating, self.pricing, self.owner_name,
            self.contact_email, self.google_place_id,
        ]
        populated = sum(1 for f in key_fields if f is not None and f != "")
        return round(populated / len(key_fields), 2)

    @property
    def dedup_key(self) -> str:
        """Primary dedup key — Google Place ID, fallback to phone+name."""
        if self.google_place_id:
            return f"gplace:{self.google_place_id}"
        if self.phone:
            return f"phone:{self.phone}"
        return f"name:{self.name.lower().strip()}:{self.city.lower().strip()}"
