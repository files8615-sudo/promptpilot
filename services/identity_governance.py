"""
Adaptive Identity Governance Engine -- v1.0
Computes multi-dimensional risk scoring for sessions, including travel velocity (impossible travel),
device characteristic drift, and behavioral anomalies.
"""
from __future__ import annotations

import hashlib
import logging
import math
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# Hardcoded IP geolocation maps for simulated environment & tests
_IP_GEO_MAP = {
    "1.1.1.1": (51.5074, -0.1278),   # London, UK
    "2.2.2.2": (40.7128, -74.0060),  # New York, USA
    "8.8.8.8": (37.7749, -122.4194), # San Francisco, USA
}

@dataclass
class IdentitySessionState:
    user_id: str
    last_ip: str
    last_coordinates: Tuple[float, float]
    last_seen_at: float
    device_fingerprint: str
    request_count: int = 1
    violations: List[str] = field(default_factory=list)

class AdaptiveIdentityEngine:
    """
    State-of-the-art identity anomaly scoring engine.
    Runs real-time calculations on travel speed, client drift, and behavioral telemetry.
    """

    def __init__(self):
        # Memory-backed cache for session profiles; in production backed by Redis
        self._profiles: Dict[str, IdentitySessionState] = {}

    def _resolve_coordinates(self, ip: str) -> Tuple[float, float]:
        """Resolve IP address deterministically to lat/lon coordinates."""
        if ip in _IP_GEO_MAP:
            return _IP_GEO_MAP[ip]
        
        # Consistent hash-based fallback for any other IP to yield stable mock coordinates
        h = int(hashlib.md5(ip.encode()).hexdigest(), 16)
        lat = ((h % 180) - 90.0)
        lon = ((h // 180 % 360) - 180.0)
        return lat, lon

    def _haversine_distance(self, p1: Tuple[float, float], p2: Tuple[float, float]) -> float:
        """Calculate great-circle distance in kilometers using Haversine formula."""
        lat1, lon1 = p1
        lat2, lon2 = p2
        
        R = 6371.0  # Earth's radius in km
        
        dlat = math.radians(lat2 - lat1)
        dlon = math.radians(lon2 - lon1)
        
        a = (math.sin(dlat / 2) ** 2 + 
             math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2)
        c = 2 * math.asin(math.sqrt(a))
        
        return R * c

    def evaluate_request(
        self,
        user_id: str,
        ip: str,
        device_fingerprint: str,
        current_time: Optional[float] = None
    ) -> Tuple[int, List[str]]:
        """
        Evaluate session safety context. Returns Tuple[risk_score, signals].
        risk_score: 0 to 100
        """
        now = current_time or time.time()
        coords = self._resolve_coordinates(ip)
        
        score = 0
        signals = []
        
        # Load previous session state
        state = self._profiles.get(user_id)
        
        if not state:
            # First time seeing user in this session window
            self._profiles[user_id] = IdentitySessionState(
                user_id=user_id,
                last_ip=ip,
                last_coordinates=coords,
                last_seen_at=now,
                device_fingerprint=device_fingerprint
            )
            return 0, []

        # ── 1. Impossible Travel Calculation ──────────────────────────
        time_delta_sec = now - state.last_seen_at
        if time_delta_sec > 0 and ip != state.last_ip:
            dist_km = self._haversine_distance(state.last_coordinates, coords)
            hours = time_delta_sec / 3600.0
            velocity = dist_km / hours if hours > 0 else 0
            
            # If speed exceeds commercial jet speed (~1000 km/h)
            if velocity > 1000.0 and dist_km > 50.0:
                score += 45
                signals.append(f"impossible_travel:velocity={velocity:.1f}km/h:distance={dist_km:.1f}km")
                state.violations.append("impossible_travel")
            elif velocity > 200.0 and dist_km > 20.0:
                # Suspicious speed (e.g. driving/train transitions that seem unlikely)
                score += 15
                signals.append(f"suspicious_velocity={velocity:.1f}km/h")

        # ── 2. Device Character Drift ──────────────────────────────
        if device_fingerprint != state.device_fingerprint:
            score += 35
            signals.append("device_characteristic_drift")
            state.violations.append("device_drift")

        # ── 3. Session Request Velocity Anomaly ──────────────────────
        state.request_count += 1
        if state.request_count > 100:
            score += 10
            signals.append("session_request_volume_anomaly")

        # Update cached profile state
        state.last_ip = ip
        state.last_coordinates = coords
        state.last_seen_at = now
        state.device_fingerprint = device_fingerprint

        score = min(100, max(0, score))
        return score, signals

# Global singleton engine
_identity_engine: Optional[AdaptiveIdentityEngine] = None

def get_identity_engine() -> AdaptiveIdentityEngine:
    global _identity_engine
    if _identity_engine is None:
        _identity_engine = AdaptiveIdentityEngine()
    return _identity_engine
