import io, sys, os
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
env = {}
with open(os.path.join(os.path.dirname(__file__),'..', '.env.production'), encoding='utf-8', errors='replace') as f:
    for line in f:
        line = line.strip()
        if line and not line.startswith('#') and '=' in line:
            k, _, v = line.partition('=')
            env[k.strip()] = v.strip()

import psycopg2
conn = psycopg2.connect(env['DATABASE_URL'], connect_timeout=8)
cur = conn.cursor()

for tname in ['organizations','plans','subscriptions','users','workspaces','cost_ledger','prompt_analyses']:
    cur.execute(
        "SELECT column_name, data_type FROM information_schema.columns WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position;",
        (tname,)
    )
    cols = cur.fetchall()
    if cols:
        print("TABLE: " + tname)
        for c in cols:
            print("  " + c[0].ljust(35) + "  " + c[1])
        print()
conn.close()
