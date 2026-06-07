#!/usr/bin/env python3
"""
RSA Key Generator for Production Token Signing.

Generates a 2048-bit RSA key pair for RS256 JWT signing.
Replaces HS256 (symmetric HMAC) with RS256 (asymmetric RSA).

Usage:
    python scripts/generate_rsa_keys.py

Output:
    keys/private_key.pem  -- keep SECRET, add to RSA_PRIVATE_KEY env var
    keys/public_key.pem   -- distribute to token verifiers, add to RSA_PUBLIC_KEY env var

Security notes:
    - The private key MUST be stored in a secrets manager (Vault, AWS Secrets Manager)
    - NEVER commit private_key.pem to git
    - The public key can be safely distributed / exposed via /.well-known/jwks.json
    - Rotate keys every 90 days or immediately after suspected compromise
"""
import os
import sys
from pathlib import Path


def generate_rsa_keys(key_size: int = 2048, output_dir: str = "keys") -> None:
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.backends import default_backend
    except ImportError:
        print("ERROR: cryptography package not installed.")
        print("Install with: pip install cryptography")
        sys.exit(1)

    Path(output_dir).mkdir(exist_ok=True)
    private_path = Path(output_dir) / "private_key.pem"
    public_path  = Path(output_dir) / "public_key.pem"

    # Generate RSA key pair
    private_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=key_size,
        backend=default_backend(),
    )
    public_key = private_key.public_key()

    # Serialize private key (PKCS8 PEM, no passphrase)
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    # Serialize public key (SubjectPublicKeyInfo PEM)
    public_pem = public_key.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )

    # Write files with restrictive permissions
    private_path.write_bytes(private_pem)
    public_path.write_bytes(public_pem)
    try:
        os.chmod(private_path, 0o600)  # Owner read-only
        os.chmod(public_path,  0o644)  # World-readable (intentional for public key)
    except Exception:
        pass  # Windows doesn't support POSIX permissions

    print(f"\n✅ RSA {key_size}-bit key pair generated:")
    print(f"   Private: {private_path.absolute()}")
    print(f"   Public:  {public_path.absolute()}")
    print(f"\n📋 Add to your .env or secrets manager:")
    print(f"\n   RSA_PRIVATE_KEY_FILE={private_path.absolute()}")
    print(f"   RSA_PUBLIC_KEY_FILE={public_path.absolute()}")
    print(f"\n   OR inline (replace newlines with \\n):")

    priv_inline = private_pem.decode().replace("\n", "\\n")
    pub_inline  = public_pem.decode().replace("\n", "\\n")
    print(f"\n   RSA_PRIVATE_KEY=\"{priv_inline[:60]}...\"")
    print(f"   RSA_PUBLIC_KEY=\"{pub_inline[:60]}...\"")

    print(f"\n⚠️  SECURITY: Never commit {private_path} to git!")
    print(f"   Add to .gitignore: keys/private_key.pem\n")

    # Also generate a JWKS JSON for the public key endpoint
    _generate_jwks(public_key, output_dir)


def _generate_jwks(public_key, output_dir: str) -> None:
    """Generate JWKS JSON for /.well-known/jwks.json endpoint."""
    try:
        from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
        from cryptography.hazmat.primitives import hashes
        import base64
        import json
        import hashlib

        pub_numbers = public_key.public_numbers()

        def _b64url(n: int, length: int = None) -> str:
            raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
            if length:
                raw = raw.rjust(length, b"\x00")
            return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

        # Generate key ID from SHA-256 of public key
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.backends import default_backend
        pub_der = public_key.public_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        kid = hashlib.sha256(pub_der).hexdigest()[:16]

        jwks = {
            "keys": [{
                "kty": "RSA",
                "alg": "RS256",
                "use": "sig",
                "kid": kid,
                "n":   _b64url(pub_numbers.n),
                "e":   _b64url(pub_numbers.e),
            }]
        }

        jwks_path = Path(output_dir) / "jwks.json"
        jwks_path.write_text(json.dumps(jwks, indent=2))
        print(f"   JWKS:    {jwks_path.absolute()}")
        print(f"   Serve this file at: GET /.well-known/jwks.json")
    except Exception as exc:
        print(f"   (JWKS generation skipped: {exc})")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Generate RSA key pair for JWT RS256 signing")
    parser.add_argument("--size", type=int, default=2048, help="Key size in bits (2048 or 4096)")
    parser.add_argument("--output", default="keys", help="Output directory")
    args = parser.parse_args()

    if args.size not in (2048, 4096):
        print("ERROR: key size must be 2048 or 4096")
        sys.exit(1)

    generate_rsa_keys(key_size=args.size, output_dir=args.output)
