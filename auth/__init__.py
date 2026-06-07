# auth package — P2 security extensions
#
# Python prioritises the `auth/` package over the top-level `auth.py` file.
# This __init__.py loads auth.py via a direct file path so that existing callers
# using `from auth import verify_token, verify_password, ...` keep working.
import importlib.util as _ilu
import sys as _sys
import pathlib as _pl

_root_auth_path = _pl.Path(__file__).parent.parent / "auth.py"
_spec = _ilu.spec_from_file_location("_auth_root_module", _root_auth_path)
_mod  = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_mod)

# Re-export every public symbol so `from auth import X` works as before.
import types as _types
for _name, _obj in vars(_mod).items():
    if not _name.startswith("__"):
        globals()[_name] = _obj
