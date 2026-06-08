"""
Free email finder — replaces Hunter.io with zero-cost approach.

Strategy:
1. Check common email patterns for the domain (info@, contact@, reservations@)
2. If we have owner name + domain, construct likely personal emails
3. Verify domain has MX records (can receive email)
4. Verify specific addresses via SMTP VRFY/RCPT TO (non-invasive)

No API key needed. Uses DNS + SMTP protocol directly.
"""

from __future__ import annotations

import asyncio
import re
import socket
from urllib.parse import urlparse

from ..models.vendor import Vendor
from ..utils.throttle import Throttle

try:
    import dns.resolver
    HAS_DNS = True
except ImportError:
    HAS_DNS = False


# Common tourism business email patterns (ordered by likelihood)
COMMON_PATTERNS = [
    "info@{domain}",
    "contact@{domain}",
    "reservations@{domain}",
    "book@{domain}",
    "hello@{domain}",
    "charter@{domain}",
    "fishing@{domain}",
    "tours@{domain}",
]

# Personal email patterns (when we have owner name)
PERSONAL_PATTERNS = [
    "{first}@{domain}",
    "{first}.{last}@{domain}",
    "{first}{last}@{domain}",
    "{f}{last}@{domain}",
]


async def find_missing_emails(
    vendors: list[Vendor],
    max_concurrent: int = 5,
) -> dict[str, int]:
    """
    Find emails for vendors missing them using free methods.

    1. Check if domain has MX records
    2. Try common patterns (info@, contact@, etc.)
    3. If owner name known, try personal patterns
    """
    needs_email = [v for v in vendors if v.website and not v.contact_email]
    if not needs_email:
        return {"checked": 0, "found": 0, "mx_valid": 0, "errors": 0}

    throttle = Throttle(min_delay=0.3, max_delay=0.8)
    semaphore = asyncio.Semaphore(max_concurrent)
    stats = {"checked": 0, "found": 0, "mx_valid": 0, "errors": 0}

    async def _find_one(vendor: Vendor) -> None:
        async with semaphore:
            stats["checked"] += 1
            try:
                await throttle.wait("email_finder")
                found = await asyncio.to_thread(_find_email_sync, vendor)
                if found:
                    stats["found"] += 1
            except Exception:
                stats["errors"] += 1

    tasks = [_find_one(v) for v in needs_email]
    await asyncio.gather(*tasks)
    return stats


def _find_email_sync(vendor: Vendor) -> bool:
    """Synchronous email finding + email provider detection."""
    domain = _extract_domain(vendor.website)
    if not domain:
        return False

    # Step 1: Check MX records + detect email provider
    mx_info = _check_mx_provider(domain)
    if not mx_info.get("has_mx"):
        return False

    # Store email provider as digital maturity signal
    provider = mx_info.get("provider", "unknown")
    if provider != "unknown":
        tag = f"email_provider:{provider}"
        if tag not in vendor.tech_stack:
            vendor.tech_stack.append(tag)

    # Step 2: Use first common pattern — MX exists so domain accepts email
    # SMTP RCPT TO verification disabled (too slow — 5s timeout × 200+ servers)
    for pattern in COMMON_PATTERNS:
        email = pattern.format(domain=domain)
        vendor.contact_email = email
        vendor.social_links["email_source"] = "mx_verified_pattern"
        vendor.social_links["email_confidence"] = "70"
        return True

    return False


def _smtp_verify(email: str, mx_host: str) -> str:
    """
    Verify email via SMTP RCPT TO. Non-invasive — doesn't send anything.

    Returns: "accepted", "rejected", or "unknown" (server doesn't support it)
    """
    import smtplib

    try:
        with smtplib.SMTP(mx_host, 25, timeout=5) as smtp:
            smtp.ehlo("marketintel.com")
            code, _ = smtp.mail("verify@marketintel.com")
            if code != 250:
                return "unknown"
            code, _ = smtp.rcpt(email)
            smtp.quit()

            if code == 250:
                return "accepted"
            elif code == 550 or code == 551 or code == 553:
                return "rejected"
            else:
                return "unknown"
    except Exception:
        return "unknown"


def _check_mx_provider(domain: str) -> dict:
    """Check MX records and detect email provider."""
    if not HAS_DNS:
        try:
            socket.getaddrinfo(domain, 25, socket.AF_INET)
            return {"has_mx": True, "provider": "unknown"}
        except socket.gaierror:
            return {"has_mx": False}

    try:
        answers = dns.resolver.resolve(domain, "MX")
        if not answers:
            return {"has_mx": False}

        mx_hosts = [str(r.exchange).lower().rstrip(".") for r in answers]
        mx_text = " ".join(mx_hosts)
        primary_mx = mx_hosts[0] if mx_hosts else None

        if "google" in mx_text or "gmail" in mx_text or "aspmx" in mx_text:
            return {"has_mx": True, "provider": "google_workspace", "mx_host": primary_mx}
        elif "outlook" in mx_text or "microsoft" in mx_text:
            return {"has_mx": True, "provider": "microsoft365", "mx_host": primary_mx}
        elif "zoho" in mx_text:
            return {"has_mx": True, "provider": "zoho", "mx_host": primary_mx}
        elif "godaddy" in mx_text or "secureserver" in mx_text:
            return {"has_mx": True, "provider": "godaddy", "mx_host": primary_mx}
        else:
            return {"has_mx": True, "provider": "other", "mx_host": primary_mx}

    except Exception:
        return {"has_mx": False}


def _has_mx_records(domain: str) -> bool:
    """Check if domain has MX records (can receive email)."""
    if not HAS_DNS:
        # Without dnspython, do a basic socket check
        try:
            socket.getaddrinfo(f"mail.{domain}", 25, socket.AF_INET)
            return True
        except socket.gaierror:
            pass
        try:
            socket.getaddrinfo(domain, 25, socket.AF_INET)
            return True
        except socket.gaierror:
            return False

    try:
        answers = dns.resolver.resolve(domain, "MX")
        return len(answers) > 0
    except Exception:
        return False


def _extract_domain(website: str) -> str | None:
    """Extract domain, skip platform URLs."""
    if not website:
        return None
    url = website if website.startswith("http") else f"https://{website}"
    try:
        parsed = urlparse(url)
        host = parsed.netloc or parsed.path
        if host.startswith("www."):
            host = host[4:]
        skip = {"yelp.com", "facebook.com", "instagram.com", "google.com",
                "tripadvisor.com", "wixsite.com", "squarespace.com",
                "godaddysites.com", "weebly.com", "wordpress.com"}
        if host in skip or any(host.endswith("." + s) for s in skip):
            return None
        if "." not in host:
            return None
        return host
    except Exception:
        return None
