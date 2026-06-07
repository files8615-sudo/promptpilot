#!/usr/bin/env python3
"""Fix the JSON-encoded AnalysisPanel.tsx file."""
import json, sys, os

path = r"c:\Users\omkar\OneDrive\Desktop\Agent_Promte\extension-vscode\src\panels\AnalysisPanel.tsx"

with open(path, "r", encoding="utf-8") as f:
    raw = f.read()

print(f"File size: {len(raw)} bytes")
print(f"First char: {repr(raw[0])}")
print(f"Last char: {repr(raw[-1])}")

# If it starts with a double-quote, it's JSON-encoded
if raw.startswith('"'):
    # Try strict=False to allow control characters
    try:
        decoded = json.loads(raw, strict=False)
        print(f"Decoded type: {type(decoded).__name__}")
        print(f"Decoded length: {len(decoded)}")
        print(f"First 100 chars: {repr(decoded[:100])}")
        
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(decoded)
        print("SUCCESS: File restored with json.loads(strict=False)")
        sys.exit(0)
    except json.JSONDecodeError as e:
        print(f"json.loads(strict=False) also failed: {e}")
    
    # Fallback: manual unescape
    print("Trying manual unescape...")
    content = raw
    # Strip surrounding quotes
    if content.startswith('"') and content.endswith('"'):
        content = content[1:-1]
    elif content.startswith('"'):
        content = content[1:]
    
    # Unescape common JSON escape sequences
    content = content.replace("\\n", "\n")
    content = content.replace("\\r", "\r")
    content = content.replace("\\t", "\t")
    content = content.replace('\\"', '"')
    content = content.replace("\\\\", "\\")
    content = content.replace("\\/", "/")
    
    print(f"Manual decode length: {len(content)}")
    print(f"First 100 chars: {repr(content[:100])}")
    
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    print("SUCCESS: File restored with manual unescape")
else:
    print("File does NOT start with a double-quote.")
    print(f"First 200 chars: {repr(raw[:200])}")
    
    if raw.strip().startswith("import"):
        print("File looks like valid TypeScript already!")
    else:
        print("Unknown format - cannot auto-fix.")
        sys.exit(1)
