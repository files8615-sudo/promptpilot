"""
services/observability/operational_twin.py: Unified Operational Intelligence Digital Twin and Causal Dependency Graph Engine.
Converts multi-system event logs (NATS JetStream, Redis Streams, Postgres ACID transitions)
into a single, high-fidelity causal execution graph to reduce operator cognitive fatigue.
"""
import logging
import time
from typing import Any, Dict, List, Optional, Set

logger = logging.getLogger(__name__)

class DependencyNode:
    def __init__(self, name: str, system_type: str):
        self.name = name
        self.system_type = system_type  # 'postgres' | 'redis' | 'nats' | 'worker' | 'api'
        self.incoming_edges: List['DependencyEdge'] = []
        self.outgoing_edges: List['DependencyEdge'] = []

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "system_type": self.system_type,
            "dependencies": [edge.target.name for edge in self.outgoing_edges]
        }

class DependencyEdge:
    def __init__(self, source: DependencyNode, target: DependencyNode, relation_type: str, metadata: Optional[Dict[str, Any]] = None):
        self.source = source
        self.target = target
        self.relation_type = relation_type  # 'publishes_to' | 'caches_for' | 'writes_to' | 'replays_from'
        self.metadata = metadata or {}
        self.timestamp = time.time()

class OperationalDigitalTwin:
    """
    Master Digital Twin modeling the platform's multi-system operational mesh.
    Tackles cognitive complexity by synthesizing NATS, Redis, Postgres, and workers into a causal DAG.
    """
    def __init__(self):
        self.nodes: Dict[str, DependencyNode] = {}
        self.edges: List[DependencyEdge] = []
        self._initialize_core_topology()

    def _initialize_core_topology(self):
        """Pre-seeds the twin with the core platform component layers."""
        self.add_node("api_gateway", "api")
        self.add_node("process_pool_manager", "worker")
        
        # Isolated Redis connection nodes
        self.add_node("redis_queue", "redis")
        self.add_node("redis_cache", "redis")
        self.add_node("redis_lock", "redis")
        self.add_node("redis_pubsub", "redis")
        self.add_node("redis_billing", "redis")
        
        # Postgres core
        self.add_node("postgres_ledger", "postgres")
        
        # NATS Streaming fabric
        self.add_node("nats_jetstream", "nats")
        self.add_node("nats_telemetry_publisher", "worker")

        # Establish static operational edges
        self.add_dependency("api_gateway", "process_pool_manager", "delegates_cpu_to")
        self.add_dependency("api_gateway", "redis_cache", "queries_limits_from")
        self.add_dependency("api_gateway", "redis_lock", "coordinates_concurrency_via")
        self.add_dependency("process_pool_manager", "postgres_ledger", "writes_financial_records_to")
        self.add_dependency("postgres_ledger", "nats_jetstream", "publishes_wal_events_to")
        self.add_dependency("nats_telemetry_publisher", "nats_jetstream", "streams_system_telemetry_to")

    def add_node(self, name: str, system_type: str) -> DependencyNode:
        if name not in self.nodes:
            self.nodes[name] = DependencyNode(name, system_type)
            logger.info("OperationalTwin: Added node %s (%s)", name, system_type)
        return self.nodes[name]

    def add_dependency(self, source_name: str, target_name: str, relation_type: str, metadata: Optional[Dict[str, Any]] = None) -> bool:
        if source_name not in self.nodes or target_name not in self.nodes:
            return False
        
        source_node = self.nodes[source_name]
        target_node = self.nodes[target_name]
        
        # Prevent duplicate edges of the same relationship
        for edge in source_node.outgoing_edges:
            if edge.target.name == target_name and edge.relation_type == relation_type:
                return True
                
        edge = DependencyEdge(source_node, target_node, relation_type, metadata)
        source_node.outgoing_edges.append(edge)
        target_node.incoming_edges.append(edge)
        self.edges.append(edge)
        
        logger.debug("OperationalTwin: Dependency registered: %s --[%s]--> %s", source_name, relation_type, target_name)
        return True

    def get_topology_map(self) -> List[Dict[str, Any]]:
        """Returns the complete dependency graph as a clean, serializable list."""
        return [node.to_dict() for node in self.nodes.values()]

    def analyze_incident_propagation(self, faulty_node: str) -> Dict[str, Any]:
        """
        Traces how a failure at a specific node cascades downstream through the platform topology.
        Enables SREs to rapidly isolate the blast radius during operational outages.
        """
        if faulty_node not in self.nodes:
            return {"error": f"Node {faulty_node} not found in digital twin"}

        visited: Set[str] = {faulty_node}
        queue: List[str] = [faulty_node]
        impact_hierarchy: List[Dict[str, Any]] = []

        while queue:
            current_name = queue.pop(0)
            current_node = self.nodes[current_name]
            
            for edge in current_node.incoming_edges:
                dependent = edge.source.name
                if dependent not in visited:
                    visited.add(dependent)
                    queue.append(dependent)
                    impact_hierarchy.append({
                        "impacted_node": dependent,
                        "depends_on": current_name,
                        "relation_type": edge.relation_type,
                        "propagation_risk": "critical" if current_node.system_type in ['postgres', 'redis'] else "medium"
                    })

        return {
            "root_cause_node": faulty_node,
            "blast_radius_size": len(visited) - 1,
            "downstream_impacted_systems": impact_hierarchy
        }

    def render_consistency_boundaries(self) -> Dict[str, List[str]]:
        """
        Maps components to their exact consistency boundaries (ACID, Eventual, Volatile Cache)
        to prevent developer cognitive overload during multi-system database debugging.
        """
        boundaries = {
            "Strong_ACID_Boundary": [],
            "Eventual_Consistency_Boundary": [],
            "Volatile_Cache_Boundary": []
        }
        
        for name, node in self.nodes.items():
            if node.system_type in ['postgres']:
                boundaries["Strong_ACID_Boundary"].append(name)
            elif node.system_type in ['nats', 'worker']:
                boundaries["Eventual_Consistency_Boundary"].append(name)
            elif node.system_type in ['redis', 'api']:
                boundaries["Volatile_Cache_Boundary"].append(name)
                
        return boundaries


_digital_twin = OperationalDigitalTwin()

def get_operational_twin() -> OperationalDigitalTwin:
    return _digital_twin
