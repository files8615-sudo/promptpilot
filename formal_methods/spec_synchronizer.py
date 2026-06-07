"""
formal_methods/spec_synchronizer.py: Bi-Directional Spec-to-Code Synchronizer.
Enforces synchronization between the mathematical TLA+ specifications and the
live Python consensus state variables to prevent code-model divergence.
"""
import ast
import re
import os
import logging
import itertools
from typing import Any, Dict, List, Set, Tuple

logger = logging.getLogger(__name__)

class SpecSynchronizer:
    """
    Bi-directional synchronizer detecting drift between active Python files
    and formal TLA+ mathematical specifications.
    """
    def __init__(self):
        pass

    def parse_quorum_coordinator_ast(self, filepath: str) -> Dict[str, Any]:
        """
        Parses quorum_coordinator.py via Python's AST to extract state definitions.
        Maps localized regions, peers, and default quorum requirements.
        """
        with open(filepath, "r", encoding="utf-8") as f:
            source = f.read()
        
        tree = ast.parse(source, filename=filepath)
        
        local_region = "local"
        peer_regions = []
        
        # Parse AST definitions for _LOCAL_REGION and _PEER_REGIONS default initializations
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        if target.id == "_LOCAL_REGION":
                            # Look for os.getenv("REGION", "local") call arguments
                            if isinstance(node.value, ast.Call):
                                if len(node.value.args) >= 2 and isinstance(node.value.args[1], ast.Constant):
                                    local_region = node.value.args[1].value
                        elif target.id == "_PEER_REGIONS":
                            # Extract defaults if possible, but fallback to environment checks
                            pass

        # Robust mapping: use active environment variables with AST-derived defaults
        env_local = os.getenv("REGION")
        env_peers = os.getenv("PEER_REGIONS")
        
        actual_local = env_local if env_local is not None else local_region
        if env_peers is not None:
            actual_peers = [r for r in env_peers.split(",") if r]
        else:
            actual_peers = peer_regions
            
        all_regions = [actual_local] + actual_peers
        quorum_size = len(all_regions) // 2 + 1
        
        return {
            "local_region": actual_local,
            "peer_regions": actual_peers,
            "all_regions": all_regions,
            "quorum_size": quorum_size
        }

    def parse_tla_spec(self, filepath: str) -> Tuple[Set[str], Set[Tuple[str, ...]]]:
        """
        Extracts the Nodes and Quorums sets directly from active_active_consensus.tla.
        """
        with open(filepath, "r", encoding="utf-8") as f:
            content = f.read()
        
        # Regex matching for Nodes definition, e.g., Nodes == {"node1", "node2", "node3"}
        nodes_match = re.search(r'Nodes\s*==\s*\{(.*?)\}', content, re.DOTALL)
        nodes = set()
        if nodes_match:
            raw_nodes = nodes_match.group(1)
            nodes = set(re.findall(r'"([^"]+)"', raw_nodes))
            
        # Regex matching for Quorums definition, e.g., Quorums == {{...}, {...}}
        quorums_match = re.search(r'Quorums\s*==\s*(\{.*\})', content)
        quorums = set()
        if quorums_match:
            raw_quorums = quorums_match.group(1).strip()
            if raw_quorums.startswith("{") and raw_quorums.endswith("}"):
                raw_quorums = raw_quorums[1:-1]
            # Find each individual inner subset enclosed in curly braces { ... }
            subsets = re.findall(r'\{([^}]+)\}', raw_quorums)
            for subset in subsets:
                members = tuple(sorted(re.findall(r'"([^"]+)"', subset)))
                if members:
                    quorums.add(members)
                    
        return nodes, quorums

    def check_drift(self, python_file_path: str, tla_file_path: str) -> Dict[str, Any]:
        """
        Compares live Python state variables against the TLA+ module variables.
        Identifies any divergence between model expectation and implementation code.
        """
        py_state = self.parse_quorum_coordinator_ast(python_file_path)
        py_nodes = set(py_state["all_regions"])
        py_quorum_size = py_state["quorum_size"]
        
        # Compute the expected quorums under live code rules
        import itertools
        expected_quorums = set()
        # In our active-active consensus TLA+, Quorums contains all subsets of size exactly equal to quorum_size
        for subset in itertools.combinations(py_nodes, py_quorum_size):
            expected_quorums.add(tuple(sorted(subset)))
            
        # Extract variables from TLA+ specification
        tla_nodes, tla_quorums = self.parse_tla_spec(tla_file_path)
        
        nodes_drift = py_nodes != tla_nodes
        quorums_drift = expected_quorums != tla_quorums
        has_drift = nodes_drift or quorums_drift
        
        return {
            "has_drift": has_drift,
            "py_nodes": py_nodes,
            "tla_nodes": tla_nodes,
            "py_quorum_size": py_quorum_size,
            "expected_quorums": expected_quorums,
            "tla_quorums": tla_quorums,
            "nodes_drift": nodes_drift,
            "quorums_drift": quorums_drift
        }

    def generate_tla_patch(self, mismatches: Dict[str, Any]) -> str:
        """
        Generates standard TLA+ module code patches to synchronize formal specifications
        with updated live Python code configurations.
        """
        if not mismatches["has_drift"]:
            return ""
            
        py_nodes = sorted(list(mismatches["py_nodes"]))
        nodes_str = ", ".join(f'"{n}"' for n in py_nodes)
        
        py_quorum_size = mismatches["py_quorum_size"]
        
        # Tally the expected quorums
        expected_quorums = []
        for subset in itertools.combinations(py_nodes, py_quorum_size):
            expected_quorums.append(tuple(sorted(subset)))
            
        quorums_list_strs = []
        for q in expected_quorums:
            members_str = ", ".join(f'"{m}"' for m in q)
            quorums_list_strs.append(f"{{{members_str}}}")
            
        quorums_str = ", ".join(quorums_list_strs)
        
        patch = (
            f"\\\\ === TLA+ SPECIFICATION PATCH FOR DRIFT ALIGNMENT ===\n"
            f"\\\\ Replace the original Nodes and Quorums declarations with the following:\n"
            f"Nodes == {{{nodes_str}}}\n"
            f"Quorums == {{{quorums_str}}}\n"
            f"\\\\ ====================================================="
        )
        return patch
