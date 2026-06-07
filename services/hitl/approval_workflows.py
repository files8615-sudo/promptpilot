import logging
import uuid
from typing import Dict, Any, Optional
from datetime import datetime, timezone
from redis.asyncio import Redis
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class ApprovalRequestStatus:
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"

class ApprovalRequestModel(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    action: str
    payload: Dict[str, Any]
    status: str = ApprovalRequestStatus.PENDING
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class ApprovalWorkflowService:
    """
    Human-in-the-Loop Operations service to manage
    approval states backed by Redis with TTL.
    """
    def __init__(self, redis_client: Redis, default_ttl_seconds: int = 86400):
        self.redis = redis_client
        self.default_ttl_seconds = default_ttl_seconds
        self.key_prefix = "hitl:approval:"

    def _get_key(self, request_id: str) -> str:
        return f"{self.key_prefix}{request_id}"

    async def request_approval(self, action: str, payload: Dict[str, Any]) -> str:
        """
        Creates a new approval request and stores it in Redis.
        Returns the unique request ID.
        """
        request = ApprovalRequestModel(action=action, payload=payload)
        logger.info(f"Creating approval request {request.id} for action: {action}")
        
        try:
            key = self._get_key(request.id)
            await self.redis.setex(
                key,
                self.default_ttl_seconds,
                request.model_dump_json()
            )
            return request.id
        except Exception as e:
            logger.error(f"Failed to store approval request {request.id}: {e}", exc_info=True)
            raise

    async def _get_request(self, request_id: str) -> Optional[ApprovalRequestModel]:
        try:
            key = self._get_key(request_id)
            data = await self.redis.get(key)
            if not data:
                return None
            return ApprovalRequestModel.model_validate_json(data)
        except Exception as e:
            logger.error(f"Failed to retrieve approval request {request_id}: {e}", exc_info=True)
            raise

    async def _update_request_status(self, request_id: str, new_status: str) -> ApprovalRequestModel:
        request = await self._get_request(request_id)
        if not request:
            raise ValueError(f"Approval request {request_id} not found or expired.")
        
        if request.status != ApprovalRequestStatus.PENDING:
            raise ValueError(f"Approval request {request_id} is already {request.status}.")
            
        request.status = new_status
        request.updated_at = datetime.now(timezone.utc).isoformat()
        
        try:
            key = self._get_key(request.id)
            # Keep remaining TTL if possible
            ttl = await self.redis.ttl(key)
            if ttl > 0:
                await self.redis.setex(key, ttl, request.model_dump_json())
            else:
                await self.redis.set(key, request.model_dump_json())
            return request
        except Exception as e:
            logger.error(f"Failed to update approval request {request_id} to {new_status}: {e}", exc_info=True)
            raise

    async def approve_request(self, request_id: str) -> Dict[str, Any]:
        """
        Approves a pending request.
        """
        logger.info(f"Approving request: {request_id}")
        updated_request = await self._update_request_status(request_id, ApprovalRequestStatus.APPROVED)
        logger.info(f"Request {request_id} successfully approved.")
        return updated_request.model_dump()

    async def reject_request(self, request_id: str) -> Dict[str, Any]:
        """
        Rejects a pending request.
        """
        logger.info(f"Rejecting request: {request_id}")
        updated_request = await self._update_request_status(request_id, ApprovalRequestStatus.REJECTED)
        logger.info(f"Request {request_id} successfully rejected.")
        return updated_request.model_dump()
