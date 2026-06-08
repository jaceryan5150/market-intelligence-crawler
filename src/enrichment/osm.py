"""
OpenStreetMap discovery — free secondary vendor source.

Uses the Overpass API (completely free, no key, no rate limit to speak of)
to discover businesses in a geographic area. Different POI database than
Google — catches businesses Google doesn't know about.

Overpass API: https://overpass-api.de/api/interpreter
"""

from __future__ import annotations

import asyncio

import httpx

from ..models.vendor import Vendor
from ..utils.normalizer import normalize_phone


OVERPASS_URL = "https://overpass-api.de/api/interpreter"

# OSM tags for tourism/activity businesses
OSM_QUERIES = {
    "fishing": 'node["sport"="fishing"](around:{radius},{lat},{lng});'
               'node["leisure"="fishing"](around:{radius},{lat},{lng});'
               'node["shop"="fishing"](around:{radius},{lat},{lng});',
    "marina": 'node["leisure"="marina"](around:{radius},{lat},{lng});'
              'way["leisure"="marina"](around:{radius},{lat},{lng});',
    "tourism": 'node["tourism"~"attraction|information|camp_site"](around:{radius},{lat},{lng});',
    "boat_rental": 'node["amenity"="boat_rental"](around:{radius},{lat},{lng});'
                   'node["shop"="boat"](around:{radius},{lat},{lng});',
    "restaurant": 'node["amenity"="restaurant"]["cuisine"="seafood"](around:{radius},{lat},{lng});',
    "water_sport": 'node["sport"~"diving|surfing|sailing|kayak|canoe"](around:{radius},{lat},{lng});',
}


async def discover_from_osm(
    lat: float,
    lng: float,
    radius_meters: int = 50000,
    categories: list[str] | None = None,
) -> list[Vendor]:
    """
    Discover vendors from OpenStreetMap via Overpass API.

    Returns Vendor objects that can be merged with Google Places results.
    """
    if categories is None:
        categories = ["fishing", "marina", "tourism", "boat_rental", "water_sport"]

    # Build combined Overpass query
    query_parts = []
    for cat in categories:
        template = OSM_QUERIES.get(cat, "")
        if template:
            query_parts.append(template.format(
                radius=min(radius_meters, 50000),
                lat=lat,
                lng=lng,
            ))

    if not query_parts:
        return []

    overpass_query = f"""
    [out:json][timeout:25];
    (
        {"".join(query_parts)}
    );
    out body;
    """

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(OVERPASS_URL, data={"data": overpass_query})
            if resp.status_code != 200:
                return []

            data = resp.json()
            elements = data.get("elements", [])

            vendors: list[Vendor] = []
            for el in elements:
                tags = el.get("tags", {})
                name = tags.get("name", "")
                if not name or len(name) < 3:
                    continue

                phone_raw = tags.get("phone") or tags.get("contact:phone")
                website = tags.get("website") or tags.get("contact:website") or tags.get("url")
                email = tags.get("email") or tags.get("contact:email")

                # Determine category from OSM tags
                category = "other"
                if tags.get("sport") == "fishing" or tags.get("leisure") == "fishing":
                    category = "fishing"
                elif tags.get("leisure") == "marina":
                    category = "marina"
                elif tags.get("amenity") == "boat_rental":
                    category = "boat_rental"
                elif tags.get("amenity") == "restaurant":
                    category = "seafood_restaurant"
                elif tags.get("tourism"):
                    category = tags["tourism"]
                elif tags.get("sport"):
                    category = tags["sport"]

                vendors.append(Vendor(
                    name=name,
                    phone=normalize_phone(phone_raw),
                    website=website,
                    contact_email=email,
                    address=tags.get("addr:full", ""),
                    city=tags.get("addr:city", ""),
                    state=tags.get("addr:state", ""),
                    coordinates=(el.get("lat", 0), el.get("lon", 0)),
                    primary_category=category,
                    source="openstreetmap",
                    phases_completed=[1],
                ))

            return vendors

    except Exception:
        return []
