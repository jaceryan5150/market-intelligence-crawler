"""
Market Intelligence Dashboard — full enrichment data as an interactive report.

Layout:
1. Market Overview — KPIs, category breakdown, entity status, platform distribution
2. Competitive Landscape — booking platforms chart, tech stack, social reach
3. Reputation Intel — Reddit sentiment, praise/pain themes
4. Vendor Table — all columns sortable, text filter, tier filter, CSV export
5. Vendor Detail — click any row for full drill-down with tabbed sections
"""

from __future__ import annotations

import json
from pathlib import Path

from jinja2 import Template

from ..models.market import MarketReport


def generate_html_report(report: MarketReport, output_path: Path) -> Path:
    """Render market intelligence dashboard."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Pre-compute aggregates for the dashboard
    vendors = report.vendors
    total = len(vendors)

    # Booking platforms
    platforms: dict[str, int] = {}
    for v in vendors:
        if v.booking_platform:
            platforms[v.booking_platform] = platforms.get(v.booking_platform, 0) + 1
    no_booking = sum(1 for v in vendors if not v.has_online_booking)

    # Categories
    categories: dict[str, int] = {}
    for v in vendors:
        cat = v.primary_category or "uncategorized"
        categories[cat] = categories.get(cat, 0) + 1

    # Entity statuses
    entity_statuses: dict[str, int] = {}
    for v in vendors:
        if v.license_status:
            entity_statuses[v.license_status] = entity_statuses.get(v.license_status, 0) + 1

    # Tech stack
    tech: dict[str, int] = {}
    for v in vendors:
        for t in v.tech_stack:
            tech[t] = tech.get(t, 0) + 1

    # Social coverage
    has_instagram = sum(1 for v in vendors if v.social_links.get("instagram"))
    has_facebook = sum(1 for v in vendors if v.social_links.get("facebook"))
    has_yelp_link = sum(1 for v in vendors if v.social_links.get("yelp"))
    has_tiktok = sum(1 for v in vendors if v.social_links.get("tiktok"))
    has_youtube = sum(1 for v in vendors if v.social_links.get("youtube"))

    # Reddit
    reddit_vendors = [v for v in vendors if v.social_links.get("reddit_mentions")]
    total_reddit_mentions = sum(int(v.social_links.get("reddit_mentions", 0)) for v in vendors)
    praise_vendors = [v for v in vendors if v.praise_themes]
    pain_vendors = [v for v in vendors if v.pain_points]

    # USCG
    vessel_vendors = sum(1 for v in vendors if any("vessel:" in s for s in v.subcategories))

    # Emails and owners
    has_email = sum(1 for v in vendors if v.contact_email)
    has_owner = sum(1 for v in vendors if v.owner_name)
    has_dba = sum(1 for v in vendors if v.dba_name)
    has_pricing = sum(1 for v in vendors if v.pricing)

    # Intent signals from tech_stack tags
    has_fb_ads = sum(1 for v in vendors if "running_fb_ads" in v.tech_stack)
    email_mktg_tools = ["mailchimp", "constant_contact", "klaviyo", "hubspot", "sendgrid", "mailerlite", "convertkit", "activecampaign"]
    has_email_mktg = sum(1 for v in vendors if any(t in v.tech_stack for t in email_mktg_tools))
    has_stripe = sum(1 for v in vendors if "stripe" in v.tech_stack)
    has_paypal = sum(1 for v in vendors if "paypal" in v.tech_stack)

    # FB Ads + No Booking = hottest leads
    fb_no_booking = sum(1 for v in vendors if "running_fb_ads" in v.tech_stack and not v.has_online_booking)

    # Marina data
    vendors_with_marina = sum(1 for v in vendors if v.social_links.get("marina_name"))
    vendors_with_thumbnail = sum(1 for v in vendors if v.social_links.get("map_thumbnail"))

    # Serialize vendors to JSON for the JS table — extract ALL embedded tags
    vendor_json = []
    for v in vendors:
        # Extract vessel names from subcategories
        vessels = [s.replace("vessel:", "") for s in v.subcategories if s.startswith("vessel:")]
        yelp_cats = [s for s in v.subcategories if not s.startswith("vessel:")]

        # Extract domain age from tech_stack
        domain_age = None
        for t in v.tech_stack:
            if t.startswith("domain_age:"):
                domain_age = t.replace("domain_age:", "")
                break

        # Extract pagespeed from tech_stack
        pagespeed = None
        for t in v.tech_stack:
            if t.startswith("pagespeed:"):
                pagespeed = int(t.replace("pagespeed:", ""))
                break

        # Separate real tech stack from signal tags
        signal_tags = {"running_fb_ads", "mailchimp", "constant_contact", "klaviyo",
                       "hubspot", "sendgrid", "mailerlite", "convertkit", "activecampaign",
                       "stripe", "paypal", "square_payments"}
        pure_tech = [t for t in v.tech_stack if t not in signal_tags and ":" not in t]
        email_tools = [t for t in v.tech_stack if t in email_mktg_tools]
        payment_tools = [t for t in v.tech_stack if t in {"stripe", "paypal", "square_payments"}]

        vd = {
            "name": v.name,
            "city": v.city,
            "state": v.state,
            "county": v.county or "",
            "category": v.primary_category,
            "score": v.opportunity_score,
            "rating": v.google_rating,
            "reviews": v.review_count or 0,
            "phone": v.phone or "",
            "email": v.contact_email or "",
            "website": v.website or "",
            "owner": v.owner_name or "",
            "dba": v.dba_name or "",
            "entityStatus": v.license_status or "",
            "regDate": v.registration_date or "",
            "booking": v.has_online_booking,
            "platform": v.booking_platform or "",
            # Intent signals (broken out from tech_stack)
            "runningFbAds": "running_fb_ads" in v.tech_stack,
            "emailMarketing": email_tools,
            "paymentProcessors": payment_tools,
            "domainAge": domain_age,
            "pagespeed": pagespeed,
            # USCG vessels (broken out from subcategories)
            "vessels": vessels,
            # Clean categories
            "techStack": pure_tech,
            "yelpCategories": yelp_cats,
            # Social
            "social": v.social_links,
            "tangentialTags": v.tangential_tags,
            # Reputation
            "sentiment": v.sentiment_score,
            "praise": v.praise_themes,
            "pain": v.pain_points,
            "redditMentions": int(v.social_links.get("reddit_mentions", 0)),
            # Marina + Map
            "marinaName": v.social_links.get("marina_name", ""),
            "marinaDistance": v.social_links.get("marina_distance_mi", ""),
            "marinaAddress": v.social_links.get("marina_address", ""),
            "marinaPhone": v.social_links.get("marina_phone", ""),
            "mapThumbnail": v.social_links.get("map_thumbnail", ""),
            "lat": v.coordinates[0] if v.coordinates else None,
            "lng": v.coordinates[1] if v.coordinates else None,
            # New signals
            "legitimacyScore": int(v.social_links.get("legitimacy_score", "0")),
            "legitimacyBreakdown": v.social_links.get("legitimacy_breakdown", ""),
            "urgentOpportunity": v.social_links.get("urgent_opportunity") == "true",
            "urgentReasons": v.social_links.get("urgent_reasons", ""),
            "emailSource": v.social_links.get("email_source", ""),
            "emailConfidence": v.social_links.get("email_confidence", ""),
            "autocomplete": v.social_links.get("autocomplete", ""),
            "sitemapPages": v.social_links.get("sitemap_pages", ""),
            "hasBookingPage": v.social_links.get("has_booking_page", ""),
            "bookingPageUrl": v.social_links.get("booking_page_url", ""),
            "metaDescription": v.social_links.get("meta_description", ""),
            "waybackFirstSeen": v.social_links.get("wayback_first_seen", ""),
            "waybackAge": v.social_links.get("wayback_age_years", ""),
            "competitorCost": v.social_links.get("competitor_annual_cost", ""),
            "marketintelCost": v.social_links.get("marketintel_annual_cost", ""),
            "annualSavings": v.social_links.get("annual_savings", ""),
            "costBreakdown": v.social_links.get("cost_breakdown", ""),
            "peakMonths": v.social_links.get("peak_months", ""),
            "outreachMonths": v.social_links.get("outreach_months", ""),
            "emailProvider": next((t.split(":")[1] for t in v.tech_stack if t.startswith("email_provider:")), ""),
            "sslStatus": "yes" if "has_ssl" in v.tech_stack else "no" if "no_ssl" in v.tech_stack else "",
            "sslIssuer": next((t.split(":")[1] for t in v.tech_stack if t.startswith("ssl:")), ""),
            "hasSchemaOrg": "schema_org" in v.tech_stack,
            "hasOgTags": "has_og_tags" in v.tech_stack,
            "hasFavicon": "has_favicon" in v.tech_stack,
            "isHiring": "hiring" in v.tech_stack,
            "hiringBookingRole": "hiring_booking_role" in v.tech_stack,
            "hiringPlatforms": [t.replace("hiring_on:", "") for t in v.tech_stack if t.startswith("hiring_on:")],
            "bookingDemand": "autocomplete:booking_demand" in v.tech_stack,
            "priceShopping": "autocomplete:price_shopping" in v.tech_stack,
            "hasGoogleAds": "google_ads" in v.tech_stack,
            "bizType": next((t.split(":")[1] for t in v.subcategories if t.startswith("biz_type:")), ""),
            "isNonTourism": "non_tourism" in v.subcategories,
            # Meta
            "completeness": v.data_completeness,
            "address": v.address or "",
            "hours": v.business_hours or "",
            "pricing": None,
            "phases": v.phases_completed,
        }
        if v.pricing:
            vd["pricing"] = {
                "min": v.pricing.min_price, "max": v.pricing.max_price,
                "unit": v.pricing.price_unit, "source": v.pricing.source,
            }
        vendor_json.append(vd)

    template = Template(TEMPLATE)
    html = template.render(
        report=report,
        total=total,
        no_booking=no_booking,
        platforms=dict(sorted(platforms.items(), key=lambda x: -x[1])),
        categories=dict(sorted(categories.items(), key=lambda x: -x[1])),
        entity_statuses=entity_statuses,
        tech=dict(sorted(tech.items(), key=lambda x: -x[1])),
        has_email=has_email,
        has_owner=has_owner,
        has_dba=has_dba,
        has_pricing=has_pricing,
        has_instagram=has_instagram,
        has_facebook=has_facebook,
        has_yelp_link=has_yelp_link,
        has_tiktok=has_tiktok,
        has_youtube=has_youtube,
        reddit_vendors=len(reddit_vendors),
        total_reddit_mentions=total_reddit_mentions,
        praise_vendors=praise_vendors,
        pain_vendors=pain_vendors,
        vessel_vendors=vessel_vendors,
        has_fb_ads=has_fb_ads,
        has_email_mktg=has_email_mktg,
        fb_no_booking=fb_no_booking,
        has_stripe=has_stripe,
        has_paypal=has_paypal,
        urgent_count=sum(1 for v in vendors if v.social_links.get("urgent_opportunity") == "true"),
        high_trust=sum(1 for v in vendors if int(v.social_links.get("legitimacy_score", "0")) >= 9),
        booking_demand=sum(1 for v in vendors if "autocomplete:booking_demand" in v.tech_stack),
        hiring_count=sum(1 for v in vendors if "hiring" in v.tech_stack),
        vendor_json=json.dumps(vendor_json),
    )

    output_path.write_text(html)
    return output_path


TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ report.market_name }} — Market Intelligence Dashboard</title>
<style>
:root {
  --bg-0: #0a0c10; --bg-1: #0f1219; --bg-2: #171c28; --bg-3: #1e2536;
  --border: #2a3144; --text-1: #f1f5f9; --text-2: #94a3b8; --text-3: #64748b;
  --accent: #3b82f6; --green: #22c55e; --amber: #f59e0b; --red: #ef4444;
  --orange: #f97316; --purple: #a78bfa;
}
* { margin:0; padding:0; box-sizing:border-box; }
body { font-family: 'Inter', -apple-system, system-ui, sans-serif; background:var(--bg-0); color:var(--text-2); font-size:13px; line-height:1.5; }

/* Layout */
.dashboard { max-width:1600px; margin:0 auto; padding:1.5rem; }
.header { margin-bottom:1.5rem; }
.header h1 { font-size:1.5rem; color:var(--text-1); font-weight:700; }
.header .meta { font-size:0.8rem; color:var(--text-3); margin-top:0.25rem; }

/* Section */
.section { margin-bottom:2rem; }
.section-title { font-size:0.75rem; text-transform:uppercase; letter-spacing:0.08em; color:var(--text-3); font-weight:600; margin-bottom:0.75rem; padding-bottom:0.5rem; border-bottom:1px solid var(--border); }

/* KPI row */
.kpi-grid { display:grid; grid-template-columns:repeat(auto-fit, minmax(120px,1fr)); gap:0.5rem; }
.kpi { background:var(--bg-2); border:1px solid var(--border); border-radius:8px; padding:0.75rem; }
.kpi-value { font-size:1.5rem; font-weight:700; color:var(--text-1); }
.kpi-label { font-size:0.65rem; text-transform:uppercase; letter-spacing:0.06em; color:var(--text-3); margin-top:0.15rem; }

/* Charts (CSS-only bar charts) */
.chart-grid { display:grid; grid-template-columns:repeat(auto-fit, minmax(320px,1fr)); gap:1rem; }
.chart-card { background:var(--bg-2); border:1px solid var(--border); border-radius:8px; padding:1rem; }
.chart-card h3 { font-size:0.75rem; text-transform:uppercase; letter-spacing:0.06em; color:var(--text-3); margin-bottom:0.75rem; }
.bar-row { display:flex; align-items:center; margin-bottom:0.4rem; font-size:0.75rem; }
.bar-label { width:120px; color:var(--text-2); flex-shrink:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.bar-track { flex:1; height:18px; background:var(--bg-1); border-radius:4px; overflow:hidden; margin:0 0.5rem; }
.bar-fill { height:100%; border-radius:4px; min-width:2px; transition:width 0.3s; }
.bar-count { width:30px; text-align:right; color:var(--text-3); flex-shrink:0; }

/* Colors for bars */
.fill-blue { background:var(--accent); }
.fill-green { background:var(--green); }
.fill-amber { background:var(--amber); }
.fill-red { background:var(--red); }
.fill-purple { background:var(--purple); }
.fill-orange { background:var(--orange); }

/* Reputation section */
.rep-grid { display:grid; grid-template-columns:repeat(auto-fit, minmax(300px,1fr)); gap:1rem; }
.theme-list { list-style:none; }
.theme-item { padding:0.3rem 0.5rem; margin-bottom:0.3rem; border-radius:4px; font-size:0.78rem; display:flex; justify-content:space-between; }
.theme-praise { background:rgba(34,197,94,0.1); color:var(--green); }
.theme-pain { background:rgba(239,68,68,0.1); color:var(--red); }
.theme-vendor { color:var(--text-3); font-size:0.7rem; }

/* Filters */
.filters { display:flex; gap:0.5rem; margin-bottom:0.75rem; flex-wrap:wrap; align-items:center; }
.filters input, .filters select { background:var(--bg-2); border:1px solid var(--border); color:var(--text-1); padding:0.4rem 0.6rem; border-radius:6px; font-size:0.78rem; }
.filters input { width:280px; }
.btn { background:var(--accent); color:#fff; border:none; padding:0.4rem 0.8rem; border-radius:6px; font-size:0.75rem; cursor:pointer; font-weight:500; }
.btn:hover { opacity:0.9; }
.btn-outline { background:transparent; border:1px solid var(--border); color:var(--text-2); }
.result-count { color:var(--text-3); font-size:0.75rem; margin-left:auto; }

/* Table */
.table-wrap { overflow-x:auto; border:1px solid var(--border); border-radius:8px; background:var(--bg-1); }
table { width:100%; border-collapse:collapse; font-size:0.78rem; }
th { text-align:left; padding:0.5rem 0.6rem; background:var(--bg-2); color:var(--text-3); font-weight:600; font-size:0.65rem; text-transform:uppercase; letter-spacing:0.05em; cursor:pointer; position:sticky; top:0; white-space:nowrap; user-select:none; border-bottom:1px solid var(--border); }
th:hover { color:var(--text-1); }
th .sort-arrow { margin-left:0.2rem; opacity:0.4; }
th.sorted .sort-arrow { opacity:1; color:var(--accent); }
td { padding:0.45rem 0.6rem; border-bottom:1px solid var(--bg-2); white-space:nowrap; max-width:200px; overflow:hidden; text-overflow:ellipsis; }
tr:hover td { background:var(--bg-2); }
tr.selected td { background:rgba(59,130,246,0.1); }

.score { font-weight:700; }
.score-hot { color:var(--orange); }
.score-warm { color:var(--amber); }
.score-cold { color:var(--text-3); }
.badge { display:inline-block; padding:0.1rem 0.35rem; border-radius:4px; font-size:0.65rem; font-weight:500; }
.b-green { background:rgba(34,197,94,0.15); color:var(--green); }
.b-blue { background:rgba(59,130,246,0.15); color:var(--accent); }
.b-amber { background:rgba(245,158,11,0.15); color:var(--amber); }
.b-red { background:rgba(239,68,68,0.15); color:var(--red); }
.b-gray { background:var(--bg-2); color:var(--text-3); border:1px solid var(--border); }
a { color:var(--accent); text-decoration:none; }
a:hover { text-decoration:underline; }

/* Two-pane layout */
.two-pane { display:flex; gap:0; position:relative; }
.list-pane { flex:1; min-width:0; transition:margin-right 0.3s ease; }
.list-pane.shifted { margin-right:480px; }

/* Detail sidebar */
.detail-panel { position:fixed; top:0; right:-500px; width:480px; height:100vh; background:var(--bg-1); border-left:1px solid var(--border); z-index:100; transition:right 0.3s ease; overflow-y:auto; box-shadow:-4px 0 24px rgba(0,0,0,0.4); }
.detail-panel.open { right:0; }
.detail-header { display:flex; align-items:center; justify-content:space-between; padding:0.75rem 1rem; border-bottom:1px solid var(--border); background:var(--bg-2); position:sticky; top:0; z-index:1; }
.detail-header h3 { font-size:0.9rem; color:var(--text-1); font-weight:600; }
.detail-close { background:none; border:none; color:var(--text-3); font-size:1.2rem; cursor:pointer; padding:0.25rem 0.5rem; border-radius:4px; }
.detail-close:hover { color:var(--text-1); background:var(--bg-3); }
.detail-tabs { display:flex; border-bottom:1px solid var(--border); background:var(--bg-2); position:sticky; top:42px; z-index:1; overflow-x:auto; }
.detail-tab { padding:0.5rem 0.75rem; font-size:0.7rem; cursor:pointer; color:var(--text-3); border-bottom:2px solid transparent; white-space:nowrap; }
.detail-tab:hover { color:var(--text-2); }
.detail-tab.active { color:var(--accent); border-bottom-color:var(--accent); }
.detail-content { padding:1rem; display:none; }
.detail-content.active { display:block; }
.detail-grid { display:grid; grid-template-columns:1fr; gap:0.25rem; }
.detail-field { display:flex; justify-content:space-between; padding:0.3rem 0; border-bottom:1px solid var(--bg-2); font-size:0.78rem; }
.detail-field .label { color:var(--text-3); flex-shrink:0; margin-right:0.5rem; }
.detail-field .value { color:var(--text-1); text-align:right; word-break:break-all; }
.tag { display:inline-block; background:var(--bg-0); padding:0.1rem 0.4rem; border-radius:4px; font-size:0.65rem; color:var(--text-3); margin:0.1rem; }
.sentiment-bar { width:100%; height:6px; background:var(--bg-0); border-radius:3px; margin-top:0.25rem; }
.sentiment-fill { height:100%; border-radius:3px; }

@media (max-width: 1100px) {
  .detail-panel { width:100%; right:-100%; }
  .list-pane.shifted { margin-right:0; }
}
</style>
</head>
<body>
<div class="dashboard">

<!-- Header -->
<div class="header">
  <h1>{{ report.market_name }}</h1>
  <div class="meta">Scanned {{ report.scan_date }} &middot; Phases {{ report.phases_completed }} &middot; {{ "%.0f"|format(report.duration_seconds) }}s &middot; {{ report.api_calls }} API calls</div>
</div>

<!-- KPIs -->
<div class="section">
  <div class="section-title">Market Overview</div>
  <div class="kpi-grid">
    <div class="kpi"><div class="kpi-value">{{ total }}</div><div class="kpi-label">Total Vendors</div></div>
    <div class="kpi"><div class="kpi-value">{{ report.avg_rating }}</div><div class="kpi-label">Avg Rating</div></div>
    <div class="kpi"><div class="kpi-value">{{ report.hot_leads|length }}</div><div class="kpi-label">Hot Leads (&gt;70)</div></div>
    <div class="kpi"><div class="kpi-value" style="color:var(--red)">{{ urgent_count }}</div><div class="kpi-label">Urgent Opportunities</div></div>
    <div class="kpi"><div class="kpi-value">{{ booking_demand }}</div><div class="kpi-label">Booking Demand</div></div>
    <div class="kpi"><div class="kpi-value">{{ high_trust }}</div><div class="kpi-label">High Trust (≥9)</div></div>
    <div class="kpi"><div class="kpi-value">{{ hiring_count }}</div><div class="kpi-label">Hiring</div></div>
    <div class="kpi"><div class="kpi-value">{{ has_fb_ads }}</div><div class="kpi-label">Running FB Ads</div></div>
    <div class="kpi"><div class="kpi-value">{{ no_booking }}</div><div class="kpi-label">No Booking</div></div>
    <div class="kpi"><div class="kpi-value">{{ has_email }}</div><div class="kpi-label">Have Email</div></div>
    <div class="kpi"><div class="kpi-value">{{ has_owner }}</div><div class="kpi-label">Owner Known</div></div>
    <div class="kpi"><div class="kpi-value">{{ has_dba }}</div><div class="kpi-label">Entity Filed</div></div>
    <div class="kpi"><div class="kpi-value">{{ vessel_vendors }}</div><div class="kpi-label">USCG Vessels</div></div>
    <div class="kpi"><div class="kpi-value">{{ reddit_vendors }}</div><div class="kpi-label">Reddit Active</div></div>
    <div class="kpi"><div class="kpi-value">{{ total_reddit_mentions }}</div><div class="kpi-label">Reddit Mentions</div></div>
    <div class="kpi"><div class="kpi-value">{{ has_email_mktg }}</div><div class="kpi-label">Email Marketing</div></div>
  </div>
</div>

<!-- Charts row -->
<div class="section">
  <div class="section-title">Competitive Landscape</div>
  <div class="chart-grid">

    <!-- Categories -->
    <div class="chart-card">
      <h3>Activity Categories</h3>
      {% for cat, count in categories.items() %}
      <div class="bar-row">
        <span class="bar-label">{{ cat }}</span>
        <div class="bar-track"><div class="bar-fill fill-blue" style="width:{{ (count/total*100)|round }}%"></div></div>
        <span class="bar-count">{{ count }}</span>
      </div>
      {% endfor %}
    </div>

    <!-- Booking platforms -->
    <div class="chart-card">
      <h3>Booking Platforms (Website Widgets)</h3>
      <div class="bar-row">
        <span class="bar-label" style="color:var(--green)">No booking</span>
        <div class="bar-track"><div class="bar-fill fill-green" style="width:{{ (no_booking/total*100)|round }}%"></div></div>
        <span class="bar-count">{{ no_booking }}</span>
      </div>
      {% for plat, count in platforms.items() %}
      <div class="bar-row">
        <span class="bar-label">{{ plat }}</span>
        <div class="bar-track"><div class="bar-fill fill-amber" style="width:{{ (count/total*100)|round }}%"></div></div>
        <span class="bar-count">{{ count }}</span>
      </div>
      {% endfor %}
    </div>

    <!-- Entity Status -->
    <div class="chart-card">
      <h3>Business Entity Status</h3>
      {% for status, count in entity_statuses.items() %}
      <div class="bar-row">
        <span class="bar-label">{{ status }}</span>
        <div class="bar-track"><div class="bar-fill {% if status == 'active' %}fill-green{% elif status == 'documented' %}fill-blue{% elif status == 'inactive' %}fill-red{% else %}fill-amber{% endif %}" style="width:{{ (count/total*100)|round }}%"></div></div>
        <span class="bar-count">{{ count }}</span>
      </div>
      {% endfor %}
      {% set unverified = total - (entity_statuses.values()|sum) %}
      {% if unverified > 0 %}
      <div class="bar-row">
        <span class="bar-label" style="color:var(--text-3)">unverified</span>
        <div class="bar-track"><div class="bar-fill" style="width:{{ (unverified/total*100)|round }}%; background:var(--border)"></div></div>
        <span class="bar-count">{{ unverified }}</span>
      </div>
      {% endif %}
    </div>

    <!-- Social Reach -->
    <div class="chart-card">
      <h3>Social & Online Presence</h3>
      <div class="bar-row"><span class="bar-label">Instagram</span><div class="bar-track"><div class="bar-fill fill-purple" style="width:{{ (has_instagram/total*100)|round }}%"></div></div><span class="bar-count">{{ has_instagram }}</span></div>
      <div class="bar-row"><span class="bar-label">Facebook</span><div class="bar-track"><div class="bar-fill fill-blue" style="width:{{ (has_facebook/total*100)|round }}%"></div></div><span class="bar-count">{{ has_facebook }}</span></div>
      <div class="bar-row"><span class="bar-label">Yelp</span><div class="bar-track"><div class="bar-fill fill-red" style="width:{{ (has_yelp_link/total*100)|round }}%"></div></div><span class="bar-count">{{ has_yelp_link }}</span></div>
      <div class="bar-row"><span class="bar-label">TikTok</span><div class="bar-track"><div class="bar-fill fill-orange" style="width:{{ (has_tiktok/total*100)|round }}%"></div></div><span class="bar-count">{{ has_tiktok }}</span></div>
      <div class="bar-row"><span class="bar-label">YouTube</span><div class="bar-track"><div class="bar-fill fill-red" style="width:{{ (has_youtube/total*100)|round }}%"></div></div><span class="bar-count">{{ has_youtube }}</span></div>
      <div class="bar-row"><span class="bar-label">Reddit</span><div class="bar-track"><div class="bar-fill fill-orange" style="width:{{ (reddit_vendors/total*100)|round }}%"></div></div><span class="bar-count">{{ reddit_vendors }}</span></div>
    </div>

    <!-- Tech stack -->
    <div class="chart-card">
      <h3>Tech Stack</h3>
      {% for t, count in tech.items() %}
      <div class="bar-row">
        <span class="bar-label">{{ t }}</span>
        <div class="bar-track"><div class="bar-fill fill-purple" style="width:{{ (count/total*100)|round }}%"></div></div>
        <span class="bar-count">{{ count }}</span>
      </div>
      {% endfor %}
    </div>

    <!-- Pricing -->
    <div class="chart-card">
      <h3>Data Coverage</h3>
      <div class="bar-row"><span class="bar-label">Website crawled</span><div class="bar-track"><div class="bar-fill fill-green" style="width:{{ ((total - no_booking + no_booking)/total*100)|round }}%"></div></div><span class="bar-count">{{ total }}</span></div>
      <div class="bar-row"><span class="bar-label">Has pricing</span><div class="bar-track"><div class="bar-fill fill-amber" style="width:{{ (has_pricing/total*100)|round }}%"></div></div><span class="bar-count">{{ has_pricing }}</span></div>
      <div class="bar-row"><span class="bar-label">Has email</span><div class="bar-track"><div class="bar-fill fill-green" style="width:{{ (has_email/total*100)|round }}%"></div></div><span class="bar-count">{{ has_email }}</span></div>
      <div class="bar-row"><span class="bar-label">Owner known</span><div class="bar-track"><div class="bar-fill fill-blue" style="width:{{ (has_owner/total*100)|round }}%"></div></div><span class="bar-count">{{ has_owner }}</span></div>
      <div class="bar-row"><span class="bar-label">Entity filed</span><div class="bar-track"><div class="bar-fill fill-purple" style="width:{{ (has_dba/total*100)|round }}%"></div></div><span class="bar-count">{{ has_dba }}</span></div>
    </div>
  </div>
</div>

<!-- Reputation Intel -->
{% if praise_vendors or pain_vendors %}
<div class="section">
  <div class="section-title">Reputation Intelligence (Reddit)</div>
  <div class="rep-grid">
    {% if praise_vendors %}
    <div class="chart-card">
      <h3>Praise Themes</h3>
      <ul class="theme-list">
        {% for v in praise_vendors %}
        <li class="theme-item theme-praise">
          <span>{{ v.praise_themes|join(', ') }}</span>
          <span class="theme-vendor">{{ v.name }}</span>
        </li>
        {% endfor %}
      </ul>
    </div>
    {% endif %}
    {% if pain_vendors %}
    <div class="chart-card">
      <h3>Pain Points</h3>
      <ul class="theme-list">
        {% for v in pain_vendors %}
        <li class="theme-item theme-pain">
          <span>{{ v.pain_points|join(', ') }}</span>
          <span class="theme-vendor">{{ v.name }}</span>
        </li>
        {% endfor %}
      </ul>
    </div>
    {% endif %}
  </div>
</div>
{% endif %}

<!-- Vendor Table -->
<div class="section">
  <div class="section-title">All Vendors</div>
  <div class="filters">
    <input type="text" id="search" placeholder="Search name, email, platform, owner..." oninput="applyFilters()">
    <select id="fTier" onchange="applyFilters()"><option value="">All Scores</option><option value="hot">Hot (&gt;70)</option><option value="warm">Warm (40-70)</option><option value="cold">Cold (&lt;40)</option></select>
    <select id="fBooking" onchange="applyFilters()"><option value="">All Booking</option><option value="none">No Booking</option><option value="has">Has Booking</option></select>
    <select id="fEntity" onchange="applyFilters()"><option value="">All Entity</option><option value="active">Active</option><option value="documented">Documented</option><option value="unknown">Unknown</option><option value="inactive">Inactive</option></select>
    <select id="fCategory" onchange="applyFilters()"><option value="">All Categories</option>{% for cat in categories %}<option value="{{ cat }}">{{ cat }}</option>{% endfor %}</select>
    <button class="btn btn-outline" onclick="exportCSV()">Export CSV</button>
    <span class="result-count" id="resultCount">{{ total }} vendors</span>
  </div>
  <div id="listPane" class="list-pane">
    <div class="table-wrap">
      <table>
        <thead><tr>
          <th onclick="sortTable('score')" class="sorted" data-col="score">Score <span class="sort-arrow">&#9660;</span></th>
          <th onclick="sortTable('name')" data-col="name">Name <span class="sort-arrow">&#9650;</span></th>
          <th onclick="sortTable('category')" data-col="category">Category <span class="sort-arrow">&#9650;</span></th>
          <th onclick="sortTable('rating')" data-col="rating">Rating <span class="sort-arrow">&#9650;</span></th>
          <th onclick="sortTable('reviews')" data-col="reviews">Reviews <span class="sort-arrow">&#9650;</span></th>
          <th onclick="sortTable('email')" data-col="email">Email <span class="sort-arrow">&#9650;</span></th>
          <th onclick="sortTable('phone')" data-col="phone">Phone <span class="sort-arrow">&#9650;</span></th>
          <th onclick="sortTable('platform')" data-col="platform">Platform <span class="sort-arrow">&#9650;</span></th>
          <th onclick="sortTable('urgentOpportunity')" data-col="urgentOpportunity">Urgent <span class="sort-arrow">&#9650;</span></th>
          <th onclick="sortTable('legitimacyScore')" data-col="legitimacyScore">Trust <span class="sort-arrow">&#9650;</span></th>
          <th onclick="sortTable('entityStatus')" data-col="entityStatus">Entity <span class="sort-arrow">&#9650;</span></th>
          <th data-col="vessels">Vessels</th>
          <th onclick="sortTable('owner')" data-col="owner">Owner <span class="sort-arrow">&#9650;</span></th>
          <th>Social</th>
          <th>Reddit</th>
        </tr></thead>
        <tbody id="vendorBody"></tbody>
      </table>
    </div>
  </div>
</div>

<!-- Detail Sidebar (slides in from right) -->
<div class="detail-panel" id="detailPanel">
  <div class="detail-header">
    <h3 id="detailVendorName">Vendor Details</h3>
    <button class="detail-close" onclick="closeDetail()" title="Close">&times;</button>
  </div>
  <div class="detail-tabs">
    <div class="detail-tab active" onclick="switchTab('contact')">Contact</div>
    <div class="detail-tab" onclick="switchTab('competitive')">Competitive</div>
    <div class="detail-tab" onclick="switchTab('reputation')">Reputation</div>
    <div class="detail-tab" onclick="switchTab('score')">Score</div>
    <div class="detail-tab" onclick="switchTab('raw')">Raw</div>
  </div>
  <div class="detail-content active" id="tab-contact"></div>
  <div class="detail-content" id="tab-competitive"></div>
  <div class="detail-content" id="tab-reputation"></div>
  <div class="detail-content" id="tab-score"></div>
  <div class="detail-content" id="tab-raw"></div>
</div>

</div>

<script>
const VENDORS = {{ vendor_json }};
let sortCol = 'score';
let sortDir = -1; // -1 = desc
let selectedIdx = -1;

function renderTable(data) {
  const body = document.getElementById('vendorBody');
  body.innerHTML = data.map((v, i) => {
    const sc = v.score > 70 ? 'score-hot' : v.score >= 40 ? 'score-warm' : 'score-cold';
    const es = v.entityStatus === 'active' ? 'b-green' : v.entityStatus === 'documented' ? 'b-blue' : v.entityStatus === 'inactive' ? 'b-red' : 'b-gray';
    const socialIcons = [];
    if (v.social.instagram) socialIcons.push('IG');
    if (v.social.facebook) socialIcons.push('FB');
    if (v.social.yelp) socialIcons.push('Yelp');
    if (v.social.tiktok) socialIcons.push('TT');
    if (v.social.youtube) socialIcons.push('YT');
    const reddit = v.social.reddit_mentions ? v.social.reddit_mentions : '';
    const sentColor = v.sentiment > 60 ? 'var(--green)' : v.sentiment < 40 ? 'var(--red)' : 'var(--amber)';

    const vesselCount = v.vessels ? v.vessels.length : 0;

    return `<tr onclick="selectVendor(${i})" style="cursor:pointer" class="${selectedIdx === i ? 'selected' : ''}">
      <td><span class="score ${sc}">${v.score.toFixed(0)}</span></td>
      <td style="color:var(--text-1);max-width:180px" title="${v.name}">${v.name}</td>
      <td>${v.category}</td>
      <td>${v.rating ? '&#9733;' + v.rating : '&mdash;'}</td>
      <td>${v.reviews || '&mdash;'}</td>
      <td>${v.email ? '<a href="mailto:' + v.email + '">' + v.email.split('@')[0] + '</a>' : '&mdash;'}</td>
      <td>${v.phone || '&mdash;'}</td>
      <td>${v.platform ? '<span class="badge b-amber">' + v.platform + '</span>' : '<span class="badge b-green">none</span>'}</td>
      <td>${v.urgentOpportunity ? '<span class="badge b-red">URGENT</span>' : '&mdash;'}</td>
      <td>${v.legitimacyScore ? '<span style="color:' + (v.legitimacyScore >= 9 ? 'var(--green)' : v.legitimacyScore >= 5 ? 'var(--amber)' : 'var(--text-3)') + ';font-weight:600">' + v.legitimacyScore + '/13</span>' : '&mdash;'}</td>
      <td>${v.entityStatus ? '<span class="badge ' + es + '">' + v.entityStatus + '</span>' : '&mdash;'}</td>
      <td>${vesselCount ? '<span class="badge b-blue">' + vesselCount + ' vessel' + (vesselCount > 1 ? 's' : '') + '</span>' : '&mdash;'}</td>
      <td>${v.owner || '&mdash;'}</td>
      <td><span style="font-size:0.65rem;color:var(--text-3)">${socialIcons.join(' ')}</span></td>
      <td>${reddit ? '<span class="badge b-amber">' + reddit + '</span>' + (v.sentiment !== null && v.sentiment !== undefined ? '<span style="color:' + sentColor + ';font-size:0.65rem;margin-left:2px">' + v.sentiment.toFixed(0) + '%</span>' : '') : '&mdash;'}</td>
    </tr>`;
  }).join('');
  document.getElementById('resultCount').textContent = data.length + ' vendors';
}

function getFiltered() {
  const search = document.getElementById('search').value.toLowerCase();
  const tier = document.getElementById('fTier').value;
  const booking = document.getElementById('fBooking').value;
  const entity = document.getElementById('fEntity').value;
  const category = document.getElementById('fCategory').value;

  return VENDORS.filter(v => {
    if (search && !(v.name.toLowerCase().includes(search) || v.email.toLowerCase().includes(search) || v.platform.toLowerCase().includes(search) || v.owner.toLowerCase().includes(search) || v.dba.toLowerCase().includes(search))) return false;
    if (tier === 'hot' && v.score <= 70) return false;
    if (tier === 'warm' && (v.score > 70 || v.score < 40)) return false;
    if (tier === 'cold' && v.score >= 40) return false;
    if (booking === 'none' && v.booking) return false;
    if (booking === 'has' && !v.booking) return false;
    if (entity && v.entityStatus !== entity) return false;
    if (category && v.category !== category) return false;
    return true;
  }).sort((a, b) => {
    let av = a[sortCol], bv = b[sortCol];
    if (typeof av === 'string') av = av.toLowerCase();
    if (typeof bv === 'string') bv = bv.toLowerCase();
    if (av === bv) return 0;
    if (av === '' || av === null || av === undefined) return 1;
    if (bv === '' || bv === null || bv === undefined) return -1;
    return (av < bv ? -1 : 1) * sortDir;
  });
}

function applyFilters() { selectedIdx = -1; renderTable(getFiltered()); closeDetail(); }
function closeDetail() {
  document.getElementById('detailPanel').classList.remove('open');
  document.getElementById('listPane').classList.remove('shifted');
  selectedIdx = -1;
}
function sortTable(col) {
  if (sortCol === col) sortDir *= -1; else { sortCol = col; sortDir = col === 'name' ? 1 : -1; }
  document.querySelectorAll('th').forEach(th => th.classList.remove('sorted'));
  document.querySelector(`th[data-col="${col}"]`)?.classList.add('sorted');
  applyFilters();
}

function selectVendor(idx) {
  const data = getFiltered();
  const v = data[idx];
  if (!v) return;
  selectedIdx = idx;
  renderTable(data);

  const panel = document.getElementById('detailPanel');
  panel.classList.add('open');
  document.getElementById('listPane').classList.add('shifted');
  document.getElementById('detailVendorName').textContent = v.name;
  panel.scrollTop = 0;

  // --- Contact & Identity tab ---
  const mapImg = v.mapThumbnail ? '<div style="margin-bottom:0.75rem;border-radius:8px;overflow:hidden;border:1px solid var(--border)"><img src="' + v.mapThumbnail + '" alt="Satellite view" style="width:100%;display:block" loading="lazy"></div>' : '';
  const marinaInfo = v.marinaName ? field('Nearest Marina', '<strong>' + v.marinaName + '</strong> (' + v.marinaDistance + ' mi)') + field('Marina Address', v.marinaAddress) + (v.marinaPhone ? field('Marina Phone', v.marinaPhone) : '') : '';

  document.getElementById('tab-contact').innerHTML =
    mapImg +
    '<div class="detail-grid">' +
    field('Name', v.name) +
    field('Phone', v.phone) +
    field('Email', v.email ? '<a href="mailto:' + v.email + '">' + v.email + '</a>' + (v.emailSource ? ' <span style="color:var(--text-3);font-size:0.65rem">(' + v.emailSource + ', ' + v.emailConfidence + '% conf)</span>' : '') : '') +
    field('Website', v.website ? '<a href="' + v.website + '" target="_blank">' + v.website + '</a>' : '') +
    field('Address', v.address) +
    field('City / State', v.city + ', ' + v.state + (v.county ? ' (' + v.county + ')' : '')) +
    field('Owner / Captain', v.owner) +
    field('DBA / Entity Name', v.dba) +
    field('Entity Status', v.entityStatus ? '<span class="badge ' + (v.entityStatus==='active'?'b-green':v.entityStatus==='documented'?'b-blue':'b-amber') + '">' + v.entityStatus + '</span>' : '') +
    field('Registration / Filing Date', v.regDate) +
    field('Domain Age', v.domainAge ? v.domainAge : '') +
    field('Business Hours', v.hours) +
    '</div>' +
    (v.marinaName ? '<div style="margin-top:0.75rem;padding:0.75rem;background:var(--bg-2);border-radius:6px;border-left:3px solid var(--accent)"><div style="font-size:0.7rem;text-transform:uppercase;letter-spacing:0.05em;color:var(--text-3);margin-bottom:0.4rem">Nearest Marina</div>' + '<div style="font-size:0.85rem;color:var(--text-1);font-weight:600">' + v.marinaName + '</div>' + '<div style="font-size:0.78rem;color:var(--text-2)">' + v.marinaDistance + ' miles away &middot; ' + v.marinaAddress + '</div>' + (v.marinaPhone ? '<div style="font-size:0.78rem;color:var(--text-3);margin-top:0.2rem">' + v.marinaPhone + '</div>' : '') + '</div>' : '');

  // --- Competitive Intel tab ---
  const techTags = (v.techStack || []).map(t => '<span class="tag">' + t + '</span>').join(' ');
  const yelpTags = (v.yelpCategories || []).map(t => '<span class="tag">' + t + '</span>').join(' ');
  const vesselTags = (v.vessels || []).map(t => '<span class="badge b-blue">&#9875; ' + t + '</span>').join(' ');
  const emailMktg = (v.emailMarketing || []).map(t => '<span class="badge b-green">' + t + '</span>').join(' ');
  const payments = (v.paymentProcessors || []).map(t => '<span class="badge b-amber">' + t + '</span>').join(' ');
  const socialRows = Object.entries(v.social || {}).filter(([k]) => k !== 'reddit_mentions' && k !== 'photo').map(([k, url]) => field(k, '<a href="' + url + '" target="_blank">' + url + '</a>')).join('');
  const pricingStr = v.pricing ? '$' + v.pricing.min + '-$' + v.pricing.max + ' ' + v.pricing.unit + ' (' + v.pricing.source + ')' : 'Unknown';

  const hiringBadge = v.isHiring ? (v.hiringBookingRole ? '<span class="badge b-red">HIRING BOOKING ROLE</span>' : '<span class="badge b-amber">Hiring</span>') + (v.hiringPlatforms.length ? ' on ' + v.hiringPlatforms.join(', ') : '') : '<span class="badge b-gray">Not hiring</span>';
  const savingsStr = v.annualSavings ? '<span class="badge b-green">Saves $' + parseInt(v.annualSavings).toLocaleString() + '/yr</span>' : '';
  const costStr = v.costBreakdown || '';
  const socialList = Object.entries(v.social || {}).filter(([k]) => !k.startsWith('marina') && !k.startsWith('map') && !k.startsWith('legitimacy') && !k.startsWith('urgent') && !k.startsWith('email_') && !k.startsWith('wayback') && !k.startsWith('sitemap') && !k.startsWith('has_booking') && !k.startsWith('booking_page') && !k.startsWith('meta_') && !k.startsWith('peak_') && !k.startsWith('outreach_') && !k.startsWith('competitor') && !k.startsWith('marketintel') && !k.startsWith('annual') && !k.startsWith('cost') && k !== 'reddit_mentions' && k !== 'photo' && k !== 'autocomplete' && k !== 'website_source').map(([k, url]) => field(k, typeof url === 'string' && url.startsWith('http') ? '<a href="' + url + '" target="_blank">' + url.substring(0, 40) + '...</a>' : url)).join('');

  document.getElementById('tab-competitive').innerHTML = '<div class="detail-grid">' +
    field('Booking Platform', v.platform ? '<span class="badge b-amber">' + v.platform + '</span>' : '<span class="badge b-green">None detected</span>') +
    field('Booking Page on Site', v.hasBookingPage === 'true' ? '<span class="badge b-amber">Yes</span> <a href="' + (v.bookingPageUrl || '') + '" target="_blank">link</a>' : v.hasBookingPage === 'false' ? '<span class="badge b-green">No booking page</span>' : '&mdash;') +
    field('Google Ads Pixel', v.hasGoogleAds ? '<span class="badge b-red">Running Google Ads</span>' : '<span class="badge b-gray">No</span>') +
    field('Hiring Status', hiringBadge) +
    field('Email Marketing', emailMktg || '<span class="badge b-gray">None</span>') +
    field('Payment Processors', payments || '<span class="badge b-gray">None</span>') +
    field('Pricing', pricingStr) +
    (costStr ? field('Competitor Cost', costStr) : '') +
    (savingsStr ? field('Market Intelligence Crawler Savings', savingsStr) : '') +
    field('Google Rating', v.rating ? '&#9733; ' + v.rating + ' (' + v.reviews + ' reviews)' : 'N/A') +
    field('Legitimacy Score', v.legitimacyScore + '/13' + (v.legitimacyBreakdown ? ' <span style="color:var(--text-3);font-size:0.65rem">(' + v.legitimacyBreakdown.replaceAll(',', ', ') + ')</span>' : '')) +
    field('USCG Vessels', vesselTags || 'None found') +
    field('Business Type', v.bizType || '&mdash;') +
    field('SSL Certificate', v.sslStatus === 'yes' ? '<span class="badge b-green">Valid</span>' + (v.sslIssuer ? ' (' + v.sslIssuer + ')' : '') : v.sslStatus === 'no' ? '<span class="badge b-red">No SSL</span>' : '&mdash;') +
    field('Email Provider', v.emailProvider ? '<span class="badge b-blue">' + v.emailProvider + '</span>' : '&mdash;') +
    field('Schema.org Data', v.hasSchemaOrg ? '<span class="badge b-green">Yes</span>' : '<span class="badge b-gray">No</span>') +
    field('OG Tags', v.hasOgTags ? '<span class="badge b-green">Yes</span>' : '<span class="badge b-gray">No</span>') +
    field('Sitemap Pages', v.sitemapPages || '&mdash;') +
    field('Domain Age', v.domainAge || '&mdash;') +
    field('Wayback First Seen', v.waybackFirstSeen || '&mdash;') +
    field('Tech Stack', techTags || 'None') +
    field('Yelp Categories', yelpTags || 'None') +
    '</div>' +
    '<div style="margin-top:0.5rem;font-size:0.7rem;color:var(--text-3)"><strong>Social:</strong></div>' + socialList;

  // --- Reputation tab ---
  const sentBar = v.sentiment !== null && v.sentiment !== undefined ? '<div class="sentiment-bar"><div class="sentiment-fill" style="width:' + v.sentiment + '%;background:' + (v.sentiment > 60 ? 'var(--green)' : v.sentiment < 40 ? 'var(--red)' : 'var(--amber)') + '"></div></div>' : '';
  const praiseStr = (v.praise || []).map(p => '<span class="badge b-green">' + p + '</span>').join(' ') || 'None found';
  const painStr = (v.pain || []).map(p => '<span class="badge b-red">' + p + '</span>').join(' ') || 'None found';
  document.getElementById('tab-reputation').innerHTML = '<div class="detail-grid">' +
    field('Reddit Mentions', v.redditMentions || '0') +
    field('Sentiment', v.sentiment !== null && v.sentiment !== undefined ? v.sentiment.toFixed(0) + '% positive' + sentBar : 'No Reddit data') +
    field('Praise Themes', praiseStr) +
    field('Pain Points', painStr) +
    field('Google Autocomplete', v.autocomplete ? '<span style="font-size:0.7rem">' + v.autocomplete + '</span>' : '&mdash;') +
    field('Booking Demand Signal', v.bookingDemand ? '<span class="badge b-red">Customers searching "booking"</span>' : '<span class="badge b-gray">No</span>') +
    field('Price Shopping Signal', v.priceShopping ? '<span class="badge b-amber">Customers comparing prices</span>' : '<span class="badge b-gray">No</span>') +
    field('Peak Months', v.peakMonths || '&mdash;') +
    field('Outreach Window', v.outreachMonths || '&mdash;') +
    field('Meta Description', v.metaDescription ? '<span style="font-size:0.7rem;color:var(--text-3)">' + v.metaDescription + '</span>' : '&mdash;') +
    field('Business Category', v.category + (v.bizType ? ' (' + v.bizType + ')' : '')) +
    field('Tangential Tags', (v.tangentialTags || []).map(t => '<span class="tag">' + t + '</span>').join(' ') || 'Primary only') +
    (v.isNonTourism ? field('Warning', '<span class="badge b-red">Flagged as non-tourism business</span>') : '') +
    '</div>';

  // --- Score Breakdown tab ---
  const noBooking = !v.booking;
  const hasRating = v.rating && v.rating >= 4.0;
  const hasReviews = v.reviews >= 20;
  const pricingFit = v.pricing && v.pricing.min >= 50 && v.pricing.min <= 500;
  const hasContact = [v.phone, v.website, v.email, v.owner].filter(Boolean).length;
  const hasSocial = Object.keys(v.social || {}).filter(k => k !== 'reddit_mentions' && k !== 'photo').length;

  function scoreRow(label, pts, earned, reason) {
    const pct = pts > 0 ? Math.round(earned / pts * 100) : 0;
    const color = pct >= 80 ? 'var(--green)' : pct >= 50 ? 'var(--amber)' : 'var(--red)';
    return '<div style="display:flex;align-items:center;gap:0.5rem;margin-bottom:0.4rem;font-size:0.8rem">' +
      '<span style="width:160px;color:var(--text-3)">' + label + ' (' + pts + 'pts)</span>' +
      '<div style="flex:1;height:8px;background:var(--bg-0);border-radius:4px;overflow:hidden"><div style="height:100%;width:' + pct + '%;background:' + color + ';border-radius:4px"></div></div>' +
      '<span style="width:40px;text-align:right;color:' + color + ';font-weight:600">' + earned.toFixed(0) + '</span>' +
      '<span style="width:200px;color:var(--text-3);font-size:0.7rem">' + reason + '</span></div>';
  }

  document.getElementById('tab-score').innerHTML =
    '<div style="max-width:700px">' +
    '<div style="font-size:1.5rem;font-weight:700;color:var(--text-1);margin-bottom:1rem">Score: ' + v.score.toFixed(1) + '/100</div>' +
    scoreRow('No Online Booking', 25, noBooking ? 25 : 0, noBooking ? 'No booking system detected &mdash; high opportunity' : 'Has ' + v.platform + ' &mdash; already booked') +
    scoreRow('Google Rating', 20, v.rating >= 4.5 ? 20 : v.rating >= 4.0 ? 16 : v.rating >= 3.5 ? 10 : v.rating ? 4 : 10, v.rating ? v.rating + ' stars' : 'Unknown rating') +
    scoreRow('Active Reviews', 15, v.reviews >= 100 ? 15 : v.reviews >= 50 ? 12 : v.reviews >= 20 ? 9 : v.reviews >= 5 ? 6 : 3, v.reviews + ' reviews') +
    scoreRow('Pricing Fit ($50-500)', 10, pricingFit ? 10 : v.pricing ? 6 : 5, v.pricing ? '$' + v.pricing.min + '-$' + v.pricing.max : 'Unknown') +
    scoreRow('No Competitor Platforms', 10, !v.booking ? 7 : 0, noBooking ? 'Not on FareHarbor/Viator/etc' : 'On ' + v.platform) +
    scoreRow('Active License', 10, v.entityStatus === 'active' ? 10 : v.entityStatus === 'documented' ? 8 : v.entityStatus ? 2 : 5, v.entityStatus || 'Unknown') +
    scoreRow('Contact Completeness', 5, Math.round(hasContact / 4 * 5), hasContact + '/4 fields') +
    scoreRow('Social Presence', 5, Math.min(Math.round(hasSocial / 3 * 5), 5), hasSocial + ' platforms') +
    '</div>' +
    '<div style="margin-top:1.5rem;padding:1rem;background:var(--bg-2);border-radius:8px;border-left:3px solid ' + (v.score > 70 ? 'var(--orange)' : v.score >= 40 ? 'var(--amber)' : 'var(--text-3)') + '">' +
    '<div style="font-weight:600;color:var(--text-1);margin-bottom:0.5rem">Market Intent Signal</div>' +
    '<div style="font-size:0.85rem;color:var(--text-2)">' +
    (v.runningFbAds && noBooking ? '<strong style="color:var(--orange)">HIGH INTENT:</strong> This vendor is actively spending money on Facebook/Instagram ads but has no online booking system. They are paying to acquire customers they cannot efficiently convert. Prime Market Intelligence Crawler prospect.<br><br>' : '') +
    (noBooking ? 'No booking platform detected on their website. ' : 'Currently using <strong>' + v.platform + '</strong> for booking. ') +
    (v.entityStatus === 'active' ? 'Verified active business entity (' + (v.dba || 'filed with state') + '). ' : '') +
    (v.vessels && v.vessels.length > 0 ? 'USCG documented vessel(s): ' + v.vessels.join(', ') + '. Legally operating commercial charter. ' : '') +
    (v.domainAge ? 'Domain registered ' + v.domainAge + ' ago. ' : '') +
    (v.emailMarketing && v.emailMarketing.length > 0 ? 'Uses ' + v.emailMarketing.join('/') + ' for email marketing &mdash; has customer list. ' : '') +
    (v.redditMentions > 0 ? v.redditMentions + ' Reddit mentions' + (v.sentiment !== null ? ' (' + v.sentiment.toFixed(0) + '% positive). ' : '. ') : '') +
    '</div></div>';

  // --- Raw Data tab ---
  document.getElementById('tab-raw').innerHTML = '<pre style="font-size:0.7rem;color:var(--text-2);overflow:auto;max-height:400px;padding:0.5rem">' + JSON.stringify(v, null, 2) + '</pre>';

  switchTab('contact');
}

function field(label, value) {
  return '<div class="detail-field"><span class="label">' + label + '</span><span class="value">' + (value || '&mdash;') + '</span></div>';
}

function switchTab(name) {
  document.querySelectorAll('.detail-tab').forEach(t => t.classList.remove('active'));
  document.querySelectorAll('.detail-content').forEach(c => c.classList.remove('active'));
  document.querySelector('.detail-tab[onclick*="' + name + '"]')?.classList.add('active');
  document.getElementById('tab-' + name)?.classList.add('active');
}

function exportCSV() {
  const data = getFiltered();
  const cols = ['name','score','category','rating','reviews','phone','email','website','platform','entityStatus','dba','owner','runningFbAds','domainAge','city','state','address'];
  const header = cols.join(',');
  const rows = data.map(v => cols.map(c => {
    let val = v[c] ?? '';
    if (typeof val === 'number') return val;
    val = String(val).replace(/"/g, '""');
    return val.includes(',') ? '"' + val + '"' : val;
  }).join(','));
  const csv = [header, ...rows].join('\\n');
  const blob = new Blob([csv], { type: 'text/csv' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = '{{ report.market_name|lower|replace(" ","-") }}-vendors.csv';
  a.click(); URL.revokeObjectURL(url);
}

// Initial render
renderTable(getFiltered());
</script>
</body>
</html>
"""
