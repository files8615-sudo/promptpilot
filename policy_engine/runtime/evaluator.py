"""
PolicyRuntimeEvaluator: Fast, compiled policy evaluation engine.
Evaluates CompiledPolicy execution plans, PolicyAST objects, or raw AST dicts
against a context dict, producing an allow/deny decision with a reason list.
"""
import hashlib
import json
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from policy_engine.compiler.compiler import CompiledPolicy, EvalStep

logger = logging.getLogger(__name__)


def _get_field_value(context: Dict[str, Any], field_path: str) -> Any:
    """
    Resolve a dotted field path from a context dict.
    e.g., "user.role" → context["user"]["role"]
    Returns None if any segment is missing.
    """
    parts = field_path.split(".")
    value = context
    for part in parts:
        if isinstance(value, dict):
            value = value.get(part)
        else:
            return None
    return value


def _evaluate_operator(actual: Any, operator: str, expected: Any) -> bool:
    """Evaluate a single field_check operator."""
    try:
        if operator == "eq":
            return actual == expected
        elif operator == "neq":
            return actual != expected
        elif operator == "gt":
            return actual > expected
        elif operator == "gte":
            return actual >= expected
        elif operator == "lt":
            return actual < expected
        elif operator == "lte":
            return actual <= expected
        elif operator == "contains":
            return expected in actual if actual is not None else False
        elif operator == "in":
            return actual in expected if expected is not None else False
        elif operator == "startswith":
            return str(actual).startswith(str(expected)) if actual is not None else False
        elif operator == "endswith":
            return str(actual).endswith(str(expected)) if actual is not None else False
        elif operator == "matches":
            import re
            return bool(re.match(str(expected), str(actual))) if actual is not None else False
        else:
            logger.warning(f"PolicyEvaluator: Unknown operator '{operator}', defaulting to False")
            return False
    except (TypeError, AttributeError) as exc:
        logger.debug(f"PolicyEvaluator: Operator '{operator}' evaluation error: {exc}")
        return False


