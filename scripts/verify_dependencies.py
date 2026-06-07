"""
verify_dependencies.py
━━━━━━━━━━━━━━━━━━━━━━
CI build-time dependency verification script.
Verifies SHA-256 hashes of requirements.txt and package.json against a pinned schema
to prevent dependency poisoning and supply-chain compromise.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path


def calculate_sha256(path: Path) -> str:
    """Compute the SHA-256 hash of a file's content bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    root = Path(__file__).parent.parent
    req_file = root / "requirements.txt"
    pkg_file = root / "package.json"
    pins_file = root / "dependency-pins.json"

    if not req_file.exists():
        print("Error: requirements.txt not found!", file=sys.stderr)
        sys.exit(1)

    req_hash = calculate_sha256(req_file)
    pkg_hash = calculate_sha256(pkg_file) if pkg_file.exists() else ""

    # Self-bootstrapping: if pins file does not exist, initialize it
    if not pins_file.exists():
        pins_data = {
            "requirements_txt": {
                "hash": req_hash,
                "description": "Strictly locked python requirements"
            },
            "package_json": {
                "hash": pkg_hash,
                "description": "Strictly locked npm package configuration"
            }
        }
        pins_file.write_text(json.dumps(pins_data, indent=2), encoding="utf-8")
        print("dependency-pins.json initialized with current dependency hashes.")
        return

    # Load pinned hashes
    try:
        pins = json.loads(pins_file.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"Error: dependency-pins.json is corrupt: {exc}", file=sys.stderr)
        sys.exit(1)

    # Validate requirements.txt integrity
    expected_req = pins.get("requirements_txt", {}).get("hash")
    if expected_req != req_hash:
        print("CRITICAL SECURITY ERROR: requirements.txt hash mismatch!", file=sys.stderr)
        print(f"Expected: {expected_req}", file=sys.stderr)
        print(f"Actual:   {req_hash}", file=sys.stderr)
        print("Dependency supply-chain integrity validation FAILED.", file=sys.stderr)
        sys.exit(1)

    # Validate package.json integrity if present
    if pkg_file.exists():
        expected_pkg = pins.get("package_json", {}).get("hash")
        if expected_pkg != pkg_hash:
            print("CRITICAL SECURITY ERROR: package.json hash mismatch!", file=sys.stderr)
            print(f"Expected: {expected_pkg}", file=sys.stderr)
            print(f"Actual:   {pkg_hash}", file=sys.stderr)
            print("Dependency supply-chain integrity validation FAILED.", file=sys.stderr)
            sys.exit(1)

    print("Dependency supply-chain integrity validation PASSED.")


if __name__ == "__main__":
    main()
