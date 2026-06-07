import os

def check_break_glass() -> bool:
    """
    Looks for ./.breakglass file. If present and contains "EMERGENCY_OVERRIDE=1",
    it forces the system to ignore freezes.
    """
    breakglass_path = "./.breakglass"
    if os.path.exists(breakglass_path):
        try:
            with open(breakglass_path, "r") as f:
                content = f.read().strip()
                if "EMERGENCY_OVERRIDE=1" in content:
                    return True
        except Exception:
            pass
    return False
