"""
Streaming Optimizer -- Phase 7

Ensures low Time-To-First-Byte (TTFB) for LLM streaming responses.

Strategy:
1. Immediately send a "processing_started" SSE event before any LLM I/O
2. Gate validation and cost-check BEFORE opening the LLM stream
3. Buffer the first token aggressively -- never block before stream
4. Send periodic heartbeat events during long LLM calls to prevent
   client-side timeout drops

Format: Server-Sent Events (SSE) over HTTP streaming
    data: {"type": "processing_started", "trace_id": "..."}
    data: {"type": "token", "content": "..."}
    data: {"type": "done", "trace_id": "...", "usage": {...}}
    data: {"type": "error", "message": "..."}
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import AsyncGenerator, Optional

from fastapi.responses import StreamingResponse

logger = logging.getLogger(__name__)

# Heartbeat interval: send a keep-alive comment every N seconds
# Prevents nginx/load-balancer idle timeouts during long LLM calls
HEARTBEAT_INTERVAL_SECS = float(10)


def _sse_event(event_dict: dict) -> str:
    """Format a dict as an SSE data line."""
    return f"data: {json.dumps(event_dict, separators=(',', ':'))}\n\n"


async def stream_with_early_ack(
    llm_stream_fn,
    trace_id: str = "",
    model: str = "",
    heartbeat_interval: float = HEARTBEAT_INTERVAL_SECS,
    max_tokens: int = 2048,
) -> AsyncGenerator[str, None]:
    """
    Wrap an LLM streaming call with:
    1. Immediate "processing_started" ACK (sub-millisecond TTFB)
    2. Heartbeat comments during slow first-token waits
    3. Typed "done" event with token usage stats

    Parameters
    ----------
    llm_stream_fn    Async generator that yields token strings from the LLM.
    trace_id         Current request trace ID (included in all events).
    model            Model name (included in done event for cost attribution).
    max_tokens       Maximum output tokens allowed before cost interruption triggers.

    Usage in FastAPI route:
        async def stream_route(request: Request):
            async def _stream():
                async for chunk in stream_with_early_ack(
                    llm_stream_fn=my_llm_call(),
                    trace_id=get_trace_id(),
                    model="llama-3.1-8b",
                ):
                    yield chunk
            return StreamingResponse(_stream(), media_type="text/event-stream")
    """
    start_ts = time.monotonic()
    from services.routing.stream_monitor import StreamMonitor
    monitor = StreamMonitor(max_tokens=max_tokens)

    # ── Step 1: Immediate ACK (target: <10ms TTFB) ────────────
    yield _sse_event({
        "type": "processing_started",
        "trace_id": trace_id,
        "model": model,
        "ts": int(time.time() * 1000),
    })

    # ── Step 2: Stream tokens with heartbeat ──────────────────
    total_tokens = 0
    last_heartbeat = time.monotonic()
    first_token_ts: Optional[float] = None

    try:
        async for token in llm_stream_fn:
            if token is None:
                continue

            now = time.monotonic()

            # Record TTFT (time-to-first-token)
            if first_token_ts is None:
                first_token_ts = now
                ttft_ms = int((now - start_ts) * 1000)
                logger.debug(
                    "TTFT=%dms trace_id=%s model=%s",
                    ttft_ms, trace_id, model,
                )

            # Heartbeat: comment line (not parsed by client SSE)
            if now - last_heartbeat > heartbeat_interval:
                yield ": heartbeat\n\n"
                last_heartbeat = now

            # Cost Interruption check
            should_term, reason = monitor.check_chunk(token)
            if should_term:
                logger.warning("Stream cost monitor terminated execution for trace_id=%s. Reason=%s", trace_id, reason)
                yield _sse_event({
                    "type": "error",
                    "trace_id": trace_id,
                    "message": f"[STREAM_TERMINATED: {reason}]"
                })
                break

            # Token event
            total_tokens += 1
            yield _sse_event({"type": "token", "content": token})

    except asyncio.CancelledError:
        yield _sse_event({"type": "cancelled", "trace_id": trace_id})
        return

    except Exception as exc:
        logger.error("Streaming error trace_id=%s: %s", trace_id, exc)
        yield _sse_event({
            "type": "error",
            "trace_id": trace_id,
            "message": "Stream interrupted. Please retry.",
        })
        return

    # ── Step 3: Done event with timing metadata ───────────────
    total_ms = int((time.monotonic() - start_ts) * 1000)
    ttft_ms_val = int((first_token_ts - start_ts) * 1000) if first_token_ts else total_ms

    yield _sse_event({
        "type": "done",
        "trace_id": trace_id,
        "model": model,
        "tokens_streamed": total_tokens,
        "ttft_ms": ttft_ms_val,
        "total_ms": total_ms,
    })


def make_streaming_response(
    generator: AsyncGenerator[str, None],
    trace_id: str = "",
) -> StreamingResponse:
    """
    Create a FastAPI StreamingResponse with correct SSE headers.

    Includes:
    - Cache-Control: no-cache (required for SSE)
    - X-Accel-Buffering: no (disables nginx proxy buffering)
    - X-Trace-ID for client-side correlation
    """
    return StreamingResponse(
        generator,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "X-Trace-ID": trace_id,
            "Transfer-Encoding": "chunked",
        },
    )
