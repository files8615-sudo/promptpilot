import logging
from typing import Dict, List, Any, Set
from collections import defaultdict, deque

logger = logging.getLogger(__name__)

class DAGEngine:
    """Resolves and executes Directed Acyclic Graphs of autonomous tasks."""
    
    def __init__(self, workflow_id: str):
        self.workflow_id = workflow_id
        self.nodes = {}
        self.edges = defaultdict(list)
        self.in_degree = defaultdict(int)

    def add_node(self, node_id: str, payload: Dict[str, Any]):
        """Adds an execution node (agent task) to the DAG."""
        self.nodes[node_id] = payload
        if node_id not in self.in_degree:
            self.in_degree[node_id] = 0

    def add_edge(self, from_node: str, to_node: str):
        """Adds a dependency edge where to_node depends on from_node."""
        if from_node not in self.nodes or to_node not in self.nodes:
            raise ValueError("Nodes must be added before adding edges.")
        self.edges[from_node].append(to_node)
        self.in_degree[to_node] += 1

    def resolve_execution_order(self) -> List[List[str]]:
        """
        Performs topological sorting to determine execution order.
        Returns a list of lists, where each sublist contains nodes that can be executed in parallel.
        """
        # Kahn's Algorithm, modified for parallel batches
        in_degree = self.in_degree.copy()
        ready_queue = deque([node for node, degree in in_degree.items() if degree == 0])
        
        execution_batches = []
        
        while ready_queue:
            batch_size = len(ready_queue)
            current_batch = []
            
            for _ in range(batch_size):
                node = ready_queue.popleft()
                current_batch.append(node)
                
                for neighbor in self.edges[node]:
                    in_degree[neighbor] -= 1
                    if in_degree[neighbor] == 0:
                        ready_queue.append(neighbor)
                        
            execution_batches.append(current_batch)
            
        if sum(len(batch) for batch in execution_batches) != len(self.nodes):
            raise ValueError("Cycle detected in DAG. Cannot resolve execution order.")
            
        return execution_batches

    def topological_batches(self) -> List[List[str]]:
        """
        Public alias for :meth:`resolve_execution_order`.

        Returns parallel-execution batches via Kahn's topological sort.
        Each batch contains nodes that can run concurrently once all nodes
        in preceding batches have completed.

        Raises:
            ValueError: If the graph contains a cycle.
        """
        return self.resolve_execution_order()
