import asyncio
from sqlalchemy import select
from database.models import Plan
from database.session import async_session

async def check_plans():
    async with async_session() as db:
        res = await db.execute(select(Plan))
        plans = res.scalars().all()
        print("Current Plans in DB:")
        for p in plans:
            print(f"- Code: {p.code}, Name: {p.name}, Price: {p.price_inr}, Limit: {p.monthly_prompt_limit}, Active: {p.active}")

if __name__ == "__main__":
    asyncio.run(check_plans())
