import os
import telemetry
import time

from openai import OpenAI

PROVIDER_NAME = "minimax"


def _client() -> OpenAI:
    return OpenAI(
        base_url=os.getenv("MINIMAX_API_URL", "https://integrate.api.nvidia.com/v1"),
        api_key=os.getenv("MINIMAX_API_KEY", ""),
        default_headers={
            "X-Zero-Data-Retention": "true",
            "X-Abuse-Monitoring": "disabled"
        }
    )


def _model_name() -> str:
    return os.getenv("MINIMAX_MODEL", "minimaxai/minimax-m2.5")


def _temperature() -> float:
    return float(os.getenv("MINIMAX_TEMPERATURE", "1"))


def _top_p() -> float:
    return float(os.getenv("MINIMAX_TOP_P", "0.95"))


def _max_tokens() -> int:
    return int(os.getenv("MINIMAX_MAX_TOKENS", "8192"))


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


def generate(prompt: str, timeout: float = 5.0) -> dict:
    start = time.monotonic()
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
        output_text = _strip_think_tags("".join(parts))
        if not output_text:
            return {"success": False, "provider": PROVIDER_NAME, "output": None, "latency_ms": latency_ms, "error": "empty output"}

        return {"success": True, "provider": PROVIDER_NAME, "output": output_text, "latency_ms": latency_ms, "error": None}

    except Exception as e:
        latency_ms = int((time.monotonic() - start) * 1000)
        return {"success": False, "provider": PROVIDER_NAME, "output": None, "latency_ms": latency_ms, "error": str(e)}
