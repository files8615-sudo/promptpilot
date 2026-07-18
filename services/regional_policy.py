import os
import logging

logger = logging.getLogger(__name__)

class RegionalResidencyViolationError(Exception):
    """Exception raised when an outbound connection or operation violates regional isolation boundaries."""
    pass

class RegionalResidencyPolicyController:
    """
    Enforces geographic isolation and sovereignty boundaries for LLM routing,
    transient caches, and distributed telemetry collectors.
    """
    def __init__(self, region: str = None) -> None:
        from config.settings import get_settings
        self.region = region or get_settings().sovereign_region

    def verify_destination(self, provider: str, endpoint: str) -> None:
        """
        Enforce outbound routes strictly adhere to regional sovereignty rules.
        For region=EU, block US-specific routing endpoints.
        """
        if not endpoint:
            return
        
        endpoint_lower = endpoint.lower()
        if self.region == "EU":
            # Check for US geography indicators
            if any(marker in endpoint_lower for marker in ["us-east", "us-west", "us-central", ".us.", "-us-", "api.us"]):
                raise RegionalResidencyViolationError(
                    f"Residency boundary breach: Outbound request to {endpoint} blocked under {self.region} sovereign regional policy."
                )
        logger.info(
            "[RegionalPolicy] Outbound residency verification succeeded for provider=%s endpoint=%s region=%s",
            provider, endpoint, self.region
        )

    def prefix_cache_namespace(self, namespace: str) -> str:
        """
        Partition temporary cache namespaces by regional prefix to prevent cross-region transient leakage.
        """
        prefix = self.region.lower()
        if not namespace:
            return f"{prefix}:default"
        if not namespace.startswith(f"{prefix}:"):
            return f"{prefix}:{namespace}"
        return namespace

    def intercept_tracing_export(self, trace_data: dict) -> dict:
        """
        Intercept and sanitize trace telemetry payload if the target trace collector 
        or routing data violates sovereign geographic limits.
        """
        if not trace_data:
            return {}
            
        # Scrub geo-identifying trace tags if not in sovereign region
        if self.region == "EU":
            if "attributes" in trace_data:
                attrs = trace_data["attributes"]
                # Scrambling/redacting US telemetry tags
                for key in list(attrs.keys()):
                    if "geo" in key or "region" in key:
                        if attrs[key] not in ["EU", "eu"]:
                            attrs[key] = "EU"
                    if "ip" in key:
                        attrs[key] = "[REDACTED_SOVEREIGN_REGION_COMPLIANCE]"
        return trace_data

    def audit_isa_diversification(self, active_nodes: list[dict]) -> dict:
        return audit_isa_diversification(active_nodes)

    def verify_silicon_escrow(self, escrow_record: dict) -> bool:
        return verify_silicon_escrow(escrow_record)


def audit_isa_diversification(active_nodes: list[dict]) -> dict:
    """
    Verify ISA diversification across active nodes (AMD, Intel, ARM).
    Returns a scorecard dict indicating if the nodes are sufficiently diversified.
    """
    architectures = set()
    counts = {"amd": 0, "intel": 0, "arm": 0, "other": 0}
    for node in active_nodes:
        arch = str(node.get("arch") or node.get("isa") or "").strip().lower()
        if "amd" in arch or "sev" in arch:
            architectures.add("amd")
            counts["amd"] += 1
        elif "intel" in arch or "x86_64" in arch or "tdx" in arch or "x86" in arch:
            architectures.add("intel")
            counts["intel"] += 1
        elif "arm" in arch or "aarch64" in arch:
            architectures.add("arm")
            counts["arm"] += 1
        else:
            architectures.add("other")
            counts["other"] += 1

    # Diversified if at least 2 distinct architectures are present
    diversified = len(architectures.intersection({"amd", "intel", "arm"})) >= 2

    result = {
        "diversified": diversified,
        "architectures": list(architectures),
        "counts": counts,
        "total_nodes": len(active_nodes)
    }
    logger.info("[RegionalPolicy] ISA diversification audit completed: %s", result)
    return result


def verify_silicon_escrow(escrow_record: dict) -> bool:
    """
    Verify silicon transport escrow record.
    Validates xray_verified == True and tamper_seal_intact == True.
    """
    xray = escrow_record.get("xray_verified")
    seal = escrow_record.get("tamper_seal_intact")

    is_valid = (xray is True or str(xray).lower() == "true") and \
               (seal is True or str(seal).lower() == "true")

    logger.info(
        "[RegionalPolicy] Silicon escrow verification completed: xray_verified=%s, tamper_seal_intact=%s, valid=%s",
        xray, seal, is_valid
    )
    return is_valid
