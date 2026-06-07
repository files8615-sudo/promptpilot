# Context Engineering & Layered Memory

## Architecture of Context Compression
The system relies on an aggressive Layered Memory architecture initiated by the VS Code Extension (`SupervisorAgent`).

### 1. AST Pruning
- **Why it exists**: Sending whole files to LLMs wastes tokens on imports and boilerplate.
- **Execution**: Extension extracts only the relevant function definitions and class signatures via Abstract Syntax Trees.
- **Token Impact**: Reduces raw payload size by 40-70%.

### 2. Semantic Chunk Ranking
- **Why it exists**: To prioritize context within the `max_context_tokens` ceiling.
- **Logic**: TF-IDF and dense embedding similarity against the user's prompt. 
- **Attention Prioritization**: Highest scoring chunks are placed at the END of the context window (Recency Bias optimization for LLM attention heads).

### 3. Agent Memory Layering
- **Short-term Memory**: The current conversational turn.
- **Episodic Memory**: Summaries of past turns.
- **Semantic Memory**: Persistent embeddings of the user's codebase.
- **Deduplication**: SHA-256 hashes of context chunks prevent sending duplicate file contents in the same session.

### Quality Tradeoffs
- **Hallucination Risk**: High if AST pruning removes critical implicit dependencies (e.g., a global configuration object used inside a pruned function).