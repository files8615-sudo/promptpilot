# Provider Adapter Intelligence

## `openai_adapter.py`
- **Streaming**: Server-Sent Events (SSE).
- **Token Accounting**: Uses `tiktoken` locally for exact stream tracking.
- **Retry Logic**: Tenacity, exponential backoff, max 3 retries.
- **Failover**: Falls back to Anthropic on 429/500.

## `anthropic_adapter.py`
- **Streaming**: Native Anthropic SDK streams.
- **Token Accounting**: Header-based `anthropic-usage` parsing.
- **Quirks**: Strict alternating User/Assistant roles required. Adapter normalizes prompt chains automatically.

## `groq_adapter.py`
- **Latency Profile**: Ultra-low (<300ms TTFT).
- **Cost Profile**: Highly optimized. Used for `cheap` tier and emergency low-balance routing.
- **Rate Limits**: Aggressive. Adapter implements preemptive token bucket local tracking to avoid 429s.

## `gemini_adapter.py`
- **Context Window**: Massive (1M+ tokens).
- **Usage**: Selected by router for massive codebase indexing tasks.