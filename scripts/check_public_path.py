import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ['TESTING'] = '1'
from middleware.zero_trust_auth import _is_public_path
print('TESTING=', os.getenv('TESTING'))
print(_is_public_path('/api/observability/workflow-roi-report'))
