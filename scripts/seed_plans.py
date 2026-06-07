import asyncio
import os
import sys
from decimal import Decimal

# Add parent directory to path to import database/models
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database.models import AsyncSessionLocal, Plan, engine
from sqlalchemy import select

async def seed_plans():
    async with AsyncSessionLocal() as db:
        # Define the developer-first runtime tiers.
        plans_data = [
            {
                "code": "free",
                "name": "Free",
                "monthly_prompt_limit": 50,
                "max_workspaces": 1,
                "price_inr": Decimal("0.00"),
                "active": True
            },
            {
                "code": "starter",
                "name": "Starter",
                "monthly_prompt_limit": 500,
                "max_workspaces": 1,
                "price_inr": Decimal("99.00"),
                "active": True
            },
            {
                "code": "pro",
                "name": "Pro",
                "monthly_prompt_limit": 1500,
                "max_workspaces": 1,
                "price_inr": Decimal("599.00"),
                "active": True
            },
            {
                "code": "team",
                "name": "Team",
                "monthly_prompt_limit": 6000,
                "max_workspaces": 5,
                "price_inr": Decimal("1999.00"),
                "active": True
            }
        ]

        
        for p_data in plans_data:
            # Check if exists
            result = await db.execute(select(Plan).filter(Plan.code == p_data["code"]))
            existing = result.scalars().first()
            
            if existing:
                print(f"Plan {p_data['code']} already exists. Updating...")
                for key, value in p_data.items():
                    setattr(existing, key, value)
            else:
                print(f"Creating plan {p_data['code']}...")
                new_plan = Plan(**p_data)
                db.add(new_plan)
        
        await db.commit()
        print("Seeding complete.")

if __name__ == "__main__":
    asyncio.run(seed_plans())
