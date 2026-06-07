from __future__ import annotations

import logging
from typing import Any, Dict, List

logger = logging.getLogger(__name__)


class PolicyEngine:
    """A lightweight policy-as-code engine.

    Policies are simple dicts with the shape:
      {
        'id': 'policy-1',
        'effect': 'allow'|'deny'|'require_approval',
        'conditions': [ { 'field': 'action', 'op': 'in', 'value': ['delete'] }, ... ]
      }

    Supported ops: 'in', '==', '!=', 'contains', 'gte', 'lte'
    """

    def __init__(self):
        self._policies: List[Dict[str, Any]] = []

    def add_policy(self, policy: Dict[str, Any]) -> None:
        self._policies.append(policy)
        logger.info('policy_engine: added policy %s', policy.get('id'))

    def evaluate(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Evaluate all policies against the context. Returns the strongest decision.

        Decision precedence: deny > require_approval > allow (default allow)
        Returns: { 'decision': 'allow'|'deny'|'require_approval', 'matched': [policy_ids] }
        """
        decision = 'allow'
        matched = []
        for p in self._policies:
            if self._matches(p, context):
                matched.append(p.get('id'))
                eff = p.get('effect', 'allow')
                if eff == 'deny':
                    decision = 'deny'
                    break
                if eff == 'require_approval' and decision != 'deny':
                    decision = 'require_approval'

        return {'decision': decision, 'matched': matched}

    def _matches(self, policy: Dict[str, Any], context: Dict[str, Any]) -> bool:
        for c in policy.get('conditions', []):
            field = c.get('field')
            op = c.get('op')
            val = c.get('value')
            left = context.get(field)
            if op == 'in':
                if not (left in val):
                    return False
            elif op == '==':
                if not (left == val):
                    return False
            elif op == '!=':
                if not (left != val):
                    return False
            elif op == 'contains':
                if not (val in (left or '')):
                    return False
            elif op == 'gte':
                try:
                    if not (float(left) >= float(val)):
                        return False
                except Exception:
                    return False
            elif op == 'lte':
                try:
                    if not (float(left) <= float(val)):
                        return False
                except Exception:
                    return False
            else:
                # unknown op -> no match
                return False
        return True


# Module-level singleton
_engine: PolicyEngine | None = None


def get_policy_engine() -> PolicyEngine:
    global _engine
    if _engine is None:
        _engine = PolicyEngine()
    return _engine
