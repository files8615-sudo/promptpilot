from typing import Dict, Any

class EscalationMatrix:
    """
    Codifies SLO ownership and Escalation Matrices.
    Routes incidents to the right team based on the SLO that was breached.
    """
    
    # Define teams and their on-call rotas (mocked)
    TEAMS = {
        "platform_routing": {"pagerduty_id": "PQR123", "slack": "#incidents-routing"},
        "auth_security": {"pagerduty_id": "PQR456", "slack": "#incidents-auth"},
        "policy_engine": {"pagerduty_id": "PQR789", "slack": "#incidents-policy"}
    }
    
    # Map SLO names to the owning team
    SLO_OWNERSHIP = {
        "router_latency_p99": "platform_routing",
        "router_availability": "platform_routing",
        "auth_token_refresh": "auth_security",
        "budget_gate_latency": "auth_security",
        "policy_eval_latency": "policy_engine"
    }

    def handle_slo_breach(self, slo_name: str, breach_data: Dict[str, Any]) -> str:
        """Trigger an escalation when an SLO is breached."""
        owner = self.SLO_OWNERSHIP.get(slo_name)
        if not owner:
            # Fallback to general SRE
            return self._escalate("general_sre", f"UNOWNED SLO BREACH: {slo_name}", breach_data)
            
        team_config = self.TEAMS.get(owner)
        return self._escalate(owner, f"SLO BREACH: {slo_name}", breach_data, team_config)

    def _escalate(self, team: str, title: str, data: Dict[str, Any], config: Dict[str, str] = None) -> str:
        # In reality, this hits the PagerDuty API
        pd = config.get("pagerduty_id") if config else "DEFAULT_PD"
        slack = config.get("slack") if config else "#incidents-general"
        
        msg = f"Escalating to {team} via PD({pd}) and Slack({slack}). Title: {title}"
        print(f"[ESCALATION] {msg}")
        return msg
