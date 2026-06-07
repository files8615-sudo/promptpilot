#!/usr/bin/env python3
path = r"c:\Users\omkar\OneDrive\Desktop\Agent_Promte\extension-vscode\dist\extension.js"
with open(path, "r", encoding="utf-8") as f:
    c = f.read()

checks = [
    'panel-supervise', 'sup-tree', 'sup-supervisor', 'sup-worker',
    'saga-timeline', 'saga-step', 'checkpoint-drawer',
    'tickSupervision', 'renderSupervisionTree', 'renderSagaTimeline',
    'simulateWorkerCrash', 'retryFromCheckpoint', 'forceTerminate',
    'injectCrash', 'resetTree', 'updateFleetKPIs',
    'supKpiWorkflows', 'supKpiRetries', 'supKpiRollbacks',
    'supKpiTerminations', 'supKpiHealth', 'supKpiIntensity',
    'supervise-color', 'ERLANG MODE', 'One-For-All', 'One-For-One',
    'Rest-For-One', 'WORKFLOW-47F2', 'appendSupEvent',
    "7':'supervise",  # keyboard shortcut
]

ok = True
for fn in checks:
    found = fn in c
    status = "OK" if found else "MISSING"
    if not found:
        ok = False
    print(f"  [{status}] {fn}")

print()
print("ALL CHECKS PASSED" if ok else "SOME CHECKS FAILED")
print(f"Bundle size: {len(c):,} bytes")
