from lark import Transformer, Tree, Token
from typing import List, Dict, Any, Union
from dataclasses import dataclass

@dataclass
class PolicyAST:
    name: str
    conditions: List[Dict[str, Any]]

class PolicyTransformer(Transformer):
    """Transforms the raw Lark tree into a semantic AST."""
    
    def start(self, rules):
        return [r for r in rules]

    def policy_def(self, args):
        name = str(args[0])
        conditions = args[1:]
        return PolicyAST(name=name, conditions=conditions)

    def allow_cond(self, args):
        return {"type": "allow", "expression": args[0]}

    def deny_cond(self, args):
        return {"type": "deny", "expression": args[0]}

    def require_cond(self, args):
        return {"type": "require", "expression": args[0]}

    def logic_or(self, args):
        if len(args) == 1:
            return args[0]
        return {"op": "or", "args": args}

    def logic_and(self, args):
        if len(args) == 1:
            return args[0]
        return {"op": "and", "args": args}

    def cmp(self, args):
        left, op, right = args
        return {"op": str(op), "left": left, "right": right}
        
    def in_array(self, args):
        left, right = args
        return {"op": "in", "left": left, "right": right}

    def group(self, args):
        return args[0]

    def variable(self, args):
        return {"type": "var", "value": ".".join([str(a) for a in args])}

    def string(self, args):
        # strip quotes
        return {"type": "string", "value": str(args[0])[1:-1]}

    def number(self, args):
        return {"type": "number", "value": float(args[0])}

    def true_val(self, args):
        return {"type": "boolean", "value": True}

    def false_val(self, args):
        return {"type": "boolean", "value": False}
        
    def array(self, args):
        return {"type": "array", "value": args}

def compile_to_ast(raw_tree: Tree) -> List[PolicyAST]:
    """Compiles the raw parsed tree into a structured PolicyAST."""
    transformer = PolicyTransformer()
    return transformer.transform(raw_tree)
