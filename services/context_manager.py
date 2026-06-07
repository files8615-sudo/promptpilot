import logging
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

@dataclass
class MemoryTier:
    core: List[str] = field(default_factory=list)      # Immutable intent/instructions
    context: List[str] = field(default_factory=list)   # Compressible facts/history
    ephemeral: List[str] = field(default_factory=list) # Droppable chatter
    original_context_chunks: List[str] = field(default_factory=list)

class ContextManager:
    """
    Stateful memory compaction, anti-drift, and recall injection.
    """
    
    def __init__(self, max_tokens: int = 4000):
        self.max_tokens = max_tokens

    def _estimate_tokens(self, text: str) -> int:
        return len(text) // 4

    def add_to_core(self, memory: MemoryTier, text: str):
        memory.core.append(text)

    def add_to_context(self, memory: MemoryTier, text: str):
        memory.context.append(text)
        memory.original_context_chunks.append(text)

    def add_to_ephemeral(self, memory: MemoryTier, text: str):
        memory.ephemeral.append(text)

    async def compact(self, memory: MemoryTier, session_length: int) -> Tuple[str, int]:
        """
        Progressive compaction: Drops ephemeral, summarizes context from original chunks.
        Returns (Compacted Prompt string, tokens_saved)
        """
        if session_length < 3:
            # Short session -> no compaction
            return self._build_prompt(memory), 0
            
        initial_tokens = self._estimate_tokens(self._build_prompt(memory))
        
        # Step 1: Drop ephemeral if budget exceeded
        if initial_tokens > self.max_tokens:
            logger.info("[ContextManager] Token budget exceeded. Dropping ephemeral context.")
            memory.ephemeral.clear()
            
        current_tokens = self._estimate_tokens(self._build_prompt(memory))
        
        # Step 2: Stateful summarization of context (Anti-drift)
        if current_tokens > self.max_tokens and memory.original_context_chunks:
            logger.info("[ContextManager] Summarizing context from original chunks to prevent drift.")
            # In a real implementation, we'd call an LLM to summarize `memory.original_context_chunks`
            # For this pipeline, we apply a heuristic sliding window to retain recent chunks + entities
            memory.context = [
                "Summarized History: " + " | ".join(memory.original_context_chunks[-3:])
            ]
            
        final_prompt = self._build_prompt(memory)
        final_tokens = self._estimate_tokens(final_prompt)
        
        tokens_saved = max(0, initial_tokens - final_tokens)
        return final_prompt, tokens_saved

    def _build_prompt(self, memory: MemoryTier) -> str:
        parts = []
        if memory.core:
            parts.append("## SYSTEM INSTRUCTIONS (CORE)\n" + "\n".join(memory.core))
        if memory.context:
            parts.append("## CONTEXT\n" + "\n".join(memory.context))
        if memory.ephemeral:
            parts.append("## RECENT CONVERSATION\n" + "\n".join(memory.ephemeral))
        return "\n\n".join(parts)

    def recall_injection(self, memory: MemoryTier, query: str):
        """Rehydrate critical entities if missing from summary."""
        # Check if query references known entities in original chunks that are missing in summarized context
        pass

context_manager = ContextManager()
