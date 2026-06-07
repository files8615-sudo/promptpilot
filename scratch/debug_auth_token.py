import sys
import os
sys.path.append(r"c:\Users\omkar\OneDrive\Desktop\Agent_Promte")

from fastapi.testclient import TestClient
from api import app
import json

client = TestClient(app)

payload = {"supabase_access_token": "invalid_signature_token_stuff"}

# Request 1
response1 = client.post("/auth/token", json=payload)
print("STATUS CODE 1:", response1.status_code)
print("RESPONSE BODY 1:", response1.text)

# Request 2
response2 = client.post("/auth/token", json=payload)
print("STATUS CODE 2:", response2.status_code)
print("RESPONSE BODY 2:", response2.text)
