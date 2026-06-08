"""
Configuration — API keys, defaults, and validated settings.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(override=True)  # Load .env before reading os.getenv()

from pydantic import BaseModel, Field


class GoogleConfig(BaseModel):
    """Google API configuration."""
    api_key: str = Field(default="", description="Google Places/Geocoding API key (SEPARATE from MarketIntel production)")
    max_results_per_query: int = 60
    search_radius_miles: int = 25

    @property
    def search_radius_meters(self) -> int:
        return int(self.search_radius_miles * 1609.34)


class AnthropicConfig(BaseModel):
    """Anthropic API configuration."""
    api_key: str = Field(default="", description="Anthropic API key for tangential discovery + Phase 4 agent")
    model: str = "claude-sonnet-4-20250514"
    max_tangential_categories: int = 8
    phase4_max_actions: int = 50
    phase4_max_cost_per_county: float = 3.0


class CrawlerConfig(BaseModel):
    """Global crawler settings."""
    # Rate limiting
    request_delay_min: float = 2.0
    request_delay_max: float = 4.0
    max_concurrent_requests: int = 5

    # Data
    data_dir: Path = Field(default=Path("data"))
    output_dir: Path = Field(default=Path("output"))
    db_path: Path = Field(default=Path("data/crawler.db"))

    # Bot etiquette
    respect_robots_txt: bool = True
    user_agent_rotation: bool = True

    # Phase controls
    default_phases: list[int] = Field(default=[1, 2, 3])  # Phase 4 opt-in


class Config(BaseModel):
    """Top-level configuration."""
    google: GoogleConfig = Field(default_factory=GoogleConfig)
    anthropic: AnthropicConfig = Field(default_factory=AnthropicConfig)
    crawler: CrawlerConfig = Field(default_factory=CrawlerConfig)

    @classmethod
    def from_env(cls) -> Config:
        """Load config from environment variables."""
        return cls(
            google=GoogleConfig(
                api_key=os.getenv("GOOGLE_PLACES_API_KEY", ""),
                search_radius_miles=int(os.getenv("SEARCH_RADIUS_MILES", "25")),
            ),
            anthropic=AnthropicConfig(
                api_key=os.getenv("ANTHROPIC_API_KEY", ""),
                model=os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-20250514"),
            ),
            crawler=CrawlerConfig(
                data_dir=Path(os.getenv("DATA_DIR", "data")),
                output_dir=Path(os.getenv("OUTPUT_DIR", "output")),
            ),
        )
