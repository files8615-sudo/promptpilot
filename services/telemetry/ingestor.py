import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Dict, Any, List

from sqlalchemy import text
from dependencies import get_db

import aiosqlite
import json

logger = logging.getLogger(__name__)

class TelemetryIngestor:
    def __init__(self):
        self.wal_path = "telemetry_wal.db"
        self.worker_task = None
        self._init_task = None
        
    async def _init_db(self):
        try:
            async with aiosqlite.connect(self.wal_path) as db:
                await db.execute("CREATE TABLE IF NOT EXISTS wal (id INTEGER PRIMARY KEY, event TEXT)")
                await db.commit()
        except Exception as e:
            logger.error(f"Error initializing WAL db: {e}")

    async def record(
        self,
        event_type: str,
        tenant_id: str,
        org_id: str,
        request_id: str,
        payload: Dict[str, Any]
    ) -> None:
        """Fire and forget. Writes to durable WAL."""
        event = {
            "event_type": event_type,
            "tenant_id": tenant_id,
            "org_id": org_id,
            "request_id": request_id,
            "payload": payload,
            "collected_at": datetime.now(timezone.utc).isoformat()
        }
        try:
            async with aiosqlite.connect(self.wal_path) as db:
                await db.execute("INSERT INTO wal (event) VALUES (?)", (json.dumps(event),))
                await db.commit()
        except Exception as e:
            logger.error(f"Error writing telemetry event to WAL: {e}")

    async def _drain_worker(self):
        logger.info("Starting TelemetryIngestor drain worker with durable WAL")
        batch_max_size = 500
        
        # Ensure DB is initialized
        await self._init_task
        
        while True:
            try:
                await asyncio.sleep(0.5) # Poll interval
                
                async with aiosqlite.connect(self.wal_path) as db:
                    db.row_factory = aiosqlite.Row
                    async with db.execute(f"SELECT id, event FROM wal LIMIT {batch_max_size}") as cursor:
                        rows = await cursor.fetchall()
                        
                    if rows:
                        batch = []
                        ids = []
                        for row in rows:
                            try:
                                batch.append(json.loads(row["event"]))
                                ids.append(row["id"])
                            except Exception as e:
                                logger.error(f"Error parsing event from WAL: {e}")
                                # Delete bad rows later by keeping their ID
                                ids.append(row["id"])
                                
                        if batch:
                            await self._write_batch(batch)
                            
                        # Remove processed from WAL
                        placeholders = ",".join("?" * len(ids))
                        await db.execute(f"DELETE FROM wal WHERE id IN ({placeholders})", ids)
                        await db.commit()
                    
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Unhandled error in TelemetryIngestor drain worker: {e}")

    async def _write_batch(self, batch: List[Dict[str, Any]]):
        if not batch:
            return
            
        batch_id = str(uuid.uuid4())
        try:
            # We use an ad-hoc session since this is a background task
            # The get_db dependency is typically a generator, but we can manage our own session
            from database.session import async_session_maker
            
            async with async_session_maker() as session:
                stmt = text("""
                    INSERT INTO telemetry_batches (id, batch_id, tenant_id, org_id, event_type, event_payload, collected_at)
                    VALUES (:id, :batch_id, :tenant_id, :org_id, :event_type, :payload, :collected_at)
                """)
                import json
                params = [
                    {
                        "id": str(uuid.uuid4()),
                        "batch_id": batch_id,
                        "tenant_id": e.get("tenant_id"),
                        "org_id": e.get("org_id"),
                        "event_type": e.get("event_type"),
                        "payload": json.dumps(e.get("payload", {})),
                        "collected_at": e.get("collected_at")
                    }
                    for e in batch
                ]
                # Assuming execute accepts a list for many execution or we do it iteratively
                for p in params:
                    await session.execute(stmt, p)
                await session.commit()
        except Exception as e:
            logger.error(f"Failed to write telemetry batch {batch_id}: {e}")

_ingestor_instance = TelemetryIngestor()

def get_ingestor() -> TelemetryIngestor:
    return _ingestor_instance

async def start_ingestor_worker():
    if _ingestor_instance.worker_task is None:
        if _ingestor_instance._init_task is None:
            _ingestor_instance._init_task = asyncio.create_task(_ingestor_instance._init_db())
        _ingestor_instance.worker_task = asyncio.create_task(_ingestor_instance._drain_worker())
