"""
AgentRegistry: Dynamic registry mapping DAG node task names to async callable functions.
Allows both built-in and third-party agent registration at runtime, providing a
central catalogue of all executable capabilities within the autonomous orchestration system.
"""
import asyncio
import inspect
import logging
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


class TaskNotFoundError(KeyError):
    """Raised when a node task name has no registered handler in the registry."""
    pass


class InvalidTaskSignatureError(TypeError):
    """Raised when a task function does not have the expected async callable signature."""
    pass


class AgentRegistry:
    """
    Central registry for all executable agent tasks within the DAG engine.

    Each task is an async callable with the signature:
        async def task_fn(context: dict) -> Any

    The context dict always contains at minimum:
        - ``raw_prompt``   : the original user input (str)
        - ``prior_results``: dict of {node_id: payload} from completed upstream nodes

    Tasks can be registered at import time via :meth:`register`, or by calling
    :func:`get_default_registry` and registering onto the global singleton.

    Example::

        registry = AgentRegistry()

        @registry.register_decorator("my_task")
        async def my_task(context: dict) -> dict:
            return {"result": "ok"}
    """

    def __init__(self) -> None:
        self._registry: Dict[str, Callable] = {}
        self._register_builtins()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def register(self, name: str, fn: Callable) -> None:
        """
        Register an async task function under a given string name.

        Args:
            name: Unique task identifier used as the DAG node task key.
            fn:   Async callable accepting at least one positional argument
                  (the execution context dict).

        Raises:
            InvalidTaskSignatureError: If ``fn`` is not a coroutine function
                                       or accepts zero arguments.
        """
        if not asyncio.iscoroutinefunction(fn):
            raise InvalidTaskSignatureError(
                f"Task '{name}' must be an async function (defined with `async def`). "
                f"Got: {type(fn)}"
            )
        sig = inspect.signature(fn)
        if len(sig.parameters) < 1:
            raise InvalidTaskSignatureError(
                f"Task '{name}' must accept at least one argument: the execution context dict. "
                f"Signature received: {sig}"
            )
        self._registry[name] = fn
        logger.info(f"AgentRegistry: registered task '{name}'")

    def register_decorator(self, name: str) -> Callable:
        """
        Decorator-style registration.

        Example::

            @registry.register_decorator("compute_embeddings")
            async def compute_embeddings(context: dict) -> dict:
                ...
        """
        def _decorator(fn: Callable) -> Callable:
            self.register(name, fn)
            return fn
        return _decorator

    def get_task(self, name: str) -> Callable:
        """
        Retrieve a registered task callable by name.

        Args:
            name: The task identifier string.

        Returns:
            The registered async callable.

        Raises:
            TaskNotFoundError: If no task is registered under ``name``.
        """
        if name not in self._registry:
            raise TaskNotFoundError(
                f"No task registered for '{name}'. "
                f"Available tasks: {self.list_tasks()}"
            )
        return self._registry[name]

    def list_tasks(self) -> List[str]:
        """Return a sorted list of all registered task names."""
        return sorted(self._registry.keys())

    def unregister(self, name: str) -> None:
        """
        Remove a task from the registry. Primarily used in tests.

        Args:
            name: Task identifier to remove.
        """
        self._registry.pop(name, None)
        logger.info(f"AgentRegistry: unregistered task '{name}'")

    # ------------------------------------------------------------------
    # Built-in tasks
    # ------------------------------------------------------------------

    def _register_builtins(self) -> None:
        """
        Register the built-in agent task implementations provided by the platform.
        These are production stubs; replace bodies with real integration logic as needed.
        """

        async def noop_task(context: dict) -> dict:
            """No-operation placeholder task — completes immediately with a success marker."""
            return {"status": "ok", "message": "noop"}

        async def document_parse(context: dict) -> dict:
            """
            Simulate document parsing.

            In production, replace with a call to the document-intelligence service
            (e.g., Azure Form Recognizer, AWS Textract, or internal PDF parser).
            """
            raw = context.get("raw_prompt", "")
            tokens_estimate = len(raw.split())
            return {
                "parsed": True,
                "length": len(raw),
                "tokens_estimate": tokens_estimate,
            }

        async def sentiment_analysis(context: dict) -> dict:
            """
            Simulate sentiment analysis on the parsed document.

            In production, delegates to the NLP micro-service or an LLM classification endpoint.
            Reads ``prior_results["document_parse"]`` to obtain the parsed length.
            """
            prior = context.get("prior_results", {}).get("document_parse", {})
            return {
                "sentiment": "neutral",
                "confidence": 0.85,
                "source_length": prior.get("length", 0),
            }

        async def summary(context: dict) -> dict:
            """
            Simulate abstractive summarization using prior analysis results.

            In production, passes the parsed document to the summarization LLM
            and returns the generated summary text.
            """
            prior = context.get("prior_results", {})
            return {
                "summary": "Document analyzed successfully.",
                "prior_nodes": list(prior.keys()),
            }

        async def governance_check(context: dict) -> dict:
            """
            Validate content against active governance policies.

            In production, delegates to ``policy_engine.runtime.evaluator`` and
            returns the full policy evaluation report including any violations.
            """
            # Delegate to policy engine in production
            return {
                "policy_compliant": True,
                "policies_evaluated": 3,
                "violations": [],
            }

        async def cost_accounting(context: dict) -> dict:
            """
            Record resource usage for billing and cost-tracking dashboards.

            Reads token consumption from the upstream ``document_parse`` result
            and computes the USD cost at the current per-token rate.
            """
            prior = context.get("prior_results", {})
            tokens = prior.get("document_parse", {}).get("tokens_estimate", 0)
            cost_usd = tokens * 0.000002  # $0.002 per 1,000 tokens
            return {
                "tokens_used": tokens,
                "cost_usd": round(cost_usd, 6),
            }

        # Register all builtins
        builtins = [
            ("noop", noop_task),
            ("document_parse", document_parse),
            ("sentiment_analysis", sentiment_analysis),
            ("summary", summary),
            ("governance_check", governance_check),
            ("cost_accounting", cost_accounting),
        ]
        for name, fn in builtins:
            self.register(name, fn)


# ---------------------------------------------------------------------------
# Global singleton
# ---------------------------------------------------------------------------

_default_registry: Optional[AgentRegistry] = None


def get_default_registry() -> AgentRegistry:
    """
    Return the global AgentRegistry singleton.

    The registry is lazily initialized on first call and shared across the
    entire process, making it the standard way to access built-in tasks
    without explicitly constructing a new :class:`AgentRegistry`.
    """
    global _default_registry
    if _default_registry is None:
        _default_registry = AgentRegistry()
    return _default_registry
