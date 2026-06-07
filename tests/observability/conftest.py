"""
tests/observability/conftest.py
================================
Minimal conftest for observability tests.
Inserts the repo root into sys.path so that the `observability`,
`tracing`, and `routers` packages are importable without installing
the project as a package.
"""
import sys
import os

# Repo root = two levels up from this file (tests/observability/conftest.py)
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
