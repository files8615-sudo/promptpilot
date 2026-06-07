from __future__ import annotations

import logging
import time
import uuid
from typing import Dict, Optional

logger = logging.getLogger(__name__)


class ApprovalStore:
    """Stores approval requests; uses Redis if available, otherwise in-memory."""

    def __init__(self):
        try:
            from shared_state import get_redis_client
            self._redis = get_redis_client()
        except Exception:
            self._redis = None
        self._mem: Dict[str, Dict] = {}

    def create_request(self, action: str, meta: Dict) -> str:
        req_id = uuid.uuid4().hex
        record = {
            'id': req_id,
            'action': action,
            'meta': meta,
            'status': 'pending',
            'created_at': time.time(),
        }
        if self._redis:
            try:
                self._redis.hset(f'gov:approvals:{req_id}', mapping=record)
            except Exception:
                self._mem[req_id] = record
        else:
            self._mem[req_id] = record
        logger.info('approvals: created request %s for action %s', req_id, action)
        return req_id

    def get_request(self, req_id: str) -> Optional[Dict]:
        if self._redis:
            try:
                raw = self._redis.hgetall(f'gov:approvals:{req_id}')
                if raw:
                    return {k.decode() if isinstance(k, bytes) else k: (v.decode() if isinstance(v, bytes) else v) for k, v in raw.items()}
            except Exception:
                pass
        return self._mem.get(req_id)

    def set_status(self, req_id: str, status: str) -> bool:
        if self._redis:
            try:
                self._redis.hset(f'gov:approvals:{req_id}', 'status', status)
                return True
            except Exception:
                pass
        if req_id in self._mem:
            self._mem[req_id]['status'] = status
            return True
        return False


_store: ApprovalStore | None = None


def get_approval_store() -> ApprovalStore:
    global _store
    if _store is None:
        _store = ApprovalStore()
    return _store
