import pytest

from services.trace_context import (
    TRACE_HEADER,
    capture_trace_context,
    clear_trace_id,
    extract_from_headers,
    restore_trace_context,
    set_request_id,
    set_tenant_id,
    set_trace_id,
    set_user_id,
    trace_headers,
)


def test_extract_from_headers_accepts_x_trace_id_and_traceparent():
    assert extract_from_headers({TRACE_HEADER: "trace-123"}) == "trace-123"

    traceparent_trace_id = "4bf92f3577b34da6a3ce929d0e0e4736"
    assert (
        extract_from_headers(
            {"traceparent": f"00-{traceparent_trace_id}-00f067aa0ba902b7-01"}
        )
        == traceparent_trace_id
    )


@pytest.mark.asyncio
async def test_captured_context_can_be_restored_around_async_work():
    clear_trace_id()
    set_trace_id("trace-parent")
    set_request_id("request-parent")
    set_user_id("user-parent")
    set_tenant_id("tenant-parent")
    captured = capture_trace_context()

    set_trace_id("trace-other")
    set_request_id("request-other")
    set_user_id("user-other")
    set_tenant_id("tenant-other")

    async def work():
        return capture_trace_context()

    async with restore_trace_context(captured):
        restored = await work()

    assert restored == {
        "trace_id": "trace-parent",
        "request_id": "request-parent",
        "user_id": "user-parent",
        "tenant_id": "tenant-parent",
    }
    assert capture_trace_context() == {
        "trace_id": "trace-other",
        "request_id": "request-other",
        "user_id": "user-other",
        "tenant_id": "tenant-other",
    }


def test_trace_headers_emits_current_trace_id():
    clear_trace_id()
    set_trace_id("trace-current")

    assert trace_headers() == {TRACE_HEADER: "trace-current"}
