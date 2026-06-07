from typing import Dict, Any

class CopilotDiagnostics:
    """
    RCA Automation and Blast Radius estimation for operations teams.
    Transforms raw metrics into plain-English answers for SREs.
    """
    
    def analyze_incident(self, incident_data: Dict[str, Any]) -> Dict[str, str]:
        """Provides English explanations for the stabilization cockpit."""
        
        # 1. Root Cause Analysis
        rca = self._determine_root_cause(incident_data)
        
        # 2. Recommended Fix
        fix = self._recommend_fix(rca)
        
        # 3. Blast Radius
        blast_radius = self._estimate_blast_radius(incident_data)
        
        return {
            "why_is_this_happening": rca,
            "recommended_fix": fix,
            "blast_radius_estimate": blast_radius
        }
        
    def _determine_root_cause(self, data: Dict[str, Any]) -> str:
        if data.get("error_rate") > 0.1 and data.get("provider") == "openai":
            return "OpenAI API is exhibiting high latency and 500 errors, causing upstream routing failures."
        return "Unknown failure in the routing layer."
        
    def _recommend_fix(self, rca: str) -> str:
        if "OpenAI" in rca:
            return "Trigger failover to Azure OpenAI or Anthropic via the Policy Engine. No code changes required."
        return "Check system logs and revert to the previous known-good configuration."
        
    def _estimate_blast_radius(self, data: Dict[str, Any]) -> str:
        affected_tenants = data.get("affected_tenants", 0)
        if affected_tenants > 100:
            return f"CRITICAL: Estimated {affected_tenants} tenants affected across US-East."
        return f"Isolated to {affected_tenants} tenants. Low impact."
