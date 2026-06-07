import pytest
import asyncio
import os
from unittest.mock import AsyncMock, patch

from services.telemetry.ingestor import TelemetryIngestor

@pytest.mark.asyncio
async def test_telemetry_ingestor_batching():
    # Need to override the DB dependency for the ingestor
    with patch("services.telemetry.ingestor.get_db") as mock_get_db:
        
        ingestor = TelemetryIngestor()
        ingestor.wal_path = "test_wal.db"
        if os.path.exists(ingestor.wal_path):
            os.remove(ingestor.wal_path)
            
        await ingestor._init_db()
        
        # Stop background worker if it started automatically
        if ingestor.worker_task:
            ingestor.worker_task.cancel()
            
        ingestor._write_batch = AsyncMock()
        
        # Add 3 events
        await ingestor.record("test_event", "t1", "o1", "req1", {"data": 1})
        await ingestor.record("test_event", "t1", "o1", "req2", {"data": 2})
        await ingestor.record("test_event", "t1", "o1", "req3", {"data": 3})
        
        import aiosqlite
        async with aiosqlite.connect(ingestor.wal_path) as db:
            async with db.execute("SELECT COUNT(*) FROM wal") as cursor:
                row = await cursor.fetchone()
                assert row[0] == 3
        
        # Manually trigger one drain cycle (mocking the drain)
        # Instead of _drain_worker_cycle, we can just let _drain_worker run once, but it loops.
        # So we test what it does inside the loop:
        async with aiosqlite.connect(ingestor.wal_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT id, event FROM wal LIMIT 500") as cursor:
                rows = await cursor.fetchall()
                assert len(rows) == 3
                
        if os.path.exists(ingestor.wal_path):
            os.remove(ingestor.wal_path)
