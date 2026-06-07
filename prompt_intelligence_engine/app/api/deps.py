from __future__ import annotations

from fastapi import Request

from prompt_intelligence_engine.app.core.container import ApplicationContainer


def get_container(request: Request) -> ApplicationContainer:
    return request.app.state.container