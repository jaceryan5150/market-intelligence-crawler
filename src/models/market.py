"""
Market report — output container for a full market scan.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .vendor import Vendor, PricingInfo


@dataclass
class MarketReport:
    """Output of a full market scan."""

    market_name: str = ""
    scan_date: str = field(default_factory=lambda: datetime.now().isoformat()[:10])
    phases_completed: list[int] = field(default_factory=list)

    # Vendors
    vendors: list[Vendor] = field(default_factory=list)

    # Tangential Discovery
    tangential_categories: list[str] = field(default_factory=list)

    # Scan metadata
    duration_seconds: float = 0.0
    api_calls: int = 0
    estimated_cost: float = 0.0
    errors: list[str] = field(default_factory=list)

    @property
    def total_found(self) -> int:
        return len(self.vendors)

    @property
    def category_breakdown(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for v in self.vendors:
            cat = v.primary_category or "uncategorized"
            counts[cat] = counts.get(cat, 0) + 1
        return dict(sorted(counts.items(), key=lambda x: -x[1]))

    @property
    def avg_rating(self) -> float:
        rated = [v.google_rating for v in self.vendors if v.google_rating]
        return round(sum(rated) / len(rated), 1) if rated else 0.0

    @property
    def hot_leads(self) -> list[Vendor]:
        return [v for v in self.vendors if v.opportunity_score > 70]

    @property
    def warm_leads(self) -> list[Vendor]:
        return [v for v in self.vendors if 40 <= v.opportunity_score <= 70]

    @property
    def cold_leads(self) -> list[Vendor]:
        return [v for v in self.vendors if v.opportunity_score < 40]
