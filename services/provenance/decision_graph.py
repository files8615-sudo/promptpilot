import logging
import uuid
from datetime import datetime
from typing import Any, Dict

from sqlalchemy import Column, String, DateTime, JSON
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import declarative_base

logger = logging.getLogger(__name__)
Base = declarative_base()

class DecisionProvenance(Base):
    __tablename__ = "decision_provenance"
    
    id = Column(String(36), primary_key=True, index=True)
    request_id = Column(String, index=True, nullable=False)
    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False)
    context_snapshot = Column(JSON, nullable=False)


class DecisionGraphService:
    """
    Service for managing Configuration Lineage & Decision Provenance.
    Records exactly what state caused a decision (config versions, policy versions, etc.).
    """
    def __init__(self, db_session: AsyncSession):
        self.db_session = db_session

    async def record_provenance(self, request_id: str, context: Dict[str, Any]) -> str:
        """
        Records a snapshot of the state that caused a decision.
        Saves to Postgres via SQLAlchemy and returns a unique Provenance ID.
        """
        provenance_id = str(uuid.uuid4())
        logger.info(f"Recording provenance {provenance_id} for request {request_id}")
        
        try:
            provenance_record = DecisionProvenance(
                id=provenance_id,
                request_id=request_id,
                context_snapshot=context,
                timestamp=datetime.utcnow()
            )
            
            self.db_session.add(provenance_record)
            await self.db_session.commit()
            
            logger.info(f"Successfully recorded provenance {provenance_id} for request {request_id}")
            return provenance_id
        except Exception as e:
            await self.db_session.rollback()
            logger.error(f"Failed to record provenance for request {request_id}: {str(e)}", exc_info=True)
            raise
