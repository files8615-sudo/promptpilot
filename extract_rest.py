#!/usr/bin/env python3
"""Extract the remaining JS from dist/extension.js."""
import sys, os

path = r"c:\Users\omkar\OneDrive\Desktop\Agent_Promte\extension-vscode\dist\extension.js"
out = r"c:\Users\omkar\OneDrive\Desktop\Agent_Promte\extracted_js_rest.txt"

with open(path, "r", encoding="utf-8") as f:
    c = f.read()

# Find the analysisComplete handler
idx = c.find("case 'analysisComplete'")
if idx == -1:
    print("Not found!")
    sys.exit(1)

# Get 5000 chars from there
chunk = c[idx:idx+5000]

with open(out, "w", encoding="utf-8") as f:
    f.write(chunk)

print(f"Extracted {len(chunk)} chars starting at offset {idx}")

# Also find the end of the script tag / template literal
end_marker = c.find("</scr" + "ipt>", idx)
if end_marker != -1:
    rest = c[idx:end_marker+10]
    print(f"Total from analysisComplete to </script>: {len(rest)} chars")
    with open(out, "w", encoding="utf-8") as f:
        f.write(rest)
    print("Saved full remainder")
