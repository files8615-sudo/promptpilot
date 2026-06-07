import asyncio
from database.models import AsyncSessionLocal, AuditLog
from sqlalchemy import select

async def run():
    async with AsyncSessionLocal() as db:
        res = await db.execute(select(AuditLog))
        logs = res.scalars().all()
        print(f"Total audit logs found: {len(logs)}")
        for log in logs[:5]:
            print(f"- {log.created_at}: {log.action} on {log.resource_type}")

if __name__ == "__main__":
    asyncio.run(run())
