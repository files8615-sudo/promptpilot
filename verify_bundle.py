#!/usr/bin/env python3
"""Verify key functions exist in the compiled bundle."""
path = r"c:\Users\omkar\OneDrive\Desktop\Agent_Promte\extension-vscode\dist\extension.js"
with open(path, "r", encoding="utf-8") as f:
    c = f.read()

checks = [
    'switchPanel', 'tickSimulation', 'initHeatmap',
    'openAttackReplay', 'runSandboxSimulation', 'openTraceExplorer',
    'appendAuditEntry', 'testRoute', 'runSecureCheck',
    'panel-observe', 'panel-govern', 'panel-route',
    'panel-secure', 'panel-optimize', 'panel-audit',
]

for fn in checks:
    status = "FOUND" if fn in c else "MISSING"
    print(f"  {fn}: {status}")

print(f"\nBundle size: {len(c):,} bytes")
