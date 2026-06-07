import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from api import app
from fastapi.testclient import TestClient

with TestClient(app) as client:
    print('client.app is app?', client.app is app)
    print('has skip_zero_trust?', hasattr(client.app.state, 'skip_zero_trust'))
    try:
        print('skip_zero_trust=', client.app.state.skip_zero_trust)
    except Exception as e:
        print('error reading skip_zero_trust', e)
    # set it
    client.app.state.skip_zero_trust = True
    print('set skip_zero_trust to True')
    print('now skip_zero_trust=', client.app.state.skip_zero_trust)
print('done')
