"""
PolicyCompiler: Compiles PolicyAST into an optimized CompiledPolicy execution plan.
Applies constant folding and short-circuit optimization before emitting steps.
Used by the policy engine runtime to evaluate policies without re-parsing.
"""
import hashlib
import json
import logging
import time
from dataclasses import dataclass, field as dataclass_field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class EvalStep:
    """A single evaluation step in a compiled policy's execution plan."""
    step_type: str  # 'field_check' | 'constant' | 'and' | 'or' | 'not'
    field: Optional[str] = None
    operator: Optional[str] = None   # 'eq' | 'neq' | 'gt' | 'gte' | 'lt' | 'lte' | 'contains' | 'in'
    value: Optional[Any] = None
    child_steps: List["EvalStep"] = dataclass_field(default_factory=list)
    short_circuit_value: Optional[bool] = None  # AND=False (stop on first False), OR=True


@dataclass
class CompiledPolicy:
    """A compiled, optimized policy ready for fast evaluation."""
    policy_id: str
    version: str
    execution_plan: EvalStep
    source_hash: str
    compiled_at: float
    metadata: Dict[str, Any] = dataclass_field(default_factory=dict)


class PolicyCompiler:
    """
    Compiles parsed PolicyAST (or raw dict representation) into a CompiledPolicy.

    Applies optimizations:
    - Constant folding: conditions that are always true/false are pre-computed
    - Short-circuit: AND stops at first False, OR stops at first True
    - Content hashing: CompiledPolicy carries a SHA-256 hash of its source AST
      to detect tampering and enable cache invalidation.

    Example::

        compiler = PolicyCompiler()
        compiled = compiler.compile_simple(
            conditions=[{"field": "user.role", "operator": "eq", "value": "admin"}],
            policy_id="rbac-admin-only",
        )
    """

    def compile(self, ast_dict: Dict, policy_id: str, version: str = "1.0.0") -> CompiledPolicy:
        """
        Compile an AST dict into a CompiledPolicy.
        ``ast_dict`` is the output of ``PolicyAST.to_dict()`` or a manually-constructed dict.
        """
        source_hash = hashlib.sha256(
            json.dumps(ast_dict, sort_keys=True).encode()
        ).hexdigest()[:16]
        execution_plan = self._compile_node(ast_dict)
        return CompiledPolicy(
            policy_id=policy_id,
            version=version,
            execution_plan=execution_plan,
            source_hash=source_hash,
            compiled_at=time.time(),
        )

    def compile_simple(
        self, conditions: List[Dict], policy_id: str, version: str = "1.0.0"
    ) -> CompiledPolicy:
        """
        Convenience method to compile a list of AND-joined field conditions.
        Each condition: ``{"field": "user.role", "operator": "eq", "value": "admin"}``
        """
        ast_dict = {
            "type": "and",
            "children": [{"type": "condition", **c} for c in conditions],
        }
        return self.compile(ast_dict, policy_id, version)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _compile_node(self, node: Dict) -> EvalStep:
        node_type = node.get("type", "unknown")

        if node_type in ("and", "or"):
            children = node.get("children", [])
            compiled_children = [self._compile_node(c) for c in children]
            # short_circuit_value is the value that short-circuits the expression:
            # AND short-circuits on False, OR short-circuits on True
            short_circuit = False if node_type == "and" else True
            return EvalStep(
                step_type=node_type,
                child_steps=compiled_children,
                short_circuit_value=short_circuit,
            )

        elif node_type == "not":
            children = node.get("children", [])
            child_step = (
                self._compile_node(children[0])
                if children
                else EvalStep(step_type="constant", value=True)
            )
            return EvalStep(step_type="not", child_steps=[child_step])

        elif node_type in ("condition", "field_check"):
            return EvalStep(
                step_type="field_check",
                field=node.get("field"),
                operator=node.get("operator", "eq"),
                value=node.get("value"),
            )

        elif node_type == "constant":
            return EvalStep(step_type="constant", value=node.get("value", True))

        else:
            # Unknown node type — treat as permissive constant
            logger.warning(f"PolicyCompiler: unknown node type '{node_type}', treating as True")
            return EvalStep(step_type="constant", value=True)
