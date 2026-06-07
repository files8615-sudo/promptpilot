#!/usr/bin/env python3
import json
import hashlib
import hmac
import sys
import argparse
import os
import binascii

try:
    from cryptography.hazmat.primitives.asymmetric import ed25519
    HAS_CRYPTO = True
except ImportError:
    HAS_CRYPTO = False

def verify_export(filepath: str, key_ring_path: str, fallback_secret: str, chunk_size: int = 1000):
    if not os.path.exists(filepath):
        print(f"[FAIL] Error: File not found - {filepath}")
        sys.exit(1)
        
    key_ring = {}
    if key_ring_path and os.path.exists(key_ring_path):
        try:
            with open(key_ring_path, 'r') as f:
                key_ring = json.load(f)
        except Exception as e:
            print(f"[FAIL] Error loading key ring: {e}")
            sys.exit(1)

    logs = []
    manifest = None
    is_ndjson = False
    
    with open(filepath, 'r') as f:
        lines = f.readlines()
        
    if not lines:
        print("[FAIL] File is empty")
        sys.exit(1)
        
    try:
        first_line_data = json.loads(lines[0])
        if "logs" in first_line_data and "integrity" in first_line_data:
            logs = first_line_data["logs"]
            manifest = {"integrity": first_line_data["integrity"]}
        else:
            is_ndjson = True
    except:
        is_ndjson = True
        
    calculated_root_hash = ""
    
    if is_ndjson:
        try:
            manifest = json.loads(lines[-1])
            if "manifest" not in manifest or "integrity" not in manifest:
                raise ValueError("No manifest found at end of NDJSON")
        except Exception as e:
            print(f"[FAIL] Error parsing NDJSON manifest: {e}")
            sys.exit(1)
            
        log_lines = lines[:-1]
        chunk_hashes = []
        current_chunk = []
        
        for line in log_lines:
            try:
                log_obj = json.loads(line)
                current_chunk.append(log_obj)
                logs.append(log_obj)
            except:
                print("[FAIL] Invalid JSON line in NDJSON")
                sys.exit(1)
                
            if len(current_chunk) >= chunk_size:
                chunk_json = json.dumps(current_chunk, sort_keys=True)
                chunk_hash = hashlib.sha256(chunk_json.encode("utf-8")).hexdigest()
                chunk_hashes.append(chunk_hash)
                current_chunk = []
                
        if current_chunk:
            chunk_json = json.dumps(current_chunk, sort_keys=True)
            chunk_hash = hashlib.sha256(chunk_json.encode("utf-8")).hexdigest()
            chunk_hashes.append(chunk_hash)
            
        combined_hashes = "".join(chunk_hashes)
        calculated_root_hash = hashlib.sha256(combined_hashes.encode("utf-8")).hexdigest()
        
        manifest_chunk_hashes = manifest.get("chunk_hashes", [])
        if len(manifest_chunk_hashes) != len(chunk_hashes):
            print("[FAIL] VERIFICATION FAILED: Chunk hashes mismatch! Partial tampering detected.")
            sys.exit(1)
        for expected_hash, calc_hash in zip(manifest_chunk_hashes, chunk_hashes):
            if not hmac.compare_digest(expected_hash, calc_hash):
                print("[FAIL] VERIFICATION FAILED: Chunk hashes mismatch! Partial tampering detected.")
                sys.exit(1)
            
    else:
        logs_json = json.dumps(logs, sort_keys=True)
        calculated_root_hash = hashlib.sha256(logs_json.encode("utf-8")).hexdigest()

    integrity = manifest["integrity"]
    expected_root_hash = integrity.get("root_hash", "")

    if not hmac.compare_digest(calculated_root_hash, expected_root_hash):
        print("[FAIL] VERIFICATION FAILED: Root hash mismatch! The logs have been tampered with.")
        sys.exit(1)

    key_id = integrity.get("key_id", "audit-key-v3")
    algorithm = integrity.get("algorithm", "hmac-sha256")
    signature = integrity.get("signature", "")
    
    is_valid = False
    
    if algorithm == "ed25519":
        if not HAS_CRYPTO:
            print("[FAIL] Error: cryptography library required for ed25519 verification.")
            sys.exit(1)
        
        pub_key_hex = key_ring.get(key_id)
        if not pub_key_hex:
            print(f"[FAIL] Error: Public key for {key_id} not found in key ring.")
            sys.exit(1)
            
        try:
            pub_key_bytes = binascii.unhexlify(pub_key_hex)
            public_key = ed25519.Ed25519PublicKey.from_public_bytes(pub_key_bytes)
            sig_bytes = binascii.unhexlify(signature)
            public_key.verify(sig_bytes, expected_root_hash.encode("utf-8"))
            is_valid = True
        except Exception as e:
            is_valid = False
            
    else:
        secret = fallback_secret
        if not secret:
            secret = key_ring.get(key_id, "0"*64)
            
        calculated_signature = hmac.new(
            secret.encode("utf-8"),
            expected_root_hash.encode("utf-8"),
            hashlib.sha256
        ).hexdigest()

        is_valid = hmac.compare_digest(calculated_signature, signature)

    if not is_valid:
        print("[FAIL] VERIFICATION FAILED: Cryptographic signature mismatch! The log bundle is not authentic.")
        sys.exit(1)

    print("[SUCCESS] VERIFICATION SUCCESSFUL: Audit export is authentic and has not been tampered with.")
    print(f"   Record count: {len(logs)}")
    print(f"   Root Hash: {calculated_root_hash}")
    print(f"   Key ID: {key_id}")
    print(f"   Algorithm: {algorithm}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Verify an enterprise audit log export.")
    parser.add_argument("file", help="Path to the JSON/NDJSON audit export file.")
    parser.add_argument("--key-ring", help="Path to key ring JSON file.")
    parser.add_argument("--fallback-key", default="0"*64, help="Fallback Key / Secret used for HMAC verification.")
    parser.add_argument("--chunk-size", type=int, default=1000, help="Chunk size for NDJSON verification.")
    
    args = parser.parse_args()
    verify_export(args.file, args.key_ring, args.fallback_key, args.chunk_size)
