# Streaming Architecture

## SSE Lifecycle (Server-Sent Events)
1. Request hits FastAPI. `engine.decide` selects provider.
2. `ProviderAdapter.stream_generator` yields chunks.
3. FastAPI returns `StreamingResponse`.
4. Disconnect Handling: `asyncio.CancelledError` caught.

## Cost & Token Streaming
- We cannot wait for the final payload to calculate tokens because users frequently cancel generation early.
- **Stream Normalization**: All provider adapters must yield a standardized `(chunk_text, chunk_tokens, is_final)` tuple.
- **Cancellation Propagation**: If the client drops the TCP connection, FastAPI catches the disconnect, sends a cancellation signal to the `ProviderAdapter`, which closes the upstream HTTP connection to Anthropic/OpenAI immediately, preventing further token burn.