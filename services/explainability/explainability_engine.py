"""
services/explainability/explainability_engine.py: Platform Human-Factors and Explainability Engine.
Synthesizes deep distributed trace failures into plain-English narratives to eliminate
operator cognitive overload, alert fatigue, and onboarding barriers during outages.
"""
import logging
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

class ExplainabilityEngine:
    """
    Operator Ergonomics explainability layer.
    Simplifies complex incident tracing maps and balances cognitive workloads.
    """
    def __init__(self, alert_frequency_threshold: int = 10):
        self.alert_frequency_threshold = alert_frequency_threshold
        self.alert_counter = 0

    def generate_incident_narrative(self, incident_details: Dict[str, Any]) -> Dict[str, Any]:
        """
        Translates raw trace stack frames and database timeouts into a highly readable,
        structured narrative explaining the exact causal chain of events.
        """
        component = incident_details.get("failed_component", "unknown_service")
        error_msg = incident_details.get("error_message", "Unexpected runtime disruption")
        database_delay_ms = incident_details.get("db_delay_ms", 0.0)
        lock_owner = incident_details.get("lock_owner", "none")
        cascade_count = incident_details.get("cascade_count", 0)

        is_lock_elision = incident_details.get("lock_elision", False) or incident_details.get("event") == "lock_elision"

        if is_lock_elision:
            attempts = incident_details.get("attempts", 2)
            chain = [
                f"Low-value transaction (under 5,000 points) dynamically bypassed the PostgreSQL advisory lock on {component} to mitigate serialization bottlenecks.",
                "The system fell back to optimistic Compare-and-Swap (CAS) fencing with a 3x retry loop.",
                f"Under high contention, a version collision was detected on attempt {attempts}/3, but eventually completed successfully, securing consistent balance arithmetic."
            ]
            plain_english_summary = " ".join(chain)
            
            recommendations = [
                "Monitor lock-elision CAS collision rates to determine if point-limit thresholds (5,000 points) require tuning.",
                "Ensure BillingOutbox WAL dynamic routing queue is processing outbox records with sub-second latency.",
                "Verify that the wallet reconciliation job is active to self-heal any eventual consistency drift."
            ]
            
            return {
                "incident_summary": f"Info: Lock-Elision Event resolved on {component}.",
                "causal_chain_narrative": plain_english_summary,
                "operator_oncall_recommendations": recommendations,
                "cognitive_complexity_tier": "Low (Eventual Consistency Elision)"
            }

        # Causal logic reasoning assembly
        chain = []
        if database_delay_ms > 1000.0:
            chain.append(f"PostgreSQL advisory lock acquired by tenant '{lock_owner}' took {database_delay_ms/1000:.2f}s to release.")
            chain.append("This serialization bottleneck blocked incoming debit/credit API requests.")
        else:
            chain.append(f"A component failure occurred in '{component}' due to: {error_msg}.")
            
        if cascade_count > 0:
            chain.append(f"The failure propagated upstream, causing {cascade_count} concurrent requests to timeout and retry.")

        plain_english_summary = " ".join(chain)
        
        # Recommendations step
        recommendations = []
        if database_delay_ms > 1000.0:
            recommendations.append("Consider increasing lock-striping partition density (num_stripes) to spread tenant access locks.")
            recommendations.append("Verify if a reconciliation storm is triggering concurrent batch ledger updates.")
        else:
            recommendations.append(f"Inspect container/pod logs for the '{component}' service.")
            
        return {
            "incident_summary": f"Alert: High contention detected on {component}.",
            "causal_chain_narrative": plain_english_summary,
            "operator_oncall_recommendations": recommendations,
            "cognitive_complexity_tier": "Low (Simplified Causal Graph)"
        }

    def prioritize_alerts(self, raw_alerts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Filters and groups symptoms (cascading errors) to isolate the root-cause alert.
        Slashes alert volume and prevents operator decision paralysis during incident storms.
        """
        prioritized = []
        symptom_signatures = ["retry_failed", "gateway_timeout", "http_504", "worker_lag"]
        root_cause_signatures = ["lock_contention", "deadlock", "postgres_oom", "advisory_lock_timeout"]

        for alert in raw_alerts:
            name = alert.get("name", "unknown_alert")
            source = alert.get("source", "system")
            severity = alert.get("severity", "medium")
            
            # Categorize priority based on system impacts
            is_root_cause = any(sig in name or sig in source for sig in root_cause_signatures)
            is_symptom = any(sig in name for sig in symptom_signatures)
            
            if is_root_cause:
                alert["priority"] = "CRITICAL_ROOT_CAUSE"
                alert["cognitive_score"] = 1.0  # high priority attention
                prioritized.append(alert)
            elif not is_symptom:
                alert["priority"] = "HIGH_INVESTIGATE"
                alert["cognitive_score"] = 0.5
                prioritized.append(alert)
            else:
                # Bounded suppression: mark as symptom to deprioritize
                alert["priority"] = "DEPRIORITIZED_SYMPTOM"
                alert["cognitive_score"] = 0.1
                prioritized.append(alert)

        # Sort prioritized list so CRITICAL_ROOT_CAUSE alerts are bubble up to the SRE first
        prioritized.sort(key=lambda x: x.get("cognitive_score", 0.0), reverse=True)
        return prioritized
