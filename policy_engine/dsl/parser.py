"""
PolicyParser: Full Lark-based parser for the governance policy DSL.
Parses policy text into a PolicyAST using the grammar defined in grammar.lark.
Provides line/column error reporting via PolicySyntaxError.
"""
import logging
import os
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

_GRAMMAR_PATH = Path(os.path.dirname(__file__)) / "grammar.lark"


class PolicySyntaxError(SyntaxError):
    """Raised when policy DSL text fails to parse."""
    def __init__(self, message: str, line: Optional[int] = None, column: Optional[int] = None):
        self.line = line
        self.column = column
        loc = f" (line {line}, col {column})" if line else ""
        super().__init__(f"PolicySyntaxError{loc}: {message}")


try:
    from lark import Lark, UnexpectedInput, Tree

    _grammar_text = _GRAMMAR_PATH.read_text(encoding="utf-8")
    _parser = Lark(_grammar_text, parser="lalr", propagate_positions=True)

    class PolicyAST:
        """Typed wrapper around a Lark parse Tree."""
        def __init__(self, tree: Tree):
            self.tree = tree
            self.root_type: str = tree.data

        def to_dict(self) -> Dict[str, Any]:
            """Recursively serialize the tree to a nested dict."""
            return _tree_to_dict(self.tree)

        def __repr__(self) -> str:
            return f"PolicyAST(root={self.root_type})"

    def _tree_to_dict(node: Any) -> Any:
        if isinstance(node, Tree):
            return {"type": node.data, "children": [_tree_to_dict(c) for c in node.children]}
        return str(node)  # Token → string

    class PolicyParser:
        """Full Lark-based policy DSL parser with structured error reporting."""

        def parse(self, text: str) -> PolicyAST:
            """
            Parse policy DSL text into a PolicyAST.
            Raises PolicySyntaxError with line/column info on invalid input.
            """
            if not text or not text.strip():
                raise PolicySyntaxError("Policy text is empty")
            try:
                tree = _parser.parse(text)
                return PolicyAST(tree)
            except UnexpectedInput as exc:
                raise PolicySyntaxError(
                    str(exc),
                    line=getattr(exc, "line", None),
                    column=getattr(exc, "column", None),
                ) from exc
            except Exception as exc:
                raise PolicySyntaxError(f"Parse failed: {exc}") from exc

except ImportError:
    logger.warning("lark not installed — PolicyParser will raise ImportError on use")

    class PolicyAST:  # type: ignore[no-redef]
        def __init__(self, data: dict):
            self.data = data
        def to_dict(self) -> Dict[str, Any]:
            return self.data

    class PolicyParser:  # type: ignore[no-redef]
        def parse(self, text: str) -> PolicyAST:
            raise ImportError("lark package is required: pip install lark")
