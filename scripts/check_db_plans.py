import asyncio
import os
import sys
from sqlalchemy import select

# Add parent directory to path to import database/models
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database.models import AsyncSessionLocal, Plan

async def check_plans():
    async with AsyncSessionLocal() as db:
        res = await db.execute(select(Plan))
        plans = res.scalars().all()
        print("Current Plans in DB:")
        for p in plans:
            print(f"- Code: {p.code}, Name: {p.name}, Price: {p.price_inr}, Limit: {p.monthly_prompt_limit}, Active: {p.active}")

if __name__ == "__main__":
    asyncio.run(check_plans())
