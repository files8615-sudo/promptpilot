"""
Clock Monitor Service — Site Reliability Engineering (SRE)
Monitors clock drift, monotonic time integrity, and NTP time synchronization health.
Computes a robust median offset from multiple trusted external sources to prevent time spoofing.
Ensures distributed nodes maintain accurate clocks required for Stripe webhook verification.
"""
from __future__ import annotations

import time
import logging
import asyncio
from datetime import datetime, timezone
import httpx

logger = logging.getLogger(__name__)

# Trusted reference sources from our static SSRF allowlist
TRUSTED_TIME_SOURCES = [
    "https://api.groq.com",
    "https://api.openai.com",
    "https://api.stripe.com",
]

# Hardware Monotonic Anchor: captures the difference between wall-clock and monotonic at startup
_startup_time_offset = time.time() - time.monotonic()

# Drift step monitoring and historical tracking
_drift_history: list[float] = []

def track_drift_history(current_drift: float) -> bool:
    """Track history and verify there are no sudden step changes (time travel)."""
    global _drift_history
    _drift_history.append(current_drift)
    if len(_drift_history) > 10:
        _drift_history.pop(0)
    if len(_drift_history) >= 2:
        prev = _drift_history[-2]
        # Step jump of >10s is anomalous and treated as critical security failure
        if abs(current_drift - prev) > 10.0:
            logger.critical("TEMPORAL TRUST BREACH DETECTED: Clock offset stepped by %.3fs (previous offset: %.3fs, current offset: %.3fs)",
                            abs(current_drift - prev), prev, current_drift)
            return False
    return True

def filter_outliers(offsets: list[float], median: float) -> list[float]:
    """Filter out clock sources that deviate by more than 2 seconds from the initial median."""
    if len(offsets) >= 3:
        return [o for o in offsets if abs(o - median) < 2.0]
    return offsets

def query_ntp(server: str, timeout: float = 1.5) -> float | None:
    """Query NTP server via raw UDP socket to get the time offset."""
    import socket
    import struct
    query = bytearray(48)
    query[0] = 0x1b  # LI=0, VN=3, Mode=3 (client)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(timeout)
            local_before = time.time()
            s.sendto(query, (server, 123))
            data, _ = s.recvfrom(48)
            local_after = time.time()
            
            secs, fraction = struct.unpack("!II", data[40:48])
            # NTP epoch starts in 1900, Unix in 1970. Offset is 2208988800.
            ntp_time = secs - 2208988800.0 + (fraction / 2**32)
            local_midpoint = (local_before + local_after) / 2.0
            return local_midpoint - ntp_time
    except Exception as exc:
        logger.debug("Failed to query NTP from %s: %s", server, exc)
        return None

async def async_query_ntp(server: str) -> float | None:
    """Non-blocking asynchronous wrapper for NTP query."""
    return await asyncio.to_thread(query_ntp, server)

