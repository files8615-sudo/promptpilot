import json
import hashlib
import hmac
import os
import sys

def main():
    print("Generating mock audit log export...")
    logs = [
        {
            "id": 1,
            "action": "user.login",
            "resource_type": "user",
            "resource_id": "123",
            "details": {"ip_address": "127.0.0.1", "browser": "VSCode-Audit-Agent"}
        },
        {
            "id": 2,
            "action": "policy.override",
            "resource_type": "governance_policy",
            "resource_id": "pol-992",
            "details": {"reason": "Incident recovery validation"}
        }
    ]
    
    # Sort keys to ensure exact matching format
    logs_json = json.dumps(logs, sort_keys=True)
    root_hash = hashlib.sha256(logs_json.encode("utf-8")).hexdigest()
    
    # We will use sixty-four zeros as the secret key
    secret_key = "0" * 64
    
    # Calculate HMAC signature using sha256
    signature = hmac.new(
        secret_key.encode("utf-8"),
        root_hash.encode("utf-8"),
        hashlib.sha256
    ).hexdigest()
    
    export_data = {
        "metadata": {
            "tenant_id": "tenant-test",
            "time_range": "2026-05-21 to 2026-05-21",
            "generated_at": "2026-05-21T15:52:00Z",
            "record_count": len(logs)
        },
        "logs": logs,
        "integrity": {
            "root_hash": root_hash,
            "signature": signature,
            "algorithm": "hmac-sha256",
            "key_id": "audit-key-v3"
        }
    }
    
    output_path = "scratch/audit_export_test.json"
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(export_data, f)
        
    print(f"Export generated and saved to: {output_path}")
    print(f"Root Hash: {root_hash}")
    print(f"Signature: {signature}")

if __name__ == "__main__":
    main()
