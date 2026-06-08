"""
CLI entry point — market-intelligence-crawler.

Usage:
  crawl scan --market "Destin, FL" --category fishing
  crawl scan --market "Destin, FL" --category fishing --phases 1,2
  crawl report --market "Destin, FL" --format html
  crawl report --market "Destin, FL" --format csv
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import click

from .config import Config
from .db.schema import init_db
from .enrichment.scorer import compute_score
from .models.market import MarketReport
from .output.html_report import generate_html_report
from .phases.phase1_scan import scan_market
from .phases.phase2_tangential import discover_tangential
from .phases.phase3_deep import enrich_vendors


@click.group()
@click.pass_context
def cli(ctx: click.Context) -> None:
    """MarketIntel Market Intelligence Crawler"""
    ctx.ensure_object(dict)
    ctx.obj["config"] = Config.from_env()


@cli.command()
@click.option("--market", required=True, help="Market to scan (e.g., 'Destin, FL')")
@click.option("--category", required=True, help="Primary category (e.g., 'fishing')")
@click.option("--phases", default="1", help="Phases to run (e.g., '1,2,3')")
@click.pass_context
def scan(ctx: click.Context, market: str, category: str, phases: str) -> None:
    """Scan a market for vendors in a category."""
    config: Config = ctx.obj["config"]
    phase_list = [int(p.strip()) for p in phases.split(",")]

    click.echo(f"\n🔎 Scanning {market} for {category}")
    click.echo(f"   Phases: {phase_list}")
    click.echo(f"   Radius: {config.google.search_radius_miles} miles\n")

    # Initialize database
    init_db(config.crawler.db_path)

    report = asyncio.run(_run_scan(config, market, category, phase_list))

    # Score all vendors
    for vendor in report.vendors:
        vendor.opportunity_score = compute_score(vendor)

    # Sort by score
    report.vendors.sort(key=lambda v: -v.opportunity_score)

    # Save results
    _save_report(report, config)

    # Print summary
    _print_summary(report)


async def _run_scan(
    config: Config,
    market: str,
    category: str,
    phases: list[int],
) -> MarketReport:
    """Execute the scan pipeline."""
    start = time.time()
    report = MarketReport(market_name=market)
    total_api_calls = 0
    all_errors: list[str] = []
    market_county: str | None = None

    # Phase 1: Market scan
    if 1 in phases:
        click.echo("━" * 50)
        click.echo("Phase 1: Market Scan (Google Places)")
        click.echo("━" * 50)

        result = await scan_market(market, category, config)
        report.vendors.extend(result.vendors)
        total_api_calls += result.api_calls
        all_errors.extend(result.errors)
        report.phases_completed.append(1)
        market_county = result.county

        if result.errors:
            for err in result.errors:
                click.echo(f"  ⚠️ {err}")

    # Phase 2: Tangential discovery
    if 2 in phases and report.vendors:
        click.echo("\n" + "━" * 50)
        click.echo("Phase 2: Tangential Discovery (AI)")
        click.echo("━" * 50)

        tang_result = await discover_tangential(market, category, report.vendors, config)
        report.vendors.extend(tang_result.new_vendors)
        report.tangential_categories = tang_result.categories
        total_api_calls += tang_result.api_calls
        all_errors.extend(tang_result.errors)
        report.phases_completed.append(2)

    # Phase 3: Deep site intelligence
    if 3 in phases and report.vendors:
        click.echo("\n" + "━" * 50)
        click.echo("Phase 3: Deep Site Intelligence")
        click.echo("━" * 50)

        phase3_result = await enrich_vendors(report.vendors, config)
        all_errors.extend(phase3_result.errors)
        report.phases_completed.append(3)

    # Phase 4: Public records
    if 4 in phases and report.vendors:
        click.echo("\n" + "━" * 50)
        click.echo("Phase 4: Public Records (AI Browser Agent)")
        click.echo("━" * 50)

        if market_county:
            from .phases.phase4_records import search_public_records
            phase4_result = await search_public_records(report.vendors, market_county, config)
            total_api_calls += phase4_result.actions_taken
            all_errors.extend(phase4_result.errors)
            report.phases_completed.append(4)
        else:
            click.echo("  ⚠️ County unknown — skipping Phase 4")
            all_errors.append("County could not be determined for Phase 4")

    report.duration_seconds = time.time() - start
    report.api_calls = total_api_calls
    report.errors = all_errors

    return report


def _save_report(report: MarketReport, config: Config) -> None:
    """Save report as JSON."""
    data_dir = config.crawler.data_dir
    data_dir.mkdir(parents=True, exist_ok=True)

    slug = report.market_name.lower().replace(" ", "-").replace(",", "")
    filename = f"{report.scan_date}-{slug}.json"
    filepath = data_dir / filename

    # Serialize vendors — all fields, not just Phase 1
    vendor_dicts = []
    for v in report.vendors:
        d = {
            # Identity (Phase 1)
            "name": v.name,
            "google_place_id": v.google_place_id,
            "phone": v.phone,
            "website": v.website,
            "address": v.address,
            "city": v.city,
            "state": v.state,
            "county": v.county,
            "coordinates": list(v.coordinates) if v.coordinates else None,
            "primary_category": v.primary_category,
            "google_rating": v.google_rating,
            "review_count": v.review_count,
            "business_hours": v.business_hours,
            # Classification
            "subcategories": v.subcategories if v.subcategories else None,
            "tangential_tags": v.tangential_tags if v.tangential_tags else None,
            # Contact (Phase 3)
            "owner_name": v.owner_name,
            "contact_email": v.contact_email,
            # Online presence (Phase 3)
            "has_online_booking": v.has_online_booking,
            "booking_platform": v.booking_platform,
            "social_links": v.social_links if v.social_links else None,
            "tech_stack": v.tech_stack if v.tech_stack else None,
            "platforms_present": v.platforms_present if v.platforms_present else None,
            # Public records / entity verification
            "license_status": v.license_status,
            "dba_name": v.dba_name,
            "registration_date": v.registration_date,
            # Reputation signals (Reddit)
            "sentiment_score": v.sentiment_score,
            "pain_points": v.pain_points if v.pain_points else None,
            "praise_themes": v.praise_themes if v.praise_themes else None,
            # Computed
            "opportunity_score": v.opportunity_score,
            "data_completeness": v.data_completeness,
            "phases_completed": v.phases_completed,
        }
        if v.pricing:
            d["pricing"] = {
                "min": v.pricing.min_price,
                "max": v.pricing.max_price,
                "unit": v.pricing.price_unit,
                "source": v.pricing.source,
            }
        if v.business_license:
            d["business_license"] = {
                "license_number": v.business_license.license_number,
                "license_type": v.business_license.license_type,
                "status": v.business_license.status,
                "issued_date": v.business_license.issued_date,
                "expiry_date": v.business_license.expiry_date,
                "owner_name": v.business_license.owner_name,
            }
        # Strip None values to keep JSON clean
        d = {k: val for k, val in d.items() if val is not None}
        vendor_dicts.append(d)

    output = {
        "market": report.market_name,
        "scan_date": report.scan_date,
        "phases_completed": report.phases_completed,
        "total_vendors": report.total_found,
        "category_breakdown": report.category_breakdown,
        "avg_rating": report.avg_rating,
        "duration_seconds": round(report.duration_seconds, 1),
        "api_calls": report.api_calls,
        "errors": report.errors,
        "vendors": vendor_dicts,
    }

    filepath.write_text(json.dumps(output, indent=2))
    click.echo(f"\n  💾 Saved to {filepath}")


def _print_summary(report: MarketReport) -> None:
    """Print a summary to the terminal."""
    click.echo(f"""
