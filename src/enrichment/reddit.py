"""
Reddit API integration — authentic reputation signals.

Searches Reddit for vendor mentions in local and activity subreddits.
Gold mine for:
- Authentic recommendations ("anyone been to X?", "X was amazing")
- Complaints and pain points ("avoid X", "X overcharged us")
- Competitive comparisons ("X vs Y for fishing in Destin")
- Seasonal patterns ("best time to book X")

Uses Reddit's public JSON API (no OAuth required for search).
Rate limit: ~30 requests/minute for unauthenticated.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field

import httpx

from ..models.vendor import Vendor
from ..utils.headers import get_headers
from ..utils.throttle import Throttle


REDDIT_SEARCH_URL = "https://www.reddit.com/search.json"

# Subreddits relevant to tourism markets
MARKET_SUBREDDITS = {
    "destin": ["destin", "DestinFL", "FortWaltonBeach", "florida", "FishingFlorida"],
    "panama city beach": ["panamacitybeach", "PanamaCityBeach", "BayCounty", "florida"],
    "gulf shores": ["GulfShores", "OrangeBeach", "alabama"],
    "galveston": ["galveston", "texas", "HoustonFishing"],
    "key west": ["KeyWest", "floridakeys", "florida"],
    "myrtle beach": ["MyrtleBeach", "southcarolina"],
    "outer banks": ["OuterBanksNC", "obx", "northcarolina"],
    "hilton head": ["HiltonHead", "HiltonHeadIsland", "southcarolina"],
}

# Category-specific subreddits
CATEGORY_SUBREDDITS = {
    "fishing": ["Fishing", "FishingFlorida", "kayakfishing", "deepsea", "saltwaterfishing"],
    "kayak": ["kayaking", "Kayaking"],
    "snorkeling": ["snorkeling", "scuba"],
    "golf": ["golf"],
    "restaurant": ["FoodPorn", "restaurant"],
}


@dataclass
class RedditMention:
    """A Reddit mention of a vendor."""
    subreddit: str
    title: str
    text: str
    score: int
    num_comments: int
    url: str
    sentiment: str  # positive | negative | neutral
    created_utc: float


@dataclass
class RedditSignal:
    """Aggregated Reddit reputation signal for a vendor."""
    mention_count: int = 0
    total_score: int = 0  # Sum of upvotes across mentions
    positive_mentions: int = 0
    negative_mentions: int = 0
    top_subreddits: list[str] = field(default_factory=list)
    sample_titles: list[str] = field(default_factory=list)
    pain_points: list[str] = field(default_factory=list)
    praise_themes: list[str] = field(default_factory=list)


async def enrich_from_reddit(
    vendors: list[Vendor],
    market: str,
    max_concurrent: int = 2,
) -> dict[str, int]:
    """
    Search Reddit for vendor mentions.

    Updates vendor.pain_points, vendor.praise_themes, and
    adds reddit mention count to social_links.
    """
    throttle = Throttle(min_delay=2.0, max_delay=3.0)  # Reddit is ~30 req/min
    semaphore = asyncio.Semaphore(max_concurrent)
    stats = {"checked": 0, "found": 0, "total_mentions": 0, "errors": 0}

    # Only search vendors with distinctive enough names
    searchable = [v for v in vendors if _searchable_name(v)]

    async def _check_one(vendor: Vendor) -> None:
        async with semaphore:
            stats["checked"] += 1
            try:
                await throttle.wait("reddit.com")
                signal = await _search_reddit(vendor, market)
                if signal and signal.mention_count > 0:
                    stats["found"] += 1
                    stats["total_mentions"] += signal.mention_count
                    _apply_reddit_signal(vendor, signal)
            except Exception:
                stats["errors"] += 1

    tasks = [_check_one(v) for v in searchable]
    await asyncio.gather(*tasks)
    return stats


def _searchable_name(v: Vendor) -> bool:
    """Only search for vendors with distinctive names (avoid 'Beach Park')."""
    name = v.name.lower()
    generic = {"park", "beach", "pier", "boardwalk", "resort", "hotel", "motel",
               "condo", "rental", "museum", "center", "centre"}
    words = set(name.split())
    meaningful = words - generic - {"the", "a", "of", "at", "in"}
    return len(meaningful) >= 2


async def _search_reddit(vendor: Vendor, market: str) -> RedditSignal | None:
    """Search Reddit for mentions of a vendor."""
    signal = RedditSignal()
    query = f'"{vendor.name}"'  # Exact phrase match

    try:
        async with httpx.AsyncClient(
            timeout=10.0,
            headers={
                **get_headers(),
                "Accept": "application/json",
            },
        ) as client:
            params = {
                "q": query,
                "limit": 25,
                "sort": "relevance",
                "t": "all",  # All time
                "type": "link",
            }

            resp = await client.get(REDDIT_SEARCH_URL, params=params)
            if resp.status_code != 200:
                return None

            data = resp.json()
            posts = data.get("data", {}).get("children", [])

            for post in posts:
                p = post.get("data", {})
                title = p.get("title", "")
                selftext = p.get("selftext", "")
                full_text = f"{title} {selftext}".lower()

                # Verify the mention is actually about this vendor
                name_lower = vendor.name.lower()
                if name_lower not in full_text:
                    # Check for partial name match (at least 2 key words)
                    name_words = [w for w in name_lower.split() if len(w) > 3]
                    matches = sum(1 for w in name_words if w in full_text)
                    if matches < min(2, len(name_words)):
                        continue

                mention = RedditMention(
                    subreddit=p.get("subreddit", ""),
                    title=title[:120],
                    text=selftext[:300],
                    score=p.get("score", 0),
                    num_comments=p.get("num_comments", 0),
                    url=f"https://reddit.com{p.get('permalink', '')}",
                    sentiment=_classify_sentiment(full_text, name_lower),
                    created_utc=p.get("created_utc", 0),
                )

                signal.mention_count += 1
                signal.total_score += mention.score

                if mention.sentiment == "positive":
                    signal.positive_mentions += 1
                elif mention.sentiment == "negative":
                    signal.negative_mentions += 1

                if mention.subreddit not in signal.top_subreddits:
                    signal.top_subreddits.append(mention.subreddit)

                if len(signal.sample_titles) < 3:
                    signal.sample_titles.append(mention.title)

                # Extract pain points and praise
                _extract_themes(full_text, name_lower, signal)

    except Exception:
        return None

    return signal if signal.mention_count > 0 else None


def _classify_sentiment(text: str, vendor_name: str) -> str:
    """Simple keyword-based sentiment classification."""
    positive_signals = [
        "recommend", "amazing", "awesome", "best", "loved", "fantastic",
        "great experience", "worth it", "highly recommend", "go back",
        "10/10", "five star", "incredible", "excellent",
    ]
    negative_signals = [
        "avoid", "terrible", "worst", "scam", "rip off", "ripoff",
        "overpriced", "rude", "disappointed", "never again", "waste",
        "horrible", "don't go", "dont go", "stay away", "0/10",
    ]

    pos_count = sum(1 for s in positive_signals if s in text)
    neg_count = sum(1 for s in negative_signals if s in text)

    if neg_count > pos_count:
        return "negative"
    if pos_count > neg_count:
        return "positive"
    return "neutral"


def _extract_themes(text: str, vendor_name: str, signal: RedditSignal) -> None:
    """Extract pain points and praise themes from mention text."""
    pain_patterns = [
        r"(?:too|very|really|so)\s+(?:expensive|crowded|slow|dirty|rude)",
        r"(?:long|huge)\s+(?:wait|line|queue)",
        r"(?:cancel|cancelled|no[-\s]show)",
        r"(?:overcharged|hidden\s+fee|extra\s+charge)",
        r"(?:poor|bad|terrible)\s+(?:service|experience|communication)",
    ]
    praise_patterns = [
        r"(?:friendly|helpful|professional)\s+(?:staff|crew|captain|guide)",
        r"(?:clean|well[-\s]maintained|beautiful)\s+(?:boat|equipment|facility)",
        r"(?:great|amazing|best)\s+(?:experience|time|value|price)",
        r"(?:caught|saw)\s+(?:a lot|many|tons|plenty)",
        r"(?:kid|family)\s+friendly",
    ]

    for pattern in pain_patterns:
        if re.search(pattern, text):
            match = re.search(pattern, text).group(0)
            if match not in signal.pain_points and len(signal.pain_points) < 5:
                signal.pain_points.append(match)

    for pattern in praise_patterns:
        if re.search(pattern, text):
            match = re.search(pattern, text).group(0)
            if match not in signal.praise_themes and len(signal.praise_themes) < 5:
                signal.praise_themes.append(match)


def _apply_reddit_signal(vendor: Vendor, signal: RedditSignal) -> None:
    """Apply Reddit signal data to vendor record."""
    # Store mention count in social links
    vendor.social_links["reddit_mentions"] = str(signal.mention_count)

    # Pain points
    for pp in signal.pain_points:
        if pp not in vendor.pain_points:
            vendor.pain_points.append(pp)

    # Praise themes
    for pt in signal.praise_themes:
        if pt not in vendor.praise_themes:
            vendor.praise_themes.append(pt)

    # Rough sentiment score: positive% of total
    if signal.mention_count > 0:
        vendor.sentiment_score = round(
            signal.positive_mentions / signal.mention_count * 100, 1
        )
