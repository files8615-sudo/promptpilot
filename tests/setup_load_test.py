import asyncio
from database.models import AsyncSessionLocal, User, Organization, OrganizationMember
from auth import create_access_token
from sqlalchemy import select

async def setup_load_test_user():
    async with AsyncSessionLocal() as db:
        # 1. Create or get user
        res = await db.execute(select(User).filter(User.email == "loadtest@enterprise.com"))
        user = res.scalars().first()
        if not user:
            user = User(email="loadtest@enterprise.com", full_name="Load Test Admin")
            db.add(user)
            await db.commit()
            await db.refresh(user)

        # 2. Create or get org
        res = await db.execute(select(Organization).filter(Organization.name == "LoadTestCorp"))
        org = res.scalars().first()
        if not org:
            org = Organization(name="LoadTestCorp", owner_user_id=user.id)
            db.add(org)
            await db.commit()
            await db.refresh(org)

        # 3. Add user as Admin to org
        res = await db.execute(select(OrganizationMember).filter(
            OrganizationMember.user_id == user.id,
            OrganizationMember.organization_id == org.id
        ))
        if not res.scalars().first():
            member = OrganizationMember(user_id=user.id, organization_id=org.id, role="admin")
            db.add(member)
            await db.commit()

        token = create_access_token(data={"sub": str(user.id)})
        print(f"LOAD_TEST_TOKEN={token}")

if __name__ == "__main__":
    asyncio.run(setup_load_test_user())
