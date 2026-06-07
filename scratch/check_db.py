import sqlite3
import os

dbs = ['app.db', 'database.db', 'dev_local.db', 'test.db']
for db in dbs:
    if os.path.exists(db):
        conn = sqlite3.connect(db)
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables = [t[0] for t in cursor.fetchall()]
        print(f"{db}: {len(tables)} tables -> {tables[:10]}")
    else:
        print(f"{db} does not exist")