async def check_clock_drift() -> dict:
    """
    Measures local system clock drift by querying NTP pools and trusted external API headers.
    Uses robust outlier rejection and a median offset computation to resist spoofing.
    """
    offsets = []
    sources_contacted = []
    
    # 1. Query NTP pools concurrently via asyncio.to_thread
    NTP_SERVERS = ["time.google.com", "time.cloudflare.com", "pool.ntp.org"]
    ntp_tasks = [async_query_ntp(server) for server in NTP_SERVERS]
    ntp_results = await asyncio.gather(*ntp_tasks)
    for server, offset in zip(NTP_SERVERS, ntp_results):
        if offset is not None:
            offsets.append(offset)
            sources_contacted.append(f"ntp://{server}")

    # 2. Query HTTP reference sources concurrently
    from services.security.ssrf_protection import GovernedHTTPClientFactory
    async with GovernedHTTPClientFactory.create_async_client(timeout=3.0) as client:
        tasks = [query_source(client, url) for url in TRUSTED_TIME_SOURCES]
        results = await asyncio.gather(*tasks)
        
        for url, offset in results:
            if offset is not None:
                offsets.append(offset)
                sources_contacted.append(url)

    status = "unknown"
    drift = 0.0
    error = None

    if offsets:
        # Calculate initial median offset
        offsets.sort()
        n = len(offsets)
        if n % 2 == 1:
            initial_median = offsets[n // 2]
        else:
            initial_median = (offsets[n // 2 - 1] + offsets[n // 2]) / 2.0
            
        # Outlier rejection filtering (reject offsets > 2s from initial median)
        filtered_offsets = filter_outliers(offsets, initial_median)
        if not filtered_offsets:
            filtered_offsets = offsets
            
        # Recompute final median from filtered offsets
        filtered_offsets.sort()
        fn = len(filtered_offsets)
        if fn % 2 == 1:
            drift = filtered_offsets[fn // 2]
        else:
            drift = (filtered_offsets[fn // 2 - 1] + filtered_offsets[fn // 2]) / 2.0
            
        # Hardware Monotonic Anchor Validation
        current_mono_offset = time.time() - time.monotonic()
        mono_drift = current_mono_offset - _startup_time_offset
        
        abs_drift = abs(drift)
        
        if abs_drift > 5.0 and abs(mono_drift) < 0.5:
            # NTP claims our clock is off by >5s, but our internal monotonic anchor shows the hardware clock
            # hasn't stepped or drifted meaningfully since process start.
            # This indicates external NTP manipulation or spoofing.
            status = "critical"
            error = "NTP TRUST BREACH: External drift >5s but local hardware monotonic anchor is stable. Spoofing detected."
            logger.critical(error)
        else:
            # Track drift history and check for anomalies/jumps
            anomaly_detected = not track_drift_history(drift)
                
            if anomaly_detected or abs_drift > 300.0:  # > 5 minutes or step jump is critical
                status = "critical"
                logger.critical("CRITICAL CLOCK DRIFT/STEP DETECTED: median skew is %.3fs across sources %s", drift, sources_contacted)
            elif abs_drift > 5.0:  # > 5 seconds is degraded
                status = "degraded"
                logger.warning("Clock drift degraded: median skew is %.3fs across sources %s", drift, sources_contacted)
            else:
                status = "healthy"
                logger.info("Clock sync verified: median skew is %.3fs across sources %s", drift, sources_contacted)
    else:
        status = "unavailable"
        error = "All NTP and trusted HTTP time sources failed to respond or returned invalid headers"
        logger.warning(error)

    # Monotonic time verification (checks if monotonic time matches time.time progression)
    monotonic_ok = True
    t1_time, t1_mono = time.time(), time.monotonic()
    await asyncio.sleep(0.01)
    t2_time, t2_mono = time.time(), time.monotonic()
    
    time_diff = t2_time - t1_time
    mono_diff = t2_mono - t1_mono
    
    if time_diff < 0 or abs(time_diff - mono_diff) > 0.05:
        monotonic_ok = False
        logger.error("SYSTEM CLOCK INCONSISTENCY: time.time() stepped or drifted from time.monotonic()")

    return {
        "status": status,
        "drift_seconds": round(drift, 3),
        "reference_sources": sources_contacted,
        "local_time_utc": datetime.now(timezone.utc).isoformat(),
        "monotonic_consistent": monotonic_ok,
        "error": error
    }

async def query_source(client: httpx.AsyncClient, url: str) -> tuple[str, float | None]:
    """Queries a single source and calculates its relative offset."""
    local_before = time.time()
    try:
        resp = await client.head(url)
        date_str = resp.headers.get("Date")
        if date_str:
            parsed_date = email_parse_date(date_str)
            if parsed_date:
                local_after = time.time()
                local_midpoint = (local_before + local_after) / 2.0
                reference_time = parsed_date.replace(tzinfo=timezone.utc).timestamp()
                offset = local_midpoint - reference_time
                return url, offset
    except Exception as exc:
        logger.debug("Failed to query clock reference from %s: %s", url, exc)
    return url, None

def email_parse_date(date_str: str) -> datetime | None:
    """Parses standard RFC 2822/1123 HTTP Date header values."""
    import email.utils
    try:
        parsed = email.utils.parsedate_to_datetime(date_str)
        return parsed
    except Exception:
        return None
