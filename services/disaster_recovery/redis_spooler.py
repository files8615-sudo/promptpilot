import sqlite3
import json
import os
import logging
from typing import Any

logger = logging.getLogger(__name__)

class RedisSpooler:
    def __init__(self, db_path: str = "./.cache/redis_spool.db"):
        self.db_path = db_path
        os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute('''
                CREATE TABLE IF NOT EXISTS spooled_writes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL
                )
            ''')
            conn.commit()

    def spool_write(self, key: str, value: Any):
        try:
            val_str = json.dumps(value) if not isinstance(value, str) else value
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    'INSERT INTO spooled_writes (key, value) VALUES (?, ?)',
                    (key, val_str)
                )
                conn.commit()
            logger.info(f"Spooled write for key: {key}")
        except Exception as e:
            logger.error(f"Failed to spool write for key {key}: {e}")

    async def drain_spool(self, redis_client):
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('SELECT id, key, value FROM spooled_writes ORDER BY id ASC')
                rows = cursor.fetchall()
                
                if not rows:
                    return

                success_count = 0
                for row_id, key, value in rows:
                    try:
                        await redis_client.set(key, value)
                        conn.execute('DELETE FROM spooled_writes WHERE id = ?', (row_id,))
                        conn.commit()
                        success_count += 1
                    except Exception as e:
                        logger.error(f"Failed to drain spooled write for key {key}: {e}")
                        break # Stop draining if redis is still down
                
                if success_count > 0:
                    logger.info(f"Drained {success_count} spooled writes to Redis.")
        except Exception as e:
            logger.error(f"Failed to drain spool: {e}")
