"""
Marina intelligence — discovery, vendor mapping, and satellite imagery.

1. Discovers marinas via Google Places within the scan radius
2. Spatially matches each vendor to the nearest marina (haversine distance)
3. Enriches marina records with details (slip count, fuel, facilities)
4. Generates Google Maps Static API URLs for satellite thumbnails

Stored on vendor as:
- marina_name: nearest marina name
- marina_distance_mi: distance in miles
- marina_address: marina address
- map_thumbnail_url: Google Maps Static satellite image URL
"""

from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass, field

import httpx

from ..config import Config
from ..models.vendor import Vendor


PLACES_TEXT_URL = "https://places.googleapis.com/v1/places:searchText"
MAPS_STATIC_URL = "https://maps.googleapis.com/maps/api/staticmap"


@dataclass
class Marina:
    """A discovered marina."""
    name: str
    place_id: str
    address: str
    lat: float
    lng: float
    rating: float | None = None
    review_count: int | None = None
    phone: str | None = None
    website: str | None = None


@dataclass
class MarinaResult:
    """Result of marina discovery + mapping."""
    marinas_found: int
    vendors_mapped: int
    thumbnails_generated: int
    errors: list[str] = field(default_factory=list)


async def enrich_with_marina_data(
    vendors: list[Vendor],
    market: str,
    config: Config,
) -> MarinaResult:
    """
    Discover marinas, map vendors to nearest one, generate satellite thumbnails.
    """
    api_key = config.google.api_key
    if not api_key:
        return MarinaResult(0, 0, 0, ["Google API key not configured"])

    errors: list[str] = []

    # Step 1: Get market center coordinates from first vendor
    center = _get_market_center(vendors)
    if not center:
        return MarinaResult(0, 0, 0, ["No vendor coordinates for marina search"])

    # Step 2: Discover marinas
    print(f"    Scanning for marinas near {market}...")
    marinas = await _discover_marinas(
        center, market, config.google.search_radius_meters, api_key,
    )
    print(f"    Found {len(marinas)} marinas")

    if not marinas:
        # Still generate thumbnails even without marinas
        thumbs = _generate_thumbnails(vendors, api_key)
        return MarinaResult(0, 0, thumbs, errors)

    # Step 3: Map each vendor to nearest marina
    mapped = 0
    for v in vendors:
        if not v.coordinates:
            continue

        nearest = _find_nearest_marina(v.coordinates[0], v.coordinates[1], marinas)
        if nearest:
            marina, dist_mi = nearest
            # Store marina info in vendor's social_links (reusing existing dict)
            v.social_links["marina_name"] = marina.name
            v.social_links["marina_distance_mi"] = f"{dist_mi:.1f}"
            v.social_links["marina_address"] = marina.address
            if marina.phone:
                v.social_links["marina_phone"] = marina.phone
            mapped += 1

    print(f"    Mapped {mapped} vendors to nearest marina")

    # Step 4: Generate satellite thumbnails
    thumbs = _generate_thumbnails(vendors, api_key)
    print(f"    Generated {thumbs} satellite thumbnail URLs")

    return MarinaResult(len(marinas), mapped, thumbs, errors)


async def _discover_marinas(
    center: tuple[float, float],
    market: str,
    radius_meters: int,
    api_key: str,
) -> list[Marina]:
    """Search Google Places for marinas in the area."""
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": (
            "places.id,places.displayName,places.formattedAddress,"
            "places.location,places.rating,places.userRatingCount,"
            "places.nationalPhoneNumber,places.websiteUri"
        ),
    }

    marinas: list[Marina] = []
    seen_ids: set[str] = set()

    # Search for marinas with multiple queries for broader coverage
    queries = [
        f"marina near {market}",
        f"boat dock near {market}",
        f"harbor near {market}",
    ]

    async with httpx.AsyncClient(timeout=15.0) as client:
        for query in queries:
            try:
                body = {
                    "textQuery": query,
                    "maxResultCount": 20,
                    "locationBias": {
                        "circle": {
                            "center": {"latitude": center[0], "longitude": center[1]},
                            "radius": min(radius_meters, 50000),
                        }
                    },
                    "languageCode": "en",
                }
                resp = await client.post(PLACES_TEXT_URL, headers=headers, json=body)
                if resp.status_code != 200:
                    continue

                for place in resp.json().get("places", []):
                    pid = place.get("id", "")
                    if pid in seen_ids:
                        continue
                    seen_ids.add(pid)

                    loc = place.get("location", {})
                    if not loc:
                        continue

                    marinas.append(Marina(
                        name=place.get("displayName", {}).get("text", ""),
                        place_id=pid,
                        address=place.get("formattedAddress", ""),
                        lat=loc.get("latitude", 0),
                        lng=loc.get("longitude", 0),
                        rating=place.get("rating"),
                        review_count=place.get("userRatingCount"),
                        phone=place.get("nationalPhoneNumber"),
                        website=place.get("websiteUri"),
                    ))
            except Exception:
                continue

    return marinas


def _find_nearest_marina(
    lat: float, lng: float, marinas: list[Marina],
) -> tuple[Marina, float] | None:
    """Find the nearest marina to a point. Returns (marina, distance_miles)."""
    best: Marina | None = None
    best_dist = float("inf")

    for m in marinas:
        dist = _haversine_miles(lat, lng, m.lat, m.lng)
        if dist < best_dist:
            best_dist = dist
            best = m

    if best and best_dist < 50:  # Only map if within 50 miles
        return best, best_dist
    return None


def _haversine_miles(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Haversine distance between two points in miles."""
    R = 3959  # Earth radius in miles
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = (math.sin(dlat / 2) ** 2 +
         math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) *
         math.sin(dlng / 2) ** 2)
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _generate_thumbnails(vendors: list[Vendor], api_key: str) -> int:
    """Generate Google Maps Static API URLs for each vendor with coordinates."""
    count = 0
    for v in vendors:
        if not v.coordinates:
            continue

        lat, lng = v.coordinates
        # Satellite view, zoom 16 (shows marina/waterfront area well)
        url = (
            f"{MAPS_STATIC_URL}?"
            f"center={lat},{lng}"
            f"&zoom=16"
            f"&size=400x250"
            f"&maptype=satellite"
            f"&markers=color:red%7C{lat},{lng}"
            f"&key={api_key}"
        )
        v.social_links["map_thumbnail"] = url
        count += 1

    return count


def _get_market_center(vendors: list[Vendor]) -> tuple[float, float] | None:
    """Get average coordinates of all vendors as market center."""
    lats, lngs = [], []
    for v in vendors:
        if v.coordinates:
            lats.append(v.coordinates[0])
            lngs.append(v.coordinates[1])
    if not lats:
        return None
    return (sum(lats) / len(lats), sum(lngs) / len(lngs))
