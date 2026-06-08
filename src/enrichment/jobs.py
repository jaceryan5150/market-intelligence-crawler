"""
Job posting detection — Indeed, LinkedIn Jobs, Glassdoor via Google search.

If a vendor is hiring for "reservation coordinator", "booking manager",
or "front desk" — they're literally trying to solve with headcount what
Market Intelligence Crawler solves with software. Second-hottest intent signal after FB Ads.

Uses Google search to find job postings across all major job boards
simultaneously (avoids per-site blocking issues).
"""

from __future__ import annotations

import asyncio
import re
from urllib.parse import quote_plus

import httpx
from bs4 import BeautifulSoup

from ..models.vendor import Vendor
from ..utils.headers import get_headers
from ..utils.throttle import Throttle


# Google search to find jobs across all boards at once
GOOGLE_JOBS_SEARCH = "https://www.google.com/search?q={query}"

# Job boards we look for in search results
JOB_BOARDS = ["indeed.com", "linkedin.com/jobs", "glassdoor.com", "ziprecruiter.com",
              "simplyhired.com", "careerbuilder.com", "monster.com"]

# Booking/reservation role keywords (the money signal)
BOOKING_KEYWORDS = [
    "reservation", "booking", "front desk", "guest services",
    "customer service", "office manager", "receptionist", "scheduler",
    "tour coordinator", "operations coordinator", "dispatch",
]

# General hiring keywords
HIRING_KEYWORDS = [
    "captain", "mate", "deckhand", "guide", "instructor",
    "server", "bartender", "cook", "chef", "manager",
]


async def check_job_postings(
    vendors: list[Vendor],
    max_concurrent: int = 5,
) -> dict[str, int]:
    """
    Search Google for vendor job postings across all major job boards.

    Faster and more reliable than hitting each job board directly.
    """
    throttle = Throttle(min_delay=2.0, max_delay=4.0)
    semaphore = asyncio.Semaphore(max_concurrent)
    stats = {"checked": 0, "hiring": 0, "booking_roles": 0, "platforms": {}, "errors": 0}

    searchable = [v for v in vendors if len(v.name.split()) >= 2]

    async def _check_one(vendor: Vendor) -> None:
        async with semaphore:
            stats["checked"] += 1
            try:
                await throttle.wait("google.com")
                result = await _search_jobs(vendor)
                if result.get("has_jobs"):
                    stats["hiring"] += 1
                    if "hiring" not in vendor.tech_stack:
                        vendor.tech_stack.append("hiring")
                    for board in result.get("boards", []):
                        stats["platforms"][board] = stats["platforms"].get(board, 0) + 1
                        if f"hiring_on:{board}" not in vendor.tech_stack:
                            vendor.tech_stack.append(f"hiring_on:{board}")
                if result.get("booking_role"):
                    stats["booking_roles"] += 1
                    if "hiring_booking_role" not in vendor.tech_stack:
                        vendor.tech_stack.append("hiring_booking_role")
            except Exception:
                stats["errors"] += 1

    tasks = [_check_one(v) for v in searchable]
    await asyncio.gather(*tasks)
    return stats


async def _search_jobs(vendor: Vendor) -> dict:
    """Search Google for vendor job postings."""
    # Search for jobs on all major boards simultaneously
    query = f'"{vendor.name}" jobs (site:indeed.com OR site:linkedin.com/jobs OR site:glassdoor.com)'
    url = GOOGLE_JOBS_SEARCH.format(query=quote_plus(query))

    try:
        async with httpx.AsyncClient(
            timeout=10.0,
            follow_redirects=True,
            headers=get_headers(),
        ) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return {"has_jobs": False}

            html = resp.text.lower()
            soup = BeautifulSoup(resp.text, "lxml")

            # Check which job boards appear in results
            found_boards: list[str] = []
            for board in JOB_BOARDS:
                if board in html:
                    board_name = board.split(".")[0]  # indeed, linkedin, glassdoor
                    if board_name not in found_boards:
                        found_boards.append(board_name)

            # Check for booking/reservation role keywords
            has_booking_role = any(kw in html for kw in BOOKING_KEYWORDS)

            # Check for general hiring
            has_general_hiring = any(kw in html for kw in HIRING_KEYWORDS)

            has_jobs = len(found_boards) > 0 or has_general_hiring

            return {
                "has_jobs": has_jobs,
                "boards": found_boards,
                "booking_role": has_booking_role,
                "general_hiring": has_general_hiring,
            }

    except Exception:
        return {"has_jobs": False}
