"""
Infrastructure Intelligence Engine
----------------------------------
Provides real-time adaptive orchestration and drift detection.
Continuously analyzes the global topology to detect structural drift 
and optimize workload thermals (spatial distribution of compute load).
"""
import logging
from typing import Dict, List, Tuple

logger = logging.getLogger(__name__)

class NodeThermal:
    def __init__(self, node_id: str, region: str, load_index: float, error_density: float):
        self.node_id = node_id
        self.region = region
        self.load_index = load_index  # 0.0 to 1.0 representation of compute saturation
        self.error_density = error_density # Errors per 1000 executions

class InfrastructureIntelligence:
    def __init__(self):
        self.baseline_topology: Dict[str, Dict] = {}
        self.drift_threshold = 0.15 # 15% structural deviation triggers alert
        
    def map_workload_thermals(self, nodes: List[Dict]) -> List[NodeThermal]:
        """
        Calculate a 'thermal map' of the cluster to identify hot spots.
        Hot spots are combinations of high load and elevated error density.
        """
        thermals = []
        for n in nodes:
            # Combine CPU, Memory, and Queue into a single load index
            cpu = n.get('cpu_pct', 0) / 100.0
            mem = n.get('mem_pct', 0) / 100.0
            q = min(1.0, n.get('queue_depth', 0) / 2000.0)
            
            load_index = (cpu * 0.4) + (mem * 0.3) + (q * 0.3)
            
            # Simulated error density calculation based on telemetry
            err = n.get('error_rate', 0) * 1000
            
            thermals.append(NodeThermal(n['id'], n.get('region', 'unknown'), load_index, err))
            
        return sorted(thermals, key=lambda x: (x.load_index * 0.7 + (x.error_density/100) * 0.3), reverse=True)

    def optimize_routing_policies(self, thermals: List[NodeThermal]) -> Dict[str, float]:
        """
        Generate dynamic routing weights to balance workload thermals across regions.
        Shifts traffic away from thermal hot spots.
        """
        weights = {}
        total_inverse_load = sum([1.0 / (t.load_index + 0.01) for t in thermals])
        
        for t in thermals:
            # Nodes with lower load get higher routing weights
            raw_weight = (1.0 / (t.load_index + 0.01)) / total_inverse_load
            
            # Penalize nodes with high error density
            penalty = 1.0
            if t.error_density > 5:
                penalty = 0.5
            elif t.error_density > 1:
                penalty = 0.8
                
            weights[t.node_id] = round(raw_weight * penalty, 3)
            
        # Normalize
        total = sum(weights.values())
        if total > 0:
            for k in weights:
                weights[k] = round(weights[k] / total, 3)
                
        logger.info(f"Generated adaptive routing weights: {weights}")
        return weights

    def detect_infrastructure_drift(self, current_topology: Dict[str, Dict]) -> Tuple[bool, List[str]]:
        """
        Detect if the current infrastructure state has drifted significantly from the known good baseline.
        """
        if not self.baseline_topology:
            self.baseline_topology = current_topology.copy()
            return False, []
            
        drift_signals = []
        for node_id, baseline_state in self.baseline_topology.items():
            if node_id not in current_topology:
                drift_signals.append(f"Node {node_id} vanished from topology.")
                continue
                
            current_state = current_topology[node_id]
            # Detect latency drift
            base_lat = baseline_state.get('p99_latency_ms', 10)
            curr_lat = current_state.get('p99_latency_ms', 10)
            
            if base_lat > 0 and abs(curr_lat - base_lat) / base_lat > self.drift_threshold:
                drift_signals.append(f"Node {node_id} latency drifted: {base_lat}ms -> {curr_lat}ms")
                
        is_drifting = len(drift_signals) > 0
        if is_drifting:
            logger.warning(f"Infrastructure drift detected: {drift_signals}")
            
        return is_drifting, drift_signals
