"""
services/pipeline_progress.py -- Progressive Pipeline Status Emitter
====================================================================

System 4: Real-time pipeline stage updates via WebSocket

Emits stage transitions to the connected client so the frontend can
show a live progress indicator:

    🔍 Analyzing prompt complexity...
    🛡 Scanning for PII and safety...
    🧠 Refining prompt structure...
    ⚡ Generating response...
    ✅ Complete

Uses the existing BoundedWebSocketManager.send_to() for targeted delivery.
Falls back silently if the client isn't connected (no error, no block).
"""
from __future__ import annotations

import asyncio
import logging
import time
from enum import Enum
from typing import Optional

logger = logging.getLogger(__name__)


class PipelineStage(str, Enum):
    TRIAGE    = "triage"
    SAFETY    = "safety"
    REFINE    = "refine"
    GENERATE  = "generate"
    EVALUATE  = "evaluate"
    VERSION   = "version"
    COMPLETE  = "complete"
    ERROR     = "error"


# Human-readable labels and icons for each stage
_STAGE_META = {
    PipelineStage.TRIAGE:   {"icon": "🔍", "label": "Analyzing prompt complexity..."},
    PipelineStage.SAFETY:   {"icon": "🛡",  "label": "Scanning for PII and safety..."},
    PipelineStage.REFINE:   {"icon": "🧠", "label": "Refining prompt structure..."},
    PipelineStage.GENERATE: {"icon": "⚡", "label": "Generating response..."},
    PipelineStage.EVALUATE: {"icon": "📊", "label": "Evaluating quality..."},
    PipelineStage.VERSION:  {"icon": "💾", "label": "Saving version..."},
    PipelineStage.COMPLETE: {"icon": "✅", "label": "Complete"},
    PipelineStage.ERROR:    {"icon": "❌", "label": "Error occurred"},
}


class PipelineProgressEmitter:
    """
    Emit pipeline stage updates to a specific WebSocket client.

    Usage:
        emitter = PipelineProgressEmitter(client_id="user_123")
        await emitter.emit(PipelineStage.TRIAGE, detail="score=0.45")
        ...
        await emitter.emit(PipelineStage.COMPLETE)
    """

    def __init__(self, client_id: str = ""):
        self._client_id = client_id
        self._ws_manager = None
        self._start_time = time.monotonic()
        self._stages_emitted: list[dict] = []

    def _get_manager(self):
        if self._ws_manager is None:
            try:
                from services.websocket_manager import get_ws_manager
                self._ws_manager = get_ws_manager()
            except Exception:
                pass
        return self._ws_manager

    async def emit(
        self,
        stage: PipelineStage,
        detail: str = "",
        progress_pct: float = 0.0,
    ) -> None:
        """
        Emit a stage transition to the connected client.

        Parameters
        ----------
        stage         The pipeline stage being entered.
        detail        Optional detail string (e.g., "score=0.45, tier=standard").
        progress_pct  0.0–1.0 progress within the overall pipeline.
        """
        meta = _STAGE_META.get(stage, {"icon": "⏳", "label": stage.value})
        elapsed_ms = (time.monotonic() - self._start_time) * 1000

        payload = {
            "type": "pipeline_progress",
            "stage": stage.value,
            "icon": meta["icon"],
            "label": meta["label"],
            "detail": detail,
            "progress_pct": round(progress_pct, 3),
            "elapsed_ms": round(elapsed_ms, 1),
        }

        self._stages_emitted.append(payload)

        # Send to the specific client via WebSocket
        if self._client_id:
            manager = self._get_manager()
            if manager:
                try:
                    await manager.send_to(self._client_id, payload)
                except Exception as e:
                    logger.debug("pipeline_progress: WS send failed for %s: %s", self._client_id, e)

    async def emit_error(self, error_msg: str) -> None:
        """Emit an error stage."""
        await self.emit(PipelineStage.ERROR, detail=error_msg, progress_pct=1.0)

    @property
    def timeline(self) -> list[dict]:
        """Return the full timeline of emitted stages (for result metadata)."""
        return list(self._stages_emitted)


def create_emitter(client_id: str = "") -> PipelineProgressEmitter:
    """Factory function for creating a progress emitter."""
    return PipelineProgressEmitter(client_id=client_id)
