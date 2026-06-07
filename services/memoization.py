from __future__ import annotations

import hashlib
import json
import time
from typing import Any


class TTLMemo:
    def __init__(self, ttl_seconds: float = 60.0, max_items: int = 1024):
        self.ttl_seconds = ttl_seconds
        self.max_items = max_items
        self._store: dict[str, tuple[float, Any]] = {}

    def _evict(self) -> None:
        now = time.time()
        stale = [k for k, (exp, _) in self._store.items() if exp <= now]
        for key in stale:
            self._store.pop(key, None)
        if len(self._store) <= self.max_items:
            return
        over_by = len(self._store) - self.max_items
        for key in list(self._store.keys())[:over_by]:
            self._store.pop(key, None)

    def get(self, key: str) -> Any | None:
        self._evict()
        item = self._store.get(key)
        if not item:
            return None
        exp, value = item
        if exp <= time.time():
            self._store.pop(key, None)
            return None
        return value

    def set(self, key: str, value: Any) -> None:
        self._evict()
        self._store[key] = (time.time() + self.ttl_seconds, value)


def stable_hash(payload: dict[str, Any]) -> str:
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()
