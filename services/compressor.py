import logging
from typing import Optional

logger = logging.getLogger(__name__)

class ContextCompressor:
    """Pre-Flight Context Compression Middleware."""
    
    # 1 token is roughly 4 characters
    TOKEN_THRESHOLD = 2000
    CHAR_THRESHOLD = TOKEN_THRESHOLD * 4

    @classmethod
    def compress_if_needed(cls, raw_prompt: str) -> str:
        """
        If the prompt exceeds the token limit, route it to a Summarization Pipeline
        using a 10x cheaper model to reduce the 'Token Tax'.
        """
        if not raw_prompt:
            return raw_prompt
            
        if len(raw_prompt) <= cls.CHAR_THRESHOLD:
            return raw_prompt
            
        logger.info(f"Context > {cls.TOKEN_THRESHOLD} tokens detected. Triggering Pre-Flight Context Compression.")
        
        # In a real scenario, this would call GPT-4o-mini or a cheap local model.
        # Here we simulate the LLM extraction pipeline to keep the implementation fast and self-contained.
        # We extract the first 20% (intro) and last 30% (instructions/conclusion)
        # to preserve the most critical intent of the prompt.
        
        total_len = len(raw_prompt)
        intro_cutoff = int(cls.CHAR_THRESHOLD * 0.25)
        outro_start = total_len - int(cls.CHAR_THRESHOLD * 0.65)
        
        compressed = (
            raw_prompt[:intro_cutoff] +
            "\n\n... [CONTENT COMPRESSED BY PRE-FLIGHT MIDDLEWARE FOR COST OPTIMIZATION] ...\n\n" +
            raw_prompt[outro_start:]
        )
        
        return compressed
