# JWT Algorithm Migration: HS256 → RS256

## Security Issue (HIGH-7)

The current JWT configuration uses **HS256** (HMAC-SHA256) with a shared secret.

> [!WARNING]
> HS256 means the same key is used for both **signing** and **verification**. If `SECRET_KEY` is ever compromised (e.g., leaked via committed `.env.docker`), an attacker can **forge arbitrary JWTs for any user ID** — granting admin access, impersonating any tenant, or bypassing all authorization.

## Target State: RS256

Migrate to **RS256** (RSA-SHA256) asymmetric signing:
- **Signing key** (RSA private key): Only held by the auth service, stored in Vault
- **Verification key** (RSA public key): Distributed openly, exposed via `/.well-known/jwks.json`

Compromise of the public key does **not** allow forging tokens.

---

## Migration Steps

### Step 1 — Generate RSA Key Pair
```bash
# Generate 4096-bit RSA private key
openssl genrsa -out jwt_private.pem 4096

# Extract public key
openssl rsa -in jwt_private.pem -pubout -out jwt_public.pem

# Store private key in Vault
vault kv put secret/universal-ai/jwt-signing-key private_key=@jwt_private.pem

# The public key can be stored in a ConfigMap (it's safe to be public)
kubectl create configmap jwt-public-key --from-file=jwt_public.pem -n universal-ai

# Clean up local copies
shred -u jwt_private.pem
```

### Step 2 — Update Supabase Configuration
In Supabase Dashboard → Settings → API → JWT Settings:
- Change JWT algorithm to **RS256**
- Paste the **private key** PEM content

### Step 3 — Update Application Code

**`auth/service_auth.py`:**
```python
# Before (HS256 — shared secret)
algorithm = 'HS256'
secret = os.environ['SECRET_KEY']

# After (RS256 — asymmetric)
algorithm = 'RS256'
# Signing (only auth service needs this):
private_key = open('/run/secrets/jwt-private-key').read()
# Verification (any service):
public_key = open('/etc/config/jwt-public-key/jwt_public.pem').read()
```

**`k8s/09-secrets-management.yaml`:**
```yaml
# Update ConfigMap
data:
  algorithm: "RS256"   # Changed from HS256
  # jwt-public-key is safe to store as ConfigMap (it's public)
---
# Update ExternalSecret to pull private key from Vault
apiVersion: external-secrets.io/v1beta1
kind: ExternalSecret
metadata:
  name: jwt-signing-key
  namespace: universal-ai
spec:
  secretStoreRef:
    name: vault-backend
    kind: SecretStore
  target:
    name: jwt-private-key-secret
  data:
  - secretKey: private_key
    remoteRef:
      key: universal-ai/jwt-signing-key
      property: private_key
```

### Step 4 — Force Token Rotation During Migration
```python
# Temporarily shorten token expiry to accelerate rotation
JWT_EXPIRY_MINUTES = 15  # Down from typical 60-1440

# Maintain HS256 verification for a 24-hour grace period for in-flight tokens
# Then remove HS256 verification after grace period
```

### Step 5 — Update JWKS Endpoint
```python
# routers/jwks.py — expose public key for external verification
from jose import jwk
from cryptography.hazmat.primitives.serialization import load_pem_public_key

@router.get("/.well-known/jwks.json")
async def get_jwks():
    public_key = load_pem_public_key(open('/etc/config/jwt-public-key/jwt_public.pem', 'rb').read())
    # Convert to JWK format and return
    return {"keys": [jwk.construct(public_key, algorithm="RS256").to_dict()]}
```

---

## Estimated Effort
- **Development:** 2–3 days
- **Testing:** 1 day (token round-trips, expiry, revocation)
- **Rollout:** 1 day (rolling deploy with grace period)
- **Total:** ~1 sprint

## Priority: HIGH
Completing this migration eliminates the risk that a single leaked `SECRET_KEY` allows complete JWT forgery for all users. Given that `SECRET_KEY` was previously committed to `.env.docker`, this migration should be treated as **urgent** post-rotation.
