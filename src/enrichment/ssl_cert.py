"""
SSL certificate analysis — digital maturity signal.

One socket call per domain. Reveals:
- Has SSL at all (no HTTPS = very small/outdated operation)
- Certificate issue date (when they got serious about their site)
- Certificate issuer (Let's Encrypt = DIY, DigiCert = professional)
- Days until expiry (expired = abandoned or neglected)
"""

from __future__ import annotations

import asyncio
import ssl
import socket
from datetime import datetime, timezone
from urllib.parse import urlparse

from ..models.vendor import Vendor
from ..utils.throttle import Throttle


async def check_ssl_certs(
    vendors: list[Vendor],
    max_concurrent: int = 10,
) -> dict[str, int]:
    """Check SSL certificates for vendor domains."""
    crawlable = [v for v in vendors if v.website]
    if not crawlable:
        return {"checked": 0, "has_ssl": 0, "no_ssl": 0, "errors": 0}

    # Deduplicate domains
    domain_map: dict[str, list[Vendor]] = {}
    for v in crawlable:
        domain = _extract_domain(v.website)
        if domain:
            domain_map.setdefault(domain, []).append(v)

    semaphore = asyncio.Semaphore(max_concurrent)
    stats = {"checked": 0, "has_ssl": 0, "no_ssl": 0, "errors": 0}

    async def _check_domain(domain: str, vlist: list[Vendor]) -> None:
        async with semaphore:
            stats["checked"] += 1
            try:
                result = await asyncio.to_thread(_check_ssl_sync, domain)
                for v in vlist:
                    _apply_ssl_data(v, result)
                if result.get("has_ssl"):
                    stats["has_ssl"] += 1
                else:
                    stats["no_ssl"] += 1
            except Exception:
                stats["errors"] += 1

    tasks = [_check_domain(d, vl) for d, vl in domain_map.items()]
    await asyncio.gather(*tasks)
    return stats


def _check_ssl_sync(domain: str) -> dict:
    """Synchronous SSL check for a domain."""
    try:
        ctx = ssl.create_default_context()
        with ctx.wrap_socket(socket.socket(), server_hostname=domain) as s:
            s.settimeout(5)
            s.connect((domain, 443))
            cert = s.getpeercert()

        not_after = datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
        not_before = datetime.strptime(cert["notBefore"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)

        issuer_parts = dict(x[0] for x in cert.get("issuer", []))
        issuer = issuer_parts.get("organizationName", issuer_parts.get("commonName", "unknown"))

        return {
            "has_ssl": True,
            "issuer": issuer[:40],
            "issued": not_before.strftime("%Y-%m-%d"),
            "expires": not_after.strftime("%Y-%m-%d"),
            "days_remaining": (not_after - now).days,
            "expired": not_after < now,
        }

    except Exception:
        return {"has_ssl": False}


def _apply_ssl_data(vendor: Vendor, data: dict) -> None:
    if not data.get("has_ssl"):
        if "no_ssl" not in vendor.tech_stack:
            vendor.tech_stack.append("no_ssl")
        return

    if "has_ssl" not in vendor.tech_stack:
        vendor.tech_stack.append("has_ssl")
    if data.get("expired"):
        vendor.tech_stack.append("ssl_expired")

    issuer = data.get("issuer", "")
    if "let's encrypt" in issuer.lower():
        vendor.tech_stack.append("ssl:letsencrypt")
    elif any(p in issuer.lower() for p in ["digicert", "comodo", "sectigo", "globalsign"]):
        vendor.tech_stack.append("ssl:professional")


def _extract_domain(website: str) -> str | None:
    if not website:
        return None
    url = website if website.startswith("http") else f"https://{website}"
    try:
        parsed = urlparse(url)
        host = parsed.netloc or parsed.path
        if host.startswith("www."):
            host = host[4:]
        skip = {"yelp.com", "facebook.com", "instagram.com", "google.com",
                "tripadvisor.com", "wixsite.com", "squarespace.com"}
        if host in skip or any(host.endswith("." + s) for s in skip):
            return None
        return host
    except Exception:
        return None
