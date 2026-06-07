import asyncio
import os
from sqlalchemy.ext.asyncio import create_async_engine
from database.models import Base

# Force localhost for running script on host machine
DATABASE_URL = "postgresql+asyncpg://appuser:password@localhost:5432/appuser"
engine = create_async_engine(DATABASE_URL, echo=True)

async def init_db():
    print(f"Initializing database at: {engine.url}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    print("Database tables created successfully!")

if __name__ == "__main__":
    asyncio.run(init_db())