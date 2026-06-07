import json
import logging
from typing import Any, Dict, List
from redis.asyncio import Redis

logger = logging.getLogger(__name__)

class PolicyEvaluationError(Exception):
    """Exception raised for errors in the policy evaluation."""
    pass

class PolicyEngineV2:
    """
    Centralized Policy-as-Code engine for multi-tenant AI platform.
    Evaluates requests based on tenant-specific rules fetched from Redis cache.
    """
    
    def __init__(self, redis_client: Redis):
        self.redis = redis_client

    async def _get_tenant_rules(self, tenant_id: str) -> List[Dict[str, Any]]:
        """
        Fetch policy rules for a specific tenant from Redis.
        """
        try:
            cache_key = f"tenant:{tenant_id}:policies"
            rules_data = await self.redis.get(cache_key)
            if not rules_data:
                return []
            return json.loads(rules_data)
        except Exception as e:
            logger.error(f"Error fetching rules for tenant %s: %s", tenant_id, e, exc_info=True)
            return []

    def _extract_field(self, context: Dict[str, Any], field_path: str) -> Any:
        """
        Extract a nested field from the context using dot notation.
        """
        parts = field_path.split('.')
        value = context
        for part in parts:
            if isinstance(value, dict) and part in value:
                value = value[part]
            else:
                return None
        return value

    def _evaluate_condition(self, condition: str, rules: List[Dict[str, Any]], context: Dict[str, Any]) -> bool:
        """
        Evaluate a composite condition (AND/OR).
        """
        if not rules:
            return True

        if condition.upper() == "AND":
            for rule in rules:
                if not self._evaluate_rule(rule, context):
                    return False
            return True
        elif condition.upper() == "OR":
            for rule in rules:
                if self._evaluate_rule(rule, context):
                    return True
            return False
        else:
            raise PolicyEvaluationError(f"Unsupported condition logic: {condition}")

    def _evaluate_rule(self, rule: Dict[str, Any], context: Dict[str, Any]) -> bool:
        """
        Evaluate a single rule or a nested composite rule.
        """
        if "condition" in rule and "rules" in rule:
            return self._evaluate_condition(rule["condition"], rule["rules"], context)
        
        field = rule.get("field")
        operator = rule.get("operator")
        expected_value = rule.get("value")

        if not field or not operator:
            logger.warning("Invalid rule definition: %s", rule)
            return False

        actual_value = self._extract_field(context, field)

        try:
            if operator == "==":
                return actual_value == expected_value
            elif operator == "!=":
                return actual_value != expected_value
            elif operator == ">":
                return actual_value is not None and actual_value > expected_value
            elif operator == ">=":
                return actual_value is not None and actual_value >= expected_value
            elif operator == "<":
                return actual_value is not None and actual_value < expected_value
            elif operator == "<=":
                return actual_value is not None and actual_value <= expected_value
            elif operator == "IN":
                return actual_value is not None and actual_value in expected_value
            elif operator == "NOT_IN":
                return actual_value is not None and actual_value not in expected_value
            else:
                logger.warning("Unsupported operator: %s", operator)
                return False
        except TypeError as e:
            logger.error("Type error during evaluation of rule %s: %s", rule, e)
            return False

    async def evaluate_request(self, tenant_id: str, request_context: Dict[str, Any]) -> Dict[str, str]:
        """
        Evaluate the incoming request context against the tenant's policies.
        Returns a dictionary indicating the action to take and the reason.
        """
        try:
            policies = await self._get_tenant_rules(tenant_id)
            
            if not policies:
                return {"action": "allow", "reason": "No policies defined, defaulting to allow."}

            for policy in policies:
                action = policy.get("action", "deny")
                rule_definition = policy.get("rule", {})
                
                if self._evaluate_rule(rule_definition, request_context):
                    return {
                        "action": action,
                        "reason": policy.get("description", f"Policy rule matched resulting in {action}.")
                    }

            return {"action": "allow", "reason": "No policies matched, defaulting to allow."}

        except Exception as e:
            logger.error("Error during policy evaluation for tenant %s: %s", tenant_id, e, exc_info=True)
            return {"action": "deny", "reason": "Internal policy engine error."}
