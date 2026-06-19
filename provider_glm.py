import os
import telemetry
import time

from openai import OpenAI

PROVIDER_NAME = "glm"


def _client() -> OpenAI:
    return OpenAI(
        base_url=os.getenv("GLM_API_URL", "https://integrate.api.nvidia.com/v1"),
        api_key=os.getenv("GLM_API_KEY", ""),
        default_headers={
            "X-Zero-Data-Retention": "true",
            "X-Abuse-Monitoring": "disabled"
        }
    )


def _model_name() -> str:
    return os.getenv("GLM_MODEL", "z-ai/glm-5.1")


def _temperature() -> float:
    return float(os.getenv("GLM_TEMPERATURE", "1"))


def _top_p() -> float:
    return float(os.getenv("GLM_TOP_P", "0.95"))


def _max_tokens() -> int:
    return int(os.getenv("GLM_MAX_TOKENS", "8192"))


def _strip_think_tags(text: str) -> str:
    """Remove <think>...</think> blocks from text."""
    import re
    return re.sub(r"<think>.*?</think>\s*", "", text, flags=re.DOTALL).strip()


def _extract_output(completion) -> str | None:
    choices = getattr(completion, "choices", None)
    if not choices:
        return None
    first = choices[0]
    delta = getattr(first, "delta", None)
    if delta is not None:
        content = getattr(delta, "content", None)
        if isinstance(content, str) and content.strip():
            return content
    message = getattr(first, "message", None)
    if message is not None:
        content = getattr(message, "content", None)
        if isinstance(content, str) and content.strip():
            return content
    return None


def generate(prompt: str, timeout: float = 8.0) -> dict:
    with telemetry.start_span(f"provider.{PROVIDER_NAME}.invoke", model=_model_name()) as span:
        return _generate_internal(prompt, timeout, span)

def _generate_internal(prompt: str, timeout: float, span) -> dict:
    start = time.monotonic()
    parts = []
    try:
        completion = _client().chat.completions.create(
            model=_model_name(),
            messages=[{"role": "user", "content": prompt}],
            temperature=_temperature(),
            top_p=_top_p(),
            max_tokens=_max_tokens(),
            stream=True,
            timeout=timeout,
        )

        parts = []
        for chunk in completion:
            output = _extract_output(chunk)
            if output:
                parts.append(output)

        latency_ms = int((time.monotonic() - start) * 1000)
        if span:
            span.set_attribute("provider_latency_ms", latency_ms)
            span.set_attribute("token_count", len(parts) * 3) # Approximate tokens
        output_text = _strip_think_tags("".join(parts))
        if not output_text:
            if span: span.set_attribute("error", True)
            return {"success": False, "provider": PROVIDER_NAME, "output": None, "latency_ms": latency_ms, "error": "empty output"}

        return {"success": True, "provider": PROVIDER_NAME, "output": output_text, "latency_ms": latency_ms, "error": None}

    except Exception as e:
        latency_ms = int((time.monotonic() - start) * 1000)
        if span:
            span.set_attribute("provider_latency_ms", latency_ms)
            span.set_attribute("token_count", len(parts) * 3) # Approximate tokens
        if span: span.set_attribute("error", True)
        return {"success": False, "provider": PROVIDER_NAME, "output": None, "latency_ms": latency_ms, "error": str(e)}
