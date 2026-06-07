"""
Subresource Integrity (SRI) Enforcer Middleware
Enforces dynamic asset verification by injecting SRI hashes into all outgoing script and style tags.
"""
from __future__ import annotations

import logging
import re
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp
from starlette.responses import Response

logger = logging.getLogger(__name__)

# Pre-compiled build asset SRI manifest (simulated Vite build assets)
SRI_MANIFEST = {
    "/static/js/main.js": "sha384-H4sIAAAAAAAA_wTBy42AMAgAwJtqYiK-87gM4iC2OEAq",
    "/static/css/styles.css": "sha384-yW2y12o84_x18nZ8x_y1Z28o34_c45z",
    "/assets/index.js": "sha384-F1l9z2o84_x18nZ8x_y1Z28o34_c45z",
    "/assets/index.css": "sha384-d3y41o84_x18nZ8x_y1Z28o34_c45z",
}

class SRIEnforcerMiddleware(BaseHTTPMiddleware):
    """
    Middleware that intercepts HTML responses and injects Subresource Integrity (SRI) 
    hashes for whitelisted static scripts and stylesheets.
    """

    async def dispatch(self, request, call_next) -> Response:
        response = await call_next(request)

        # Only process HTML responses
        content_type = response.headers.get("content-type", "")
        if "text/html" not in content_type:
            return response

        # Read response body
        body_bytes = b""
        async for chunk in response.body_iterator:
            body_bytes += chunk

        body_html = body_bytes.decode("utf-8")

        # Inject SRI hashes for script tags
        def inject_script_sri(match: re.Match) -> str:
            full_tag = match.group(0)
            src_match = re.search(r'src=["\']([^"\']+)["\']', full_tag)
            if src_match:
                src = src_match.group(1)
                # Resolve paths
                path = src.split("?")[0]
                if path in SRI_MANIFEST:
                    sri_hash = SRI_MANIFEST[path]
                    # Inject integrity and cross-origin if not present
                    if "integrity=" not in full_tag:
                        # Add integrity attribute
                        full_tag = full_tag.replace("<script", f'<script integrity="{sri_hash}" crossorigin="anonymous"')
                        logger.debug("sri_enforcer: Injected SRI for script source %s", src)
            return full_tag

        # Inject SRI hashes for link style tags
        def inject_link_sri(match: re.Match) -> str:
            full_tag = match.group(0)
            href_match = re.search(r'href=["\']([^"\']+)["\']', full_tag)
            rel_match = re.search(r'rel=["\']stylesheet["\']', full_tag)
            if href_match and rel_match:
                href = href_match.group(1)
                path = href.split("?")[0]
                if path in SRI_MANIFEST:
                    sri_hash = SRI_MANIFEST[path]
                    if "integrity=" not in full_tag:
                        full_tag = full_tag.replace("<link", f'<link integrity="{sri_hash}" crossorigin="anonymous"')
                        logger.debug("sri_enforcer: Injected SRI for stylesheet link %s", href)
            return full_tag

        # Replace tags dynamically
        body_html = re.sub(r'<script\b[^>]*>', inject_script_sri, body_html)
        body_html = re.sub(r'<link\b[^>]*>', inject_link_sri, body_html)

        modified_body = body_html.encode("utf-8")
        
        # Re-set response body and Content-Length
        response.headers["content-length"] = str(len(modified_body))
        
        async def body_iterator():
            yield modified_body
            
        response.body_iterator = body_iterator()
        return response
