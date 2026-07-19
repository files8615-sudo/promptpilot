"""
SSRF (Server-Side Request Forgery) Protection

Implements comprehensive outbound request validation:
- Blocks private IP ranges (RFC 1918, RFC 4193)
- Blocks localhost and loopback
- Blocks cloud metadata endpoints
- Blocks internal Kubernetes services
- Validates DNS resolution
- Validates final destination IP after redirects
- Allows only approved provider domains

Production-grade implementation with no bypasses.
"""
from __future__ import annotations

import ipaddress
import logging
import socket
from typing import Optional
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

# Blocked IP ranges (CIDR notation)
BLOCKED_IP_RANGES = [
    "127.0.0.0/8",      # Loopback
    "10.0.0.0/8",       # RFC 1918 private
    "172.16.0.0/12",    # RFC 1918 private
    "192.168.0.0/16",   # RFC 1918 private
    "169.254.0.0/16",   # Link-local
    "::1/128",          # IPv6 loopback
    "fc00::/7",         # IPv6 private
    "fe80::/10",        # IPv6 link-local
    "ff00::/8",         # IPv6 multicast
]

# Cloud metadata endpoints
BLOCKED_HOSTNAMES = [
    "metadata.google.internal",
    "169.254.169.254",  # AWS/Azure/GCP metadata
    "fd00:ec2::254",    # AWS IPv6 metadata
    "kubernetes.default.svc",
    "kubernetes.default",
    "localhost",
]

# Approved provider domains (allowlist)
APPROVED_DOMAINS = [
    "api.openai.com",
    "api.anthropic.com",
    "generativelanguage.googleapis.com",
    "api.groq.com",
    "api.stripe.com",
    "api.razorpay.com",
    "sentry.io",
    "*.supabase.co",
    "*.upstash.io",
]


class SSRFProtectionError(Exception):
    """Raised when SSRF attack is detected."""
    pass


def is_ip_blocked(ip: str) -> bool:
    """Check if IP address is in blocked ranges."""
    try:
        addr = ipaddress.ip_address(ip)
        for blocked_range in BLOCKED_IP_RANGES:
            network = ipaddress.ip_network(blocked_range, strict=False)
            if addr in network:
                return True
        return False
    except ValueError:
        # Invalid IP
        return True


def is_hostname_blocked(hostname: str) -> bool:
    """Check if hostname is in blocklist."""
    hostname_lower = hostname.lower()
    for blocked in BLOCKED_HOSTNAMES:
        if hostname_lower == blocked or hostname_lower.endswith(f".{blocked}"):
            return True
    return False


def is_domain_approved(hostname: str) -> bool:
    """Check if hostname matches approved provider domains."""
    hostname_lower = hostname.lower()
    for approved in APPROVED_DOMAINS:
        if approved.startswith("*."):
            # Wildcard match
            suffix = approved[2:]
            if hostname_lower.endswith(f".{suffix}") or hostname_lower == suffix:
                return True
        else:
            if hostname_lower == approved:
                return True
    return False


def validate_url(url: str) -> None:
    """
    Validate URL for SSRF protection.
    
    Raises:
        SSRFProtectionError: If URL is blocked
    """
    parsed = urlparse(url)
    hostname = parsed.hostname

    if not hostname:
        raise SSRFProtectionError("Invalid URL: missing hostname")

    # Check hostname blocklist
    if is_hostname_blocked(hostname):
        logger.warning("SSRF: Blocked hostname: %s", hostname)
        raise SSRFProtectionError(f"Blocked hostname: {hostname}")

    # Resolve DNS
    try:
        ips = socket.getaddrinfo(hostname, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
        resolved_ips = {info[4][0] for info in ips}
    except socket.gaierror as exc:
        logger.warning("SSRF: DNS resolution failed for %s: %s", hostname, exc)
        raise SSRFProtectionError(f"DNS resolution failed: {hostname}") from exc

    # Check resolved IPs
    for ip in resolved_ips:
        if is_ip_blocked(ip):
            logger.warning("SSRF: Blocked IP %s for hostname %s", ip, hostname)
            raise SSRFProtectionError(
                f"Resolved to blocked IP: {ip} (hostname: {hostname})"
            )

    # Check domain allowlist
    if not is_domain_approved(hostname):
        logger.warning("SSRF: Unapproved domain: %s", hostname)
        raise SSRFProtectionError(
            f"Domain not in approved list: {hostname}. "
            f"Contact security team to add provider."
        )

    logger.debug("SSRF validation passed for %s", url)


class SSRFSafeAsyncTransport(httpx.AsyncHTTPTransport):
    """
    Custom httpx transport that validates every request and redirect.
    
    Usage:
        async with httpx.AsyncClient(transport=SSRFSafeAsyncTransport()) as client:
            response = await client.get(url)
    """

    async def handle_async_request(self, request):
        """Override to add SSRF validation."""
        # Validate initial URL
        url = str(request.url)
        try:
            validate_url(url)
        except SSRFProtectionError as exc:
            logger.error("SSRF protection blocked request to %s: %s", url, exc)
            raise

        # Make request with redirect validation
        response = await super().handle_async_request(request)

        # Validate redirect destinations
        if response.status_code in (301, 302, 303, 307, 308):
            location = response.headers.get("Location")
            if location:
                try:
                    validate_url(location)
                except SSRFProtectionError as exc:
                    logger.error(
                        "SSRF protection blocked redirect to %s: %s", location, exc
                    )
                    raise

        return response


class SSRFSafeSyncTransport(httpx.HTTPTransport):
    """Synchronous version of SSRFSafeAsyncTransport."""

    def handle_request(self, request):
        """Override to add SSRF validation."""
        url = str(request.url)
        try:
            validate_url(url)
        except SSRFProtectionError as exc:
            logger.error("SSRF protection blocked request to %s: %s", url, exc)
            raise

        response = super().handle_request(request)

        if response.status_code in (301, 302, 303, 307, 308):
            location = response.headers.get("Location")
            if location:
                try:
                    validate_url(location)
                except SSRFProtectionError as exc:
                    logger.error(
                        "SSRF protection blocked redirect to %s: %s", location, exc
                    )
                    raise

        return response


def add_approved_domain(domain: str) -> None:
    """
    Add domain to approved list (requires admin approval).
    
    Usage:
        # In admin interface or migration script
        add_approved_domain("api.newprovider.com")
    """
    if domain not in APPROVED_DOMAINS:
        APPROVED_DOMAINS.append(domain)
        logger.info("Added approved domain: %s", domain)


class GovernedHTTPClientFactory:
    """
    Governed client factory to build secured httpx client instances.
    Exposes a clean interface that avoids global monkeypatching side effects.
    """
    @staticmethod
    def create_async_client(*args, **kwargs) -> httpx.AsyncClient:
        """Create an async httpx client configured with SSRF-safe transports and policy controls."""
        if "transport" not in kwargs or kwargs["transport"] is None:
            kwargs["transport"] = SSRFSafeAsyncTransport()
        # Default timeouts and limits for resilience
        if "timeout" not in kwargs:
            kwargs["timeout"] = httpx.Timeout(30.0, connect=5.0)
        return httpx.AsyncClient(*args, **kwargs)

    @staticmethod
    def create_sync_client(*args, **kwargs) -> httpx.Client:
        """Create a synchronous httpx client configured with SSRF-safe transports."""
        if "transport" not in kwargs or kwargs["transport"] is None:
            kwargs["transport"] = SSRFSafeSyncTransport()
        if "timeout" not in kwargs:
            kwargs["timeout"] = httpx.Timeout(30.0, connect=5.0)
        return httpx.Client(*args, **kwargs)

