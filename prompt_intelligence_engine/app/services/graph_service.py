"""
prompt_intelligence_engine/app/services/graph_service.py
──────────────────────────────────────────────────────────
Repository Graph Service — server-side analysis of import dependencies.

Provides:
  - get_graph_for_files(): builds an import graph from a list of file contents
  - find_relevant_files(): ranks files by relevance to an intent
  - Used by the pipeline endpoint to provide server-side graph analysis
    that supplements the client-side RepositoryIntelligence.ts

The client sends file paths; the backend reads the content (or the client
sends file contents directly for privacy-sensitive setups).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


IMPORT_PATTERNS = [
    re.compile(r'from\s+[\'"]([^\'"]+)[\'"]', re.MULTILINE),
    re.compile(r'require\s*\(\s*[\'"]([^\'"]+)[\'"]\s*\)', re.MULTILINE),
    re.compile(r'^(?:from\s+(\S+)\s+import|import\s+(\S+))', re.MULTILINE),
    re.compile(r'^import\s+"([^"]+)"', re.MULTILINE),
]

SYMBOL_PATTERNS = [
    re.compile(r'export\s+(?:default\s+)?(?:class|function|const|interface|type|enum)\s+(\w+)', re.MULTILINE),
    re.compile(r'^(?:def|class|async\s+def)\s+(\w+)', re.MULTILINE),
    re.compile(r'^func\s+(\w+)', re.MULTILINE),
    re.compile(r'^pub(?:\s+async)?\s+fn\s+(\w+)', re.MULTILINE),
]


@dataclass
class GraphNode:
    path: str
    imports: list[str] = field(default_factory=list)
    imported_by: list[str] = field(default_factory=list)
    symbols: list[str] = field(default_factory=list)
    token_estimate: int = 0
    relevance_score: float = 0.0
    selection_reason: str = ""


@dataclass
class RepositoryGraph:
    nodes: dict[str, GraphNode] = field(default_factory=dict)
    file_count: int = 0


class GraphService:
    def build_graph(self, file_contents: dict[str, str]) -> RepositoryGraph:
        """Build a graph from {path: content} dict."""
        graph = RepositoryGraph()

        # Pass 1: extract imports and symbols
        for path, content in file_contents.items():
            node = GraphNode(
                path=path,
                imports=self._extract_imports(content)[:50],
                symbols=self._extract_symbols(content)[:100],
                token_estimate=max(1, int(len(content) / 3.8)),
            )
            graph.nodes[path] = node

        # Pass 2: resolve imported_by edges
        for path, node in graph.nodes.items():
            for imp in node.imports:
                resolved = self._resolve_import(imp, path, graph.nodes)
                if resolved and path not in graph.nodes[resolved].imported_by:
                    graph.nodes[resolved].imported_by.append(path)

        graph.file_count = len(graph.nodes)
        return graph

    def rank_by_relevance(
        self,
        graph: RepositoryGraph,
        intent_type: str,
        intent_entities: list[str],
        intent_domain: str | None,
        active_file: str | None,
    ) -> list[GraphNode]:
        """Score and rank all nodes by relevance to the given intent."""
        nodes = list(graph.nodes.values())
        active_node = graph.nodes.get(active_file) if active_file else None

        for node in nodes:
            node.relevance_score = self._score(node, active_file, active_node, intent_entities, intent_domain, intent_type)
            node.selection_reason = self._explain(node, active_file, active_node, intent_entities, intent_domain)

        nodes.sort(key=lambda n: n.relevance_score, reverse=True)
        return nodes

    def _score(
        self,
        node: GraphNode,
        active_file: str | None,
        active_node: GraphNode | None,
        entities: list[str],
        domain: str | None,
        intent_type: str,
    ) -> float:
        score = 0.0

        if active_file and active_node:
            if active_file in node.imported_by:         score += 0.35
            if any(node.path in imp for imp in active_node.imports): score += 0.40
            if active_file in node.imports:             score += 0.30
            active_dir = active_file.rsplit("/", 1)[0] if "/" in active_file else ""
            node_dir   = node.path.rsplit("/", 1)[0]   if "/" in node.path   else ""
            if active_dir and active_dir == node_dir:   score += 0.10

        for entity in entities:
            el = entity.lower()
            if el in node.path.lower():                 score += 0.25
            if any(el in s.lower() for s in node.symbols): score += 0.20

        if domain and domain.lower() in node.path.lower(): score += 0.15

        # File-type bonuses
        lp = node.path.lower()
        if intent_type == "TESTING" and ("test" in lp or "spec" in lp): score += 0.30
        if intent_type == "DOCUMENTATION" and lp.endswith(".md"):       score += 0.25
        if intent_type == "DEVOPS" and any(x in lp for x in ["dockerfile", ".yml", "terraform"]): score += 0.25

        return min(round(score, 3), 1.0)

    def _explain(
        self,
        node: GraphNode,
        active_file: str | None,
        active_node: GraphNode | None,
        entities: list[str],
        domain: str | None,
    ) -> str:
        if active_file and active_file in node.imported_by:
            return f"Imported by {active_file.split('/')[-1]}"
        if active_node and any(node.path in imp for imp in active_node.imports):
            return f"Directly imported by active file"
        for entity in entities:
            if entity.lower() in node.path.lower():
                return f'Matches entity "{entity}" in path'
            if any(entity.lower() in s.lower() for s in node.symbols):
                return f'Exports "{entity}" referenced in request'
        if domain and domain.lower() in node.path.lower():
            return f"Part of the {domain} domain"
        return "Relevant to task context"

    def _extract_imports(self, content: str) -> list[str]:
        imports: set[str] = set()
        for pattern in IMPORT_PATTERNS:
            for m in pattern.finditer(content):
                imp = m.group(1) or (m.group(2) if m.lastindex and m.lastindex >= 2 else None)
                if imp and not imp.startswith("http"):
                    imports.add(imp)
        return list(imports)

    def _extract_symbols(self, content: str) -> list[str]:
        symbols: set[str] = set()
        for pattern in SYMBOL_PATTERNS:
            for m in pattern.finditer(content):
                if m.group(1):
                    symbols.add(m.group(1))
        return list(symbols)

    def _resolve_import(self, imp: str, from_path: str, nodes: dict[str, GraphNode]) -> str | None:
        if not imp.startswith("."):
            return None
        directory = from_path.rsplit("/", 1)[0] if "/" in from_path else ""
        candidates = [
            f"{directory}/{imp}",
            f"{directory}/{imp}.ts",
            f"{directory}/{imp}.tsx",
            f"{directory}/{imp}.js",
            f"{directory}/{imp}.py",
            f"{directory}/{imp}/index.ts",
            f"{directory}/{imp}/index.js",
        ]
        for c in candidates:
            c = c.replace("//", "/")
            if c in nodes:
                return c
        return None
