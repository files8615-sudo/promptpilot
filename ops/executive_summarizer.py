class ExecutiveSummarizer:
    """
    Human Cognitive Load Reduction.
    Takes hundreds of raw JSON drift/rollout events and turns them into a 3-sentence summary.
    """
    
    def generate_summary(self, recent_events: list) -> str:
        """
        In production, this would use a fast local LLM or prompt call.
        """
        # Mock logic based on event patterns
        has_latency_spike = any("latency_spike" in e for e in recent_events)
        has_failover = any("auto_failover" in e for e in recent_events)
        
        if has_latency_spike and has_failover:
            return (
                "Anthropic latency increased 38% after rollout r-8821. "
                "12 enterprise tenants impacted. "
                "Auto-failover reduced projected SLA breach from 18m to 90s."
            )
            
        return "System operating normally. No major incidents or config drifts detected in the last 4 hours."
