import sys
sys.path.append("c:\\Users\\omkar\\OneDrive\\Desktop\\Agent_Promte")

from fastapi.testclient import TestClient
from api import app
from services.compliance_engine import generate_erasure_certificate

user_id = 12345
cert = generate_erasure_certificate(user_id, key_version="v2")
cert_id = cert["certificate_id"]

with TestClient(app) as client:
    try:
        client.app.state.skip_zero_trust = True
    except Exception:
        pass
    
    # Test GET
    resp = client.get(f"/user/erasure-verify?certificate_id={cert_id}")
    print("GET STATUS:", resp.status_code)
    print("GET RESPONSE:", resp.text)
    
    # Test POST
    payload = {
        "certificate_id": cert_id,
        "hsm_signature": cert["hsm_signature"],
        "user_id": user_id,
        "timestamp": cert["timestamp"],
        "key_version": "v2"
    }
    resp_post = client.post("/user/erasure-verify", json=payload)
    print("POST STATUS:", resp_post.status_code)
    print("POST RESPONSE:", resp_post.text)