╔══════════════════════════════════════════════════════╗
║  Market: {report.market_name:<42} ║
║  Date:   {report.scan_date:<42} ║
║  Phases: {str(report.phases_completed):<42} ║
╠══════════════════════════════════════════════════════╣
║  Total vendors:  {report.total_found:<35} ║
║  Avg rating:     {report.avg_rating:<35} ║
║  Hot leads:      {len(report.hot_leads):<35} ║
║  Warm leads:     {len(report.warm_leads):<35} ║
║  Cold leads:     {len(report.cold_leads):<35} ║
║  Duration:       {report.duration_seconds:.1f}s{' ' * (34 - len(f'{report.duration_seconds:.1f}s'))} ║
║  API calls:      {report.api_calls:<35} ║
╚══════════════════════════════════════════════════════╝
""")

    if report.hot_leads:
        click.echo("🔥 HOT LEADS:")
        for v in report.hot_leads[:10]:
            phone = v.phone or "no phone"
            rating = f"★{v.google_rating}" if v.google_rating else "no rating"
            click.echo(f"  {v.opportunity_score:5.1f}  {v.name:<40} {phone:<15} {rating}")

    if report.errors:
        click.echo(f"\n⚠️  {len(report.errors)} errors during scan")


@cli.command()
@click.option("--market", required=True, help="Market to generate report for")
@click.option("--format", "fmt", type=click.Choice(["json", "csv", "html"]), default="json")
@click.pass_context
def report(ctx: click.Context, market: str, fmt: str) -> None:
    """Generate a report for a previously scanned market."""
    config: Config = ctx.obj["config"]
    data_dir = config.crawler.data_dir

    slug = market.lower().replace(" ", "-").replace(",", "")
    # Find latest scan for this market
    files = sorted(data_dir.glob(f"*-{slug}.json"), reverse=True)

    if not files:
        click.echo(f"No scan data found for {market}")
        return

    filepath = files[0]
    click.echo(f"Loading {filepath}")

    data = json.loads(filepath.read_text())

    if fmt == "json":
        click.echo(json.dumps(data, indent=2))
    elif fmt == "csv":
        _output_csv(data, config.crawler.output_dir, slug)
    elif fmt == "html":
        from .models.vendor import Vendor, PricingInfo
        vendors = []
        for vd in data.get("vendors", []):
            pricing = None
            if vd.get("pricing"):
                p = vd["pricing"]
                pricing = PricingInfo(
                    min_price=p.get("min"), max_price=p.get("max"),
                    price_unit=p.get("unit", "per_person"), source=p.get("source", "unknown"),
                )
            v = Vendor(
                name=vd.get("name", ""),
                google_place_id=vd.get("google_place_id"),
                phone=vd.get("phone"),
                website=vd.get("website"),
                address=vd.get("address"),
                city=vd.get("city", ""),
                state=vd.get("state", ""),
                county=vd.get("county"),
                primary_category=vd.get("primary_category", ""),
                subcategories=vd.get("subcategories", []),
                tangential_tags=vd.get("tangential_tags", []),
                google_rating=vd.get("google_rating"),
                review_count=vd.get("review_count"),
                business_hours=vd.get("business_hours"),
                owner_name=vd.get("owner_name"),
                contact_email=vd.get("contact_email"),
                pricing=pricing,
                has_online_booking=vd.get("has_online_booking", False),
                booking_platform=vd.get("booking_platform"),
                social_links=vd.get("social_links", {}),
                tech_stack=vd.get("tech_stack", []),
                platforms_present=vd.get("platforms_present", []),
                license_status=vd.get("license_status"),
                dba_name=vd.get("dba_name"),
                registration_date=vd.get("registration_date"),
                sentiment_score=vd.get("sentiment_score"),
                pain_points=vd.get("pain_points", []),
                praise_themes=vd.get("praise_themes", []),
                opportunity_score=vd.get("opportunity_score", 0),
                phases_completed=vd.get("phases_completed", [1]),
            )
            vendors.append(v)

        report_obj = MarketReport(
            market_name=data.get("market", market),
            scan_date=data.get("scan_date", ""),
            phases_completed=data.get("phases_completed", []),
            vendors=vendors,
            duration_seconds=data.get("duration_seconds", 0),
            api_calls=data.get("api_calls", 0),
        )

        output_dir = config.crawler.output_dir
        html_path = output_dir / f"{data['scan_date']}-{slug}.html"
        generate_html_report(report_obj, html_path)
        click.echo(f"  🌐 HTML report: {html_path}")
        click.echo(f"     Open: file://{html_path.resolve()}")


def _output_csv(data: dict, output_dir: Path, slug: str) -> None:
    """Write CSV export."""
    import csv

    output_dir.mkdir(parents=True, exist_ok=True)
    filepath = output_dir / f"{data['scan_date']}-{slug}.csv"

    vendors = data.get("vendors", [])
    if not vendors:
        click.echo("No vendors to export")
        return

    fieldnames = [
        "name", "phone", "website", "address", "city", "state", "county",
        "primary_category", "google_rating", "review_count",
        "opportunity_score", "data_completeness", "business_hours",
    ]

    with open(filepath, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for v in vendors:
            writer.writerow(v)

    click.echo(f"  📊 CSV exported to {filepath}")


def main() -> None:
    """Entry point."""
    cli(obj={})


if __name__ == "__main__":
    main()
