import logging
from typing import Dict, Any
from .vector_store import SemanticVectorStore
from .graph_store import KnowledgeGraphStore

logger = logging.getLogger(__name__)

class EpisodicMemoryManager:
    """
    High-level API used directly by DAG Workflow Executors to read and write
    persistent episodic memory across long-running sessions.
    """
    def __init__(self, vector_store: SemanticVectorStore, graph_store: KnowledgeGraphStore):
        self.vector = vector_store
        self.graph = graph_store

    async def commit_episode(self, tenant_id: str, workflow_id: str, summary_text: str, entities: list):
        """
        Called when a workflow completes or suspends. Automatically generates 
        embeddings (mocked here) and updates both the Vector and Graph stores.
        """
        # Generate embedding via provider
        mock_embedding = [0.0] * 1536 
        
        await self.vector.store_memory(tenant_id, workflow_id, summary_text, mock_embedding)
        
        for entity in entities:
            await self.graph.add_relationship(tenant_id, workflow_id, "INVOLVES", entity)
            
        logger.info(f"Episodic memory committed for workflow {workflow_id}")

    async def recall_context(self, tenant_id: str, current_task_description: str) -> Dict[str, Any]:
        """
        Called at the start of a workflow to hydrate the agent's context 
        with past relevant organizational memories.
        """
        return {
            "semantic_history": [],
            "known_entities": []
        }
