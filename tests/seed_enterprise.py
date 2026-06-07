import asyncio
import random
from database.models import AsyncSessionLocal, User, Organization, OrganizationMember, AuditLog, utcnow
from sqlalchemy import select

async def seed_enterprise_data():
    async with AsyncSessionLocal() as db:
        # 1. Create Load Test Admin (ID 9999)
        res = await db.execute(select(User).filter(User.id == 9999))
        user = res.scalars().first()
        if not user:
            user = User(id=9999, username="enterprise_admin", email="admin@loadtest.corp", hashed_password="stub")
            db.add(user)
            await db.commit()
            await db.refresh(user)

        # 2. Create Enterprise Org
        res = await db.execute(select(Organization).filter(Organization.id == 999))
        org = res.scalars().first()
        if not org:
            org = Organization(id=999, name="Global LoadTest Corp", owner_user_id=user.id)
            db.add(org)
            await db.commit()
            await db.refresh(org)

        # 3. Add Admin as Owner
        res = await db.execute(select(OrganizationMember).filter(
            OrganizationMember.user_id == user.id,
            OrganizationMember.organization_id == org.id
        ))
        if not res.scalars().first():
            member = OrganizationMember(user_id=user.id, organization_id=org.id, role="owner")
            db.add(member)
            await db.commit()

        # 4. Seed 5,000 Audit Logs
        actions = ["prompt_optimize", "plan_upgrade", "user_login", "api_key_rotate", "workspace_create"]
        resources = ["prompt", "subscription", "auth", "security", "workspace"]
        
        print("Seeding 5,000 audit logs...")
        for i in range(5000):
            log = AuditLog(
                user_id=user.id,
                organization_id=org.id,
                action=random.choice(actions),
                resource_type=random.choice(resources),
                resource_id=f"res_{i}",
                details={"ip": "127.0.0.1", "browser": "LoadTest-Agent", "load_test_batch": True}
            )
            db.add(log)
            if i % 1000 == 0:
                await db.commit()
        
        await db.commit()
        print("Done! Seeding complete.")

if __name__ == "__main__":
    asyncio.run(seed_enterprise_data())
