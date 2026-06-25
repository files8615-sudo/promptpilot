"""
Slow Query Monitoring Middleware
Logs queries exceeding 100ms threshold for performance debugging.
"""
import logging
import os
import time
from typing import Callable

from fastapi import Request, Response
from sqlalchemy import event
from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)

SLOW_QUERY_THRESHOLD_MS = float(os.getenv("SLOW_QUERY_THRESHOLD_MS", "100"))


def setup_slow_query_logging(engine: Engine):
    """
    Register SQLAlchemy event listeners to log slow queries.
    Tracks query execution time and logs queries exceeding threshold.
    """
    
    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        conn.info.setdefault("query_start_time", []).append(time.perf_counter())
    
    @event.listens_for(engine.sync_engine, "after_cursor_execute")
    def after_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        try:
            start_time = conn.info.get("query_start_time", []).pop()
            elapsed_ms = (time.perf_counter() - start_time) * 1000
            
            if elapsed_ms > SLOW_QUERY_THRESHOLD_MS:
                logger.warning(
                    "Slow query detected",
                    extra={
                        "elapsed_ms": round(elapsed_ms, 2),
                        "statement": statement[:500],
                        "parameters": str(parameters)[:200] if parameters else None
                    }
                )
        except IndexError:
            pass


class SlowQueryMiddleware:
    """
    FastAPI middleware to track database query time per request.
    Logs requests with total DB time exceeding threshold.
    """
    
    def __init__(self, app, threshold_ms: float = 200):
        self.app = app
        self.threshold_ms = threshold_ms
    
    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        
        start_time = time.perf_counter()
        
        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                elapsed_ms = (time.perf_counter() - start_time) * 1000
                if elapsed_ms > self.threshold_ms:
                    logger.warning(
                        "Slow request with high DB time",
                        extra={
                            "path": scope.get("path"),
                            "method": scope.get("method"),
                            "total_ms": round(elapsed_ms, 2)
                        }
                    )
            await send(message)
        
        await self.app(scope, receive, send_wrapper)
