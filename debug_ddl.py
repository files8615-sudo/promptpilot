import asyncio
import os
os.environ['DATABASE_URL'] = 'sqlite:///test_debug2.db'

async def main():
    from database.models import Base, engine
    from sqlalchemy import text
    
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
        
        result = await conn.execute(text("SELECT sql FROM sqlite_master WHERE name='webhook_delivery_log'"))
        row = result.fetchone()
        print('DDL:', row[0] if row else 'not found')
        
        result2 = await conn.execute(text("SELECT sql FROM sqlite_master WHERE name='invoices'"))
        row2 = result2.fetchone()
        print('Invoices DDL:', row2[0] if row2 else 'not found')

asyncio.run(main())
