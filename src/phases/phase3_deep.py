"""
Phase 3 — Deep Site Intelligence

Crawls vendor websites to extract:
- Pricing details
- Booking system detection (FareHarbor, Viator, Squarespace, etc.)
- Tech stack (GA, jQuery, WordPress, etc.)
- Social media links
- Contact info (email, owner name)
- Competitor platform presence

Respects robots.txt. Uses async with bounded concurrency.

Cost: HTTP requests only (no API costs)
Runtime: 10-20 minutes per market (throttled)
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field

import httpx
from bs4 import BeautifulSoup

from ..config import Config
from ..models.vendor import Vendor, PricingInfo
from ..utils.headers import get_headers
from ..utils.robots import can_crawl
from ..utils.throttle import Throttle


@dataclass
class Phase3Result:
    """Result of deep site intelligence scan."""
    vendors_enriched: int
    vendors_skipped: int
    errors: list[str]


# Booking platform detection patterns — comprehensive tour/activity/restaurant coverage
BOOKING_PLATFORMS = {
    # Tour & Activity OTAs
    "fareharbor": ["fareharbor.com", "fh-widget", "fareharbor", "fh-booking"],
    "viator": ["viator.com", "viator-widget", "partner.viator", "viator.tp"],
    "peek": ["peek.com", "peek-widget", "peekpro", "peek-book"],
    "rezdy": ["rezdy.com", "rezdy-widget", "rezdy-checkout"],
    "bookeo": ["bookeo.com", "bookeo-widget", "bookeo.js"],
    "checkfront": ["checkfront.com", "checkfront-widget", "checkfront.js"],
    "xola": ["xola.com", "xola-widget", "xola-checkout", "checkout.xola"],
    "bokun": ["bokun.io", "bokun-widget", "widgets.bokun", "bokunwidget"],
    "trekksoft": ["trekksoft.com", "trekksoft-widget"],
    "regiondo": ["regiondo.com", "regiondo-widget"],
    "beyonk": ["beyonk.com", "beyonk-widget"],
    "getmyboat": ["getmyboat.com"],
    "fishingbooker": ["fishingbooker.com", "fishingbooker-widget"],
    # General booking/scheduling
    "acuity": ["acuity.com", "acuityscheduling.com", "app.acuityscheduling"],
    "calendly": ["calendly.com", "calendly-inline-widget"],
    "square_appointments": ["squareup.com/appointments", "square-appointments"],
    "simplybook": ["simplybook.me", "simplybook-widget"],
    "setmore": ["setmore.com", "my.setmore"],
    # E-commerce / Website builders with booking
    "squarespace": ["squarespace.com", "squarespace-commerce", "static1.squarespace"],
    "shopify": ["shopify.com", "cdn.shopify", "myshopify.com"],
    "wix": ["wix.com", "wixsite.com", "parastorage.com"],
    "weebly": ["weebly.com", "editmysite.com"],
    "wordpress_woocommerce": ["woocommerce", "wc-bookings"],
    "godaddy": ["godaddy.com", "secureserver.net", "websites.godaddy"],
    # Restaurant-specific
    "opentable": ["opentable.com", "ot-widget", "opentable-widget", "reserve.opentable"],
    "resy": ["resy.com", "resy-widget"],
    "toast": ["toasttab.com", "toast-widget", "ws.toasttab"],
    "bentobox": ["bentobox.com", "getbento.com"],
    "yelp_reservations": ["yelp.com/reservations", "yelpreservations"],
    "tock": ["exploretock.com", "tock-widget"],
    # Spa/wellness (also tourism-adjacent)
    "mindbody": ["mindbodyonline.com", "healcode", "mindbody-widget"],
    "vagaro": ["vagaro.com", "vagaro-widget"],
}

# Tech stack detection patterns
TECH_PATTERNS = {
    # Analytics & Ads (intent signals — spending money on customer acquisition)
    "google_analytics": ["google-analytics.com", "gtag", "ga.js", "analytics.js", "googletagmanager"],
    "google_ads": ["googleads.g.doubleclick", "googlesyndication", "adservice.google"],
    "facebook_pixel": ["connect.facebook.net", "fbq(", "facebook-pixel"],
    "tiktok_pixel": ["analytics.tiktok.com", "ttq.load"],
    "hotjar": ["hotjar.com", "hj.js"],
    # Email marketing (has customer list + invests in retention)
    "mailchimp": ["mailchimp.com", "list-manage.com", "mc.us", "chimpstatic.com"],
    "constant_contact": ["constantcontact.com", "ctctcdn.com", "ctct.com"],
    "klaviyo": ["klaviyo.com", "klviyo.com", "a.]klaviyo"],
    "hubspot": ["hubspot.com", "hs-scripts.com", "hbspt.forms", "hs-analytics"],
    "sendgrid": ["sendgrid.com", "sendgrid.net"],
    "mailerlite": ["mailerlite.com", "ml.webforms"],
    "convertkit": ["convertkit.com", "ck.page"],
    "activecampaign": ["activecampaign.com", "trackcmp.net"],
    # Frameworks
    "jquery": ["jquery.min.js", "jquery-"],
    "react": ["react.production.min", "react-dom"],
    "wordpress": ["wp-content", "wp-includes"],
    "bootstrap": ["bootstrap.min"],
    "tailwind": ["tailwindcss"],
    "cloudflare": ["cdnjs.cloudflare.com", "cloudflare-static"],
    # Payment processing (already have a payment solution)
    "stripe": ["js.stripe.com", "stripe.com/v3"],
    "paypal": ["paypal.com/sdk", "paypalobjects.com"],
    "square_payments": ["squareup.com/payments", "web.squarecdn.com"],
}

# Social media patterns
SOCIAL_PATTERNS = {
    "instagram": r'(?:instagram\.com|instagr\.am)/([a-zA-Z0-9_.]+)',
    "facebook": r'facebook\.com/([a-zA-Z0-9.]+)',
    "youtube": r'youtube\.com/(?:channel|c|@|user)/([a-zA-Z0-9_-]+)',
    "tiktok": r'tiktok\.com/@([a-zA-Z0-9_.]+)',
    "twitter": r'(?:twitter\.com|x\.com)/([a-zA-Z0-9_]+)',
    "linkedin": r'linkedin\.com/(?:company|in)/([a-zA-Z0-9_-]+)',
    "pinterest": r'pinterest\.com/([a-zA-Z0-9_]+)',
    "tripadvisor": r'tripadvisor\.com/(?:Attraction_Review|Restaurant_Review)[^"\'>\s]*',
}

# Price extraction patterns (expanded for better coverage)
PRICE_PATTERNS = [
    # Per-person patterns
    r'\$(\d{1,4}(?:,\d{3})*(?:\.\d{2})?)\s*(?:per\s+person|/person|pp|per\s+guest|/guest|per\s+angler)',
    # Per-group patterns
    r'\$(\d{1,4}(?:,\d{3})*(?:\.\d{2})?)\s*(?:per\s+group|/group|per\s+trip|/trip|per\s+boat|/boat|per\s+charter|flat\s+rate)',
    # "From" / "Starting at" patterns
    r'(?:from|starting\s+at|prices?\s+start|rates?\s+start|as\s+low\s+as)\s*\$(\d{1,4}(?:,\d{3})*(?:\.\d{2})?)',
    # Price ranges: $100-$500
    r'\$(\d{1,4}(?:,\d{3})*(?:\.\d{2})?)\s*[-–—to]+\s*\$(\d{1,4}(?:,\d{3})*(?:\.\d{2})?)',
    # "Half day: $400" / "Full day: $800" patterns
    r'(?:half\s+day|4\s*hr|4\s*hour)\s*[:\-]?\s*\$(\d{1,4}(?:,\d{3})*(?:\.\d{2})?)',
    r'(?:full\s+day|8\s*hr|8\s*hour)\s*[:\-]?\s*\$(\d{1,4}(?:,\d{3})*(?:\.\d{2})?)',
    # Simple price followed by "hour" / "hours"
    r'\$(\d{1,4}(?:,\d{3})*(?:\.\d{2})?)\s*/?\s*(?:hr|hour)',
    # Booking/reservation price
    r'(?:book\s+(?:now|today|for)|reserve\s+for)\s*\$(\d{1,4}(?:,\d{3})*(?:\.\d{2})?)',
]


async def enrich_vendors(
    vendors: list[Vendor],
    config: Config,
) -> Phase3Result:
    """
    Crawl vendor websites and enrich with deep intelligence.

    Optimized pipeline with 3 phases:
    Phase A (Fast, parallel HTTP): Website crawl, categorizer, Yelp, DBPR,
        Reddit, WHOIS, Indeed, BBB — all run with high concurrency
    Phase B (Parallel browsers): Sunbiz, USCG, FB Ads run in PARALLEL
        browser instances (was sequential — 3x speedup)
    Phase C (Quick finishers): Marina discovery, LinkedIn, PageSpeed, thumbnails

    Smart skip: vendors scoring < 25 after Phase A skip expensive browser steps.
    """
    from ..enrichment.categorizer import verify_categories
    from ..enrichment.yelp import enrich_from_yelp
    from ..enrichment.marina import enrich_with_marina_data
    from ..enrichment.sunbiz import enrich_from_sunbiz
    from ..enrichment.uscg import check_vessel_documentation
    from ..enrichment.reddit import enrich_from_reddit
    from ..enrichment.pagespeed import check_pagespeed
    from ..enrichment.domain import check_domain_age
    from ..enrichment.fb_ads import check_facebook_ads
    from ..enrichment.jobs import check_job_postings
    from ..enrichment.bbb import check_bbb
    from ..enrichment.scorer import compute_score
    from ..enrichment.competitor_pricing import estimate_competitor_costs
    from ..enrichment.email_finder import find_missing_emails
    from ..enrichment.ssl_cert import check_ssl_certs
    from ..enrichment.wayback import check_wayback_history
    from ..enrichment.autocomplete import check_autocomplete_signals
    from ..enrichment.legitimacy import compute_legitimacy_scores
    from ..enrichment.website_finder import find_missing_websites
    from ..enrichment.seasonal import analyze_seasonal_demand
    from ..enrichment.hunter import enrich_emails_hunter

    import os

    throttle = Throttle(
        min_delay=config.crawler.request_delay_min,
        max_delay=config.crawler.request_delay_max,
    )

    enriched = 0
    skipped = 0
    errors: list[str] = []

    print(f"\n  ═══ PHASE A: Fast parallel HTTP enrichment ═══\n")

    # --- A0: Find websites for vendors missing them (Yelp/OSM discoveries) ---
    no_website = sum(1 for v in vendors if not v.website)
    if no_website > 0:
        print(f"  🔎 Finding websites for {no_website} vendors via Google search...")
        ws_stats = await find_missing_websites(vendors)
        print(f"  ✅ Websites: {ws_stats['found']}/{ws_stats['checked']} found via Google")

    # --- A1: Website crawl (high concurrency) ---
    crawlable = [v for v in vendors if v.website]
    print(f"  🌐 Crawling {len(crawlable)} vendor websites...")

    semaphore = asyncio.Semaphore(10)  # Increased from 5 to 10

    async def _enrich_one(vendor: Vendor) -> None:
        nonlocal enriched, skipped
        async with semaphore:
            try:
                await throttle.wait(vendor.website)
                success = await _crawl_vendor_site(vendor)
                if success:
                    enriched += 1
                else:
                    skipped += 1
            except Exception as e:
                errors.append(f"Error crawling {vendor.name}: {e}")
                skipped += 1

    tasks = [_enrich_one(v) for v in crawlable]
    await asyncio.gather(*tasks)
    print(f"  ✅ Website crawl: {enriched} enriched, {skipped} skipped")

    # --- A2: AI Category Verification ---
    print(f"  🏷️  Verifying categories ({len(vendors)} vendors)...")
    cat_stats = await verify_categories(vendors, config)
    if not cat_stats.get("skipped_no_key"):
        print(f"  ✅ Categories: {cat_stats['corrected']} corrected, {cat_stats['flagged_non_tourism']} non-tourism")

    # --- A3-A7: Run fast HTTP sources in PARALLEL ---
    yelp_key = os.getenv("YELP_API_KEY", "")
    google_key = os.getenv("GOOGLE_PLACES_API_KEY", "")
    market_name = vendors[0].city if vendors else ""

    print(f"  ⚡ Running 9 enrichment sources in parallel...")

    parallel_results = await asyncio.gather(
        enrich_from_yelp(vendors, yelp_key) if yelp_key else _noop({"skipped": True}),
        enrich_from_reddit(vendors, market_name),
        check_domain_age(vendors),
        check_job_postings(vendors),
        check_bbb(vendors),
        find_missing_emails(vendors),
        check_ssl_certs(vendors),
        check_wayback_history(vendors),
        check_autocomplete_signals(vendors),
        return_exceptions=True,
    )

    labels = ["Yelp", "Reddit", "Domain age", "Jobs (Indeed/LI/GD)", "BBB",
              "Email finder", "SSL certs", "Wayback Machine", "Google Autocomplete"]
    for label, result in zip(labels, parallel_results):
        if isinstance(result, Exception):
            print(f"  ⚠️  {label}: error — {result}")
        elif isinstance(result, dict):
            if result.get("skipped"):
                continue
            if "matched" in result:
                print(f"  ✅ {label}: {result['matched']}/{result.get('checked',0)} matched")
            elif "hiring" in result:
                boards = result.get("platforms", {})
                board_str = ", ".join(f"{k}:{v}" for k, v in boards.items()) if boards else "none"
                print(f"  ✅ {label}: {result['hiring']} hiring ({board_str}), {result.get('booking_roles',0)} booking roles")
            elif "has_ssl" in result:
                print(f"  ✅ {label}: {result['has_ssl']} with SSL, {result.get('no_ssl',0)} without")
            elif "has_signals" in result:
                print(f"  ✅ {label}: {result['has_signals']} with signals, {result.get('booking_demand',0)} booking demand")
            elif "avg_age_years" in result:
                print(f"  ✅ {label}: {result['found']}/{result.get('checked',0)} found, avg {result.get('avg_age_years',0)} years")
            elif "found" in result:
                print(f"  ✅ {label}: {result['found']}/{result.get('checked',0)} found")
            elif "accredited" in result:
                print(f"  ✅ {label}: {result['found']}/{result.get('checked',0)}, {result['accredited']} accredited")

    # --- Smart skip: compute preliminary scores and filter cold leads ---
    for v in vendors:
        v.opportunity_score = compute_score(v)
    hot_warm = [v for v in vendors if v.opportunity_score >= 25]
    cold = len(vendors) - len(hot_warm)
    print(f"\n  ═══ PHASE B: Parallel browser enrichment ({len(hot_warm)} vendors, {cold} cold skipped) ═══\n")

    # --- B1-B3: Run browser-based sources in PARALLEL ---
    # Each gets its own browser instance — no conflicts
    # FB Ads disabled — Facebook blocks all automated access to Ad Library
    # (returns 403 with empty body). Needs Meta Ads API token for real access.
    # The Google Ads detection in tech_stack (google_ads) is the working alternative.
    print(f"  ⚡ Running Sunbiz + USCG in parallel browsers...")

    browser_results = await asyncio.gather(
        enrich_from_sunbiz(hot_warm),
        check_vessel_documentation(hot_warm),
        return_exceptions=True,
    )

    browser_labels = ["Corporate records", "USCG vessels"]
    for label, result in zip(browser_labels, browser_results):
        if isinstance(result, Exception):
            print(f"  ⚠️  {label}: error — {result}")
        elif isinstance(result, dict):
            if "found" in result and "vessels" in result:
                print(f"  ✅ {label}: {result['found']} operators, {result['vessels']} vessels")
            elif "found" in result:
                print(f"  ✅ {label}: {result['found']}/{result.get('checked',0)} found")
            elif "running_ads" in result:
                print(f"  ✅ {label}: {result['running_ads']}/{result.get('checked',0)} running ads")

    print(f"\n  ═══ PHASE C: Quick finishers ═══\n")

    # --- C1: Marina discovery + satellite thumbnails (quick API calls) ---
    print(f"  🚢 Discovering marinas + generating satellite maps...")
    marina_stats = await enrich_with_marina_data(vendors, market_name, config)
    print(f"  ✅ Marinas: {marina_stats.marinas_found} found, {marina_stats.vendors_mapped} mapped, {marina_stats.thumbnails_generated} thumbnails")

    # --- C2: PageSpeed (if enabled) ---
    if google_key:
        print(f"  🚀 Scoring website performance...")
        ps_stats = await check_pagespeed(vendors, google_key)
        print(f"  ✅ PageSpeed: {ps_stats['scored']}/{ps_stats['checked']} scored")

    # --- C3: Competitor pricing undercut analysis ---
    print(f"  💰 Calculating competitor platform costs...")
    pricing_stats = estimate_competitor_costs(vendors)
    print(f"  ✅ Pricing: {pricing_stats['calculated']} vendors analyzed, {pricing_stats['with_savings']} with savings vs Market Intelligence Crawler")

    # --- C6: Seasonal demand timing ---
    print(f"  📅 Analyzing seasonal demand patterns...")
    seasonal_stats = await analyze_seasonal_demand(vendors, market_name, "fishing")
    peak = ", ".join(seasonal_stats.get("peak_months", []))
    outreach = ", ".join(seasonal_stats.get("outreach_months", []))
    print(f"  ✅ Seasonal: peak={peak}, outreach window={outreach}")
    if seasonal_stats.get("notes"):
        print(f"     {seasonal_stats['notes']}")

    # Final score recompute with all data
    for v in vendors:
        v.opportunity_score = compute_score(v)

    # --- Legitimacy score + urgent opportunity flag ---
    print(f"  🏅 Computing legitimacy scores + urgent opportunity flags...")
    leg_stats = compute_legitimacy_scores(vendors)
    print(f"  ✅ Legitimacy: avg {leg_stats['avg_score']}/13, {leg_stats['high_trust']} high-trust (≥9)")
    print(f"  🔥 Urgent opportunities: {leg_stats['urgent']} vendors (demand signal + no booking)")

    # Mark Phase 3 complete
    for v in crawlable:
        if 3 not in v.phases_completed:
            v.phases_completed.append(3)

    return Phase3Result(enriched, skipped, errors)


async def _noop(result: dict) -> dict:
    """No-op coroutine that returns a dict."""
    return result


async def _crawl_vendor_site(vendor: Vendor) -> bool:
    """Crawl a single vendor website. Returns True if successful."""
    url = vendor.website
    if not url:
        return False

    # Ensure URL has scheme
    if not url.startswith("http"):
        url = f"https://{url}"

    # Check robots.txt
    if not await can_crawl(url):
        return False

    try:
        async with httpx.AsyncClient(
            timeout=10.0,
            follow_redirects=True,
            headers=get_headers(),
        ) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return False

            html = resp.text
            soup = BeautifulSoup(html, "lxml")

            # Extract everything
            _detect_booking_platform(vendor, html)
            _detect_tech_stack(vendor, html)
            _extract_social_links(vendor, html)
            _extract_pricing(vendor, soup, html)
            _extract_contact_info(vendor, soup)
            _extract_schema_org(vendor, soup)
            _extract_meta_tags(vendor, soup)

            # Fetch sitemap.xml (separate request, best effort)
            await _fetch_sitemap(vendor, url, client)

            # Crawl subpages for pricing, owner, contact (best effort)
            await _crawl_subpages(vendor, url, client)

            return True

    except Exception:
        return False


def _detect_booking_platform(vendor: Vendor, html: str) -> None:
    """Detect which booking platform (if any) the vendor uses."""
    html_lower = html.lower()
    for platform, patterns in BOOKING_PLATFORMS.items():
        if any(p in html_lower for p in patterns):
            vendor.has_online_booking = True
            vendor.booking_platform = platform
            return


def _detect_tech_stack(vendor: Vendor, html: str) -> None:
    """Detect tech stack from script tags and patterns."""
    html_lower = html.lower()
    for tech, patterns in TECH_PATTERNS.items():
        if any(p in html_lower for p in patterns):
            if tech not in vendor.tech_stack:
                vendor.tech_stack.append(tech)


def _extract_social_links(vendor: Vendor, html: str) -> None:
    """Extract social media profile links."""
    for platform, pattern in SOCIAL_PATTERNS.items():
        match = re.search(pattern, html, re.IGNORECASE)
        if match:
            handle = match.group(1)
            # Skip generic/share links
            if handle.lower() not in ("share", "sharer", "intent", "dialog"):
                if platform == "instagram":
                    vendor.social_links[platform] = f"https://instagram.com/{handle}"
                elif platform == "facebook":
                    vendor.social_links[platform] = f"https://facebook.com/{handle}"
                elif platform == "youtube":
                    vendor.social_links[platform] = f"https://youtube.com/@{handle}"
                elif platform == "tiktok":
                    vendor.social_links[platform] = f"https://tiktok.com/@{handle}"
                elif platform == "twitter":
                    vendor.social_links[platform] = f"https://x.com/{handle}"


def _extract_pricing(vendor: Vendor, soup: BeautifulSoup, html: str) -> None:
    """Extract pricing from page content."""
    if vendor.pricing and vendor.pricing.source == "website":
        return  # Already have website pricing

    text = soup.get_text(separator=" ", strip=True)

    for pattern in PRICE_PATTERNS:
        matches = re.findall(pattern, text, re.IGNORECASE)
        if matches:
            prices = []
            for match in matches:
                if isinstance(match, tuple):
                    prices.extend(float(p.replace(",", "")) for p in match if p)
                else:
                    prices.append(float(match.replace(",", "")))

            if prices:
                # Determine price unit
                unit = "per_person"
                if re.search(r'per\s+group|/group|per\s+trip|flat\s+rate', text, re.IGNORECASE):
                    unit = "per_group"

                vendor.pricing = PricingInfo(
                    min_price=min(prices),
                    max_price=max(prices),
                    price_unit=unit,
                    source="website",
                )
                return


def _extract_contact_info(vendor: Vendor, soup: BeautifulSoup) -> None:
    """Extract email and owner name from the page."""
    text = soup.get_text(separator=" ", strip=True)

    # Email
    if not vendor.contact_email:
        email_match = re.search(
            r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}',
            text,
        )
        if email_match:
            email = email_match.group(0).lower()
            # Skip common non-contact emails
            skip = ["noreply", "no-reply", "support@", "info@example", "email@example"]
            if not any(s in email for s in skip):
                vendor.contact_email = email

    # Owner/captain name — expanded patterns
    if not vendor.owner_name:
        name_patterns = [
            # Direct title patterns
            r'(?:captain|capt\.?)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})',
            r'(?:owner|founded\s+by|operated\s+by|run\s+by|owned\s+by|started\s+by)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})',
            # "Meet" / "About" patterns
            r'(?:meet|about)\s+(?:your\s+)?(?:captain|guide|host|owner|chef)\s*[:\-]?\s*([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})',
            # "I'm / My name is" patterns (About Us pages)
            r"(?:I'm|I am|my name is|hi,?\s+i'm)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)",
            # Copyright owner pattern: "© 2024 John Smith"
            r'©\s*\d{4}\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})',
            # "Contact: John Smith" or "Manager: Jane Doe"
            r'(?:contact|manager|director|proprietor|president|ceo)\s*[:\-]\s*([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})',
        ]
        for pattern in name_patterns:
            match = re.search(pattern, text)
            if match:
                name = match.group(1).strip()
                # Filter out common false positives
                false_pos = {"the", "our", "your", "this", "that", "with", "from",
                             "beach", "gulf", "ocean", "water", "fish", "boat",
                             "monday", "tuesday", "wednesday", "thursday", "friday",
                             "january", "february", "march", "april"}
                if name.lower().split()[0] not in false_pos and len(name) >= 4:
                    vendor.owner_name = name
                    break


def _extract_schema_org(vendor: Vendor, soup: BeautifulSoup) -> None:
    """Extract Schema.org structured data (JSON-LD) from the page."""
    import json as _json

    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = _json.loads(script.string)
            if isinstance(data, list):
                data = data[0] if data else {}

            schema_type = data.get("@type", "")

            # LocalBusiness / Organization schema
            if schema_type in ("LocalBusiness", "Organization", "TouristAttraction",
                               "Restaurant", "FoodEstablishment", "SportsActivityLocation",
                               "BoatTrip", "TravelAgency"):
                if "schema_org" not in vendor.tech_stack:
                    vendor.tech_stack.append("schema_org")

                # Extract verified pricing from Offer schema
                offers = data.get("makesOffer", data.get("offers", []))
                if isinstance(offers, dict):
                    offers = [offers]
                for offer in offers if isinstance(offers, list) else []:
                    price = offer.get("price") or offer.get("lowPrice")
                    if price and not vendor.pricing:
                        from ..models.vendor import PricingInfo
                        try:
                            vendor.pricing = PricingInfo(
                                min_price=float(price),
                                max_price=float(offer.get("highPrice", price)),
                                price_unit="per_person",
                                source="schema_org",
                            )
                        except (ValueError, TypeError):
                            pass

                # Extract aggregate rating
                agg = data.get("aggregateRating", {})
                if agg and not vendor.google_rating:
                    try:
                        vendor.google_rating = float(agg.get("ratingValue", 0))
                        vendor.review_count = int(agg.get("reviewCount", 0))
                    except (ValueError, TypeError):
                        pass

                # Extract owner/founder
                founder = data.get("founder", data.get("employee", {}))
                if isinstance(founder, dict) and not vendor.owner_name:
                    vendor.owner_name = founder.get("name", "")

        except Exception:
            continue


def _extract_meta_tags(vendor: Vendor, soup: BeautifulSoup) -> None:
    """Extract meta tags for business description and digital maturity signals."""
    # OG tags (social media optimization = more digitally mature)
    og_title = soup.find("meta", property="og:title")
    og_desc = soup.find("meta", property="og:description")
    og_image = soup.find("meta", property="og:image")

    if og_title and og_desc and og_image:
        if "has_og_tags" not in vendor.tech_stack:
            vendor.tech_stack.append("has_og_tags")

    # Favicon check
    favicon = soup.find("link", rel=lambda x: x and "icon" in x.lower() if isinstance(x, str) else
                         any("icon" in v.lower() for v in x) if isinstance(x, list) else False)
    if favicon:
        if "has_favicon" not in vendor.tech_stack:
            vendor.tech_stack.append("has_favicon")

    # Meta description
    meta_desc = soup.find("meta", attrs={"name": "description"})
    if meta_desc and meta_desc.get("content"):
        desc = meta_desc["content"][:200]
        if not vendor.social_links.get("meta_description"):
            vendor.social_links["meta_description"] = desc


async def _fetch_sitemap(vendor: Vendor, base_url: str, client: httpx.AsyncClient) -> None:
    """Fetch and analyze sitemap.xml for booking pages and site size."""
    from urllib.parse import urlparse
    parsed = urlparse(base_url)
    sitemap_url = f"{parsed.scheme}://{parsed.netloc}/sitemap.xml"

    try:
        resp = await client.get(sitemap_url, timeout=5.0)
        if resp.status_code != 200:
            return

        text = resp.text.lower()
        urls = re.findall(r"<loc>(.*?)</loc>", text)
        page_count = len(urls)

        if page_count > 0:
            vendor.social_links["sitemap_pages"] = str(page_count)

            # Check for booking/reservation pages
            booking_urls = [u for u in urls if any(kw in u for kw in
                ["book", "reserv", "checkout", "cart", "schedule", "appointment"])]
            if booking_urls:
                vendor.social_links["has_booking_page"] = "true"
                vendor.social_links["booking_page_url"] = booking_urls[0]
            else:
                vendor.social_links["has_booking_page"] = "false"

    except Exception:
        pass


async def _crawl_subpages(vendor: Vendor, base_url: str, client: httpx.AsyncClient) -> None:
    """
    Follow key internal links to find pricing, booking, and about pages.
    Only crawls 3-4 pages max per vendor to stay fast.
    """
    from urllib.parse import urljoin, urlparse

    # Pages we care about — ordered by value
    target_paths = [
        # Booking/rates pages (highest value)
        "book", "booking", "reserve", "reservation", "rates", "prices",
        "pricing", "packages", "trips", "charters", "tours", "schedule",
        # About pages (owner names)
        "about", "about-us", "our-story", "our-team", "meet-the-team",
        "captain", "crew", "staff",
        # Contact pages (email, phone)
        "contact", "contact-us",
    ]

    try:
        # Get all internal links from the homepage
        resp = await client.get(base_url, timeout=5.0)
        if resp.status_code != 200:
            return

        soup = BeautifulSoup(resp.text, "lxml")
        parsed_base = urlparse(base_url)
        base_domain = parsed_base.netloc

        # Find links matching our target paths
        found_links: list[str] = []
        for a in soup.find_all("a", href=True):
            href = a["href"].lower()
            full_url = urljoin(base_url, a["href"])

            # Must be same domain
            if urlparse(full_url).netloc != base_domain:
                continue

            for target in target_paths:
                if target in href and full_url not in found_links:
                    found_links.append(full_url)
                    break

            if len(found_links) >= 4:  # Max 4 subpages
                break

        # Crawl each found subpage
        for link in found_links:
            try:
                sub_resp = await client.get(link, timeout=5.0)
                if sub_resp.status_code != 200:
                    continue

                sub_soup = BeautifulSoup(sub_resp.text, "lxml")
                sub_html = sub_resp.text

                # Extract pricing from subpage
                _extract_pricing(vendor, sub_soup, sub_html)

                # Extract contact info from subpage
                _extract_contact_info(vendor, sub_soup)

                # Extract schema from subpage
                _extract_schema_org(vendor, sub_soup)

            except Exception:
                continue

    except Exception:
        pass