def _evaluate_step(step: EvalStep, context: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """
    Recursively evaluate an EvalStep against the context.
    Returns (outcome: bool, reasons: List[str]).
    """
    if step.step_type == "constant":
        return bool(step.value), [f"constant:{step.value}"]

    elif step.step_type == "field_check":
        actual = _get_field_value(context, step.field)
        result = _evaluate_operator(actual, step.operator, step.value)
        reason = (
            f"PASS: {step.field} {step.operator} {step.value!r}"
            if result else
            f"FAIL: {step.field}={actual!r} violates {step.operator} {step.value!r}"
        )
        return result, [reason]

    elif step.step_type == "and":
        reasons: List[str] = []
        for child in step.child_steps:
            child_result, child_reasons = _evaluate_step(child, context)
            reasons.extend(child_reasons)
            if not child_result:  # Short-circuit: AND fails on first False
                return False, reasons
        return True, reasons

    elif step.step_type == "or":
        reasons: List[str] = []
        for child in step.child_steps:
            child_result, child_reasons = _evaluate_step(child, context)
            reasons.extend(child_reasons)
            if child_result:  # Short-circuit: OR succeeds on first True
                return True, reasons
        return False, reasons

    elif step.step_type == "not":
        if not step.child_steps:
            return True, ["not:no-children"]
        child_result, child_reasons = _evaluate_step(step.child_steps[0], context)
        return not child_result, [f"not({r})" for r in child_reasons]

    else:
        logger.warning(f"PolicyEvaluator: Unknown step type '{step.step_type}', defaulting to True")
        return True, [f"unknown:{step.step_type}"]


def _hash_context(context: Dict[str, Any]) -> str:
    """Produce a deterministic hash of the evaluation context for audit logging."""
    try:
        canonical = json.dumps(context, sort_keys=True, default=str)
        return hashlib.sha256(canonical.encode()).hexdigest()[:16]
    except Exception:
        return "unhashable"


class PolicyEvaluator:
    """
    High-performance policy evaluation engine.

    Takes a CompiledPolicy, PolicyAST, or raw AST dict and evaluates it
    against a context dict. Returns an EvaluationResult.
    """

    def __init__(self, context: Optional[Dict[str, Any]] = None, audit_logger=None):
        """
        Supports:
            PolicyEvaluator(context)
            PolicyEvaluator(audit_logger=logger)
            PolicyEvaluator()
        """
        if isinstance(context, dict):
            self.context = context
            self._audit_logger = audit_logger
        else:
            self.context = None
            self._audit_logger = context or audit_logger

    def evaluate(
        self,
        policy: Any,
        context: Optional[Dict[str, Any]] = None,
        tenant_id: Optional[str] = None,
        trace_id: Optional[str] = None,
    ) -> "EvaluationResult":
        """
        Evaluate a policy against context.

        Args:
            policy:    The CompiledPolicy, PolicyAST, or AST dict to evaluate.
            context:   Optional execution context dict (if not provided during instantiation).
            tenant_id: Optional tenant identifier.
            trace_id:  Optional OTel trace ID.

        Returns:
            EvaluationResult.
        """
        start = time.monotonic()
        eval_context = context if context is not None else self.context
        if eval_context is None:
            eval_context = {}

        context_hash = _hash_context(eval_context)
        policy_id = "unknown"
        version = "1.0.0"

        try:
            # Case 1: CompiledPolicy
            if hasattr(policy, "execution_plan"):
                policy_id = getattr(policy, "policy_id", "unknown")
                version = getattr(policy, "version", "1.0.0")
                allowed, reasons = _evaluate_step(policy.execution_plan, eval_context)

            # Case 2: PolicyAST or list of PolicyASTs
            elif hasattr(policy, "conditions") or (isinstance(policy, dict) and "conditions" in policy and "name" in policy):
                policy_id = getattr(policy, "name", "unknown") if hasattr(policy, "name") else policy.get("name", "unknown")
                conditions = getattr(policy, "conditions", []) if hasattr(policy, "conditions") else policy.get("conditions", [])

                allowed = True
                reasons = []

                # DSL expression evaluator
                def eval_expr(expr):
                    if not isinstance(expr, dict):
                        return expr

                    expr_type = expr.get("type")
                    if expr_type == "var":
                        return _get_field_value(eval_context, expr.get("value", ""))
                    elif expr_type in ("string", "number", "boolean"):
                        return expr.get("value")
                    elif expr_type == "array":
                        return [eval_expr(item) for item in expr.get("value", [])]

                    op = expr.get("op")
                    if op == "and":
                        return all(eval_expr(arg) for arg in expr.get("args", []))
                    elif op == "or":
                        return any(eval_expr(arg) for arg in expr.get("args", []))
                    elif op == "not":
                        args = expr.get("args", [])
                        val = eval_expr(args[0]) if args else False
                        return not val

                    if op in ("eq", "==", "neq", "!=", "gt", ">", "gte", ">=", "lt", "<", "lte", "<=", "in", "contains"):
                        left = eval_expr(expr.get("left"))
                        right = eval_expr(expr.get("right"))

                        op_map = {
                            "==": "eq",
                            "!=": "neq",
                            ">": "gt",
                            ">=": "gte",
                            "<": "lt",
                            "<=": "lte",
                        }
                        norm_op = op_map.get(op, op)
                        return _evaluate_operator(left, norm_op, right)

                    return expr.get("value", True)

                for cond in conditions:
                    cond_type = cond.get("type")
                    expr = cond.get("expression")
                    val = eval_expr(expr)

                    if cond_type == "deny":
                        if val:
                            allowed = False
                            reasons.append(f"FAIL: deny condition matched: {expr}")
                    elif cond_type == "require":
                        if not val:
                            allowed = False
                            reasons.append(f"FAIL: require condition not met: {expr}")
                    elif cond_type == "allow":
                        if not val:
                            allowed = False
                            reasons.append(f"FAIL: allow condition not met: {expr}")

                if allowed and not reasons:
                    reasons = ["PASS: All conditions met"]

            # Case 3: Raw AST dictionary (Scale Test format)
            elif isinstance(policy, dict) and ("type" in policy or "conditions" in policy):
                policy_id = "scale-policy"

                def eval_scale_ast(node: dict) -> bool:
                    node_type = node.get("type")
                    if node_type == "condition":
                        field = node.get("field")
                        op = node.get("operator")
                        val = node.get("value")
                        actual = _get_field_value(eval_context, field)
                        return _evaluate_operator(actual, op, val)
                    elif node_type == "and":
                        conds = node.get("conditions") or node.get("children") or []
                        return all(eval_scale_ast(c) for c in conds)
                    elif node_type == "or":
                        conds = node.get("conditions") or node.get("children") or []
                        return any(eval_scale_ast(c) for c in conds)
                    elif node_type == "not":
                        conds = node.get("conditions") or node.get("children") or []
                        if not conds:
                            return True
                        return not eval_scale_ast(conds[0])
                    return True

                allowed = eval_scale_ast(policy)
                reasons = ["PASS: Scale evaluation succeeded"] if allowed else ["FAIL: Scale evaluation failed"]

            else:
                raise ValueError(f"Unknown policy type: {type(policy)}")

        except Exception as exc:
            logger.error(f"PolicyEvaluator: Unexpected error evaluating policy: {exc}")
            allowed = False
            reasons = [f"evaluation_error:{exc}"]

        duration_ms = (time.monotonic() - start) * 1000

        result = EvaluationResult(
            policy_id=policy_id,
            version=version,
            allowed=allowed,
            reasons=reasons,
            duration_ms=duration_ms,
            context_hash=context_hash,
            tenant_id=tenant_id,
            trace_id=trace_id,
        )

        logger.debug(
            f"Policy '{policy_id}' → {'ALLOW' if allowed else 'DENY'} "
            f"in {duration_ms:.2f}ms | ctx={context_hash}"
        )

        return result


class EvaluationResult(dict):
    """Result of a single policy evaluation, supporting both dict and object access."""

    def __init__(
        self,
        policy_id: str,
        version: str,
        allowed: bool,
        reasons: List[str],
        duration_ms: float,
        context_hash: str,
        tenant_id: Optional[str] = None,
        trace_id: Optional[str] = None,
    ):
        super().__init__()
        self["policy_id"] = policy_id
        self["version"] = version
        self["allowed"] = allowed
        self["reasons"] = reasons
        self["duration_ms"] = duration_ms
        self["context_hash"] = context_hash
        self["tenant_id"] = tenant_id
        self["trace_id"] = trace_id

    @property
    def policy_id(self) -> str:
        return self["policy_id"]

    @property
    def version(self) -> str:
        return self["version"]

    @property
    def allowed(self) -> bool:
        return self["allowed"]

    @property
    def reasons(self) -> List[str]:
        return self["reasons"]

    @property
    def duration_ms(self) -> float:
        return self["duration_ms"]

    @property
    def context_hash(self) -> str:
        return self["context_hash"]

    @property
    def tenant_id(self) -> Optional[str]:
        return self["tenant_id"]

    @property
    def trace_id(self) -> Optional[str]:
        return self["trace_id"]

    @property
    def primary_reason(self) -> str:
        """Return the first (most specific) reason string."""
        return self.reasons[0] if self.reasons else "no reason provided"

    def __repr__(self) -> str:
        return (
            f"EvaluationResult(policy={self.policy_id!r}, "
            f"allowed={self.allowed}, reasons={len(self.reasons)}, "
            f"duration_ms={self.duration_ms:.2f})"
        )

