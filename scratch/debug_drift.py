import os
import sys
import re

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from formal_methods.spec_synchronizer import SpecSynchronizer

py_content = """
# Mock quorum coordinator file
_LOCAL_REGION = "node1"
_PEER_REGIONS = ["node2", "node3"]
_ALL_REGIONS = [_LOCAL_REGION] + _PEER_REGIONS
_QUORUM_SIZE = len(_ALL_REGIONS) // 2 + 1
"""

tla_content = """
---------------- MODULE active_active_consensus ----------------
Nodes == {"node1", "node2", "node3"}
Quorums == {{"node1", "node2"}, {"node2", "node3"}, {"node1", "node3"}}
================================================================
"""

py_file = "scratch_py.py"
tla_file = "scratch_tla.tla"

with open(py_file, "w", encoding="utf-8") as f:
    f.write(py_content)
with open(tla_file, "w", encoding="utf-8") as f:
    f.write(tla_content)

os.environ["REGION"] = "node1"
os.environ["PEER_REGIONS"] = "node2,node3"

synchronizer = SpecSynchronizer()
res = synchronizer.check_drift(py_file, tla_file)
print("py_nodes:", res["py_nodes"])
print("tla_nodes:", res["tla_nodes"])
print("expected_quorums:", res["expected_quorums"])
print("tla_quorums:", res["tla_quorums"])
print("nodes_drift:", res["nodes_drift"])
print("quorums_drift:", res["quorums_drift"])
print("has_drift:", res["has_drift"])

# Clean up
if os.path.exists(py_file):
    os.remove(py_file)
if os.path.exists(tla_file):
    os.remove(tla_file)
