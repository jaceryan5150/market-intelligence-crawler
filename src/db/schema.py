"""
SQLite schema — canonical data store.

Peewee ORM models for vendors, scans, changelog, and watchlist.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from peewee import (
    BooleanField,
    CharField,
    DateTimeField,
    FloatField,
    IntegerField,
    Model,
    SqliteDatabase,
    TextField,
)

db = SqliteDatabase(None)  # Initialized at runtime via init_db()


def init_db(db_path: str | Path = "data/crawler.db") -> SqliteDatabase:
    """Initialize the SQLite database."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db.init(str(path), pragmas={
        "journal_mode": "wal",
        "cache_size": -64 * 1024,  # 64MB
        "foreign_keys": 1,
        "busy_timeout": 5000,
    })
    db.create_tables([VendorRecord, ScanRecord, ChangelogEntry, WatchlistEntry, TangentialCache])
    return db


class BaseModel(Model):
    class Meta:
        database = db


class VendorRecord(BaseModel):
    """Canonical vendor record — updated across phases."""

    # Identity
    google_place_id = CharField(unique=True, null=True, index=True)
    dedup_key = CharField(unique=True, index=True)
    name = CharField()
    phone = CharField(null=True, index=True)
    website = CharField(null=True)
    address = CharField(null=True)
    city = CharField(index=True)
    state = CharField(null=True)
    county = CharField(null=True)
    lat = FloatField(null=True)
    lng = FloatField(null=True)

    # Classification
    primary_category = CharField(index=True)
    subcategories = TextField(default="[]")  # JSON array
    tangential_tags = TextField(default="[]")  # JSON array
    market = CharField(index=True)  # Which market scan found this vendor

    # Intelligence
    pricing_json = TextField(null=True)  # JSON PricingInfo
    google_rating = FloatField(null=True)
    review_count = IntegerField(null=True)
    business_hours = CharField(null=True)
    owner_name = CharField(null=True)
    contact_email = CharField(null=True)

    # Online presence
    has_online_booking = BooleanField(default=False)
    booking_platform = CharField(null=True)
    social_links = TextField(default="{}")  # JSON dict
    tech_stack = TextField(default="[]")  # JSON array
    platforms_present = TextField(default="[]")  # JSON array

    # Public records
    license_json = TextField(null=True)  # JSON LicenseInfo
    registration_date = CharField(null=True)
    license_status = CharField(null=True)
    dba_name = CharField(null=True)

    # Review intelligence
    sentiment_score = FloatField(null=True)
    pain_points = TextField(default="[]")  # JSON array
    praise_themes = TextField(default="[]")  # JSON array
    review_freshness = CharField(null=True)

    # Computed
    opportunity_score = FloatField(default=0.0, index=True)
    marketintel_match = CharField(null=True)
    match_confidence = FloatField(default=0.0)
    phases_completed = TextField(default="[]")  # JSON array

    # Metadata
    source = CharField(default="google_places")
    first_seen = DateTimeField(default=datetime.now)
    last_updated = DateTimeField(default=datetime.now)
    scan_count = IntegerField(default=1)
    vendor_status = CharField(default="active")  # active | not_found | possibly_closed

    class Meta:
        table_name = "vendors"

    def get_list_field(self, field_name: str) -> list:
        return json.loads(getattr(self, field_name) or "[]")

    def set_list_field(self, field_name: str, value: list) -> None:
        setattr(self, field_name, json.dumps(value))


class ScanRecord(BaseModel):
    """Metadata for each scan run."""
    market = CharField(index=True)
    category = CharField()
    scan_date = DateTimeField(default=datetime.now)
    phases_run = TextField(default="[]")  # JSON array
    vendors_found = IntegerField(default=0)
    vendors_new = IntegerField(default=0)
    vendors_updated = IntegerField(default=0)
    duration_seconds = FloatField(default=0.0)
    api_calls = IntegerField(default=0)
    estimated_cost = FloatField(default=0.0)
    errors = TextField(default="[]")  # JSON array

    class Meta:
        table_name = "scans"


class ChangelogEntry(BaseModel):
    """Field-level change history for vendor records."""
    vendor_dedup_key = CharField(index=True)
    field_name = CharField()
    old_value = TextField(null=True)
    new_value = TextField(null=True)
    changed_at = DateTimeField(default=datetime.now)
    scan_id = IntegerField(null=True)

    class Meta:
        table_name = "changelog"


class WatchlistEntry(BaseModel):
    """Market watchlist for scheduled scans."""
    market = CharField(unique=True)
    categories = TextField(default="[]")  # JSON array
    schedule = CharField(default="weekly")  # weekly | biweekly | monthly
    phases = TextField(default="[1,2,3]")  # JSON array
    max_tangential = IntegerField(default=8)
    enabled = BooleanField(default=True)
    last_run = DateTimeField(null=True)
    next_run = DateTimeField(null=True)

    class Meta:
        table_name = "watchlist"


class TangentialCache(BaseModel):
    """Cached tangential category discoveries (30-day TTL)."""
    market = CharField(index=True)
    primary_category = CharField()
    tangential_categories = TextField(default="[]")  # JSON array
    weights = TextField(default="{}")  # JSON dict: category → weight
    discovered_at = DateTimeField(default=datetime.now)
    expires_at = DateTimeField()

    class Meta:
        table_name = "tangential_cache"
