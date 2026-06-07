import os
import json

file_path = r'c:\Users\omkar\OneDrive\Desktop\Agent_Promte\extension-vscode\src\panels\AnalysisPanel.tsx'
if os.path.exists(file_path):
    with open(file_path, 'r', encoding='utf-8') as f:
        content = f.read()
    
    print("Starts with quote:", content.startswith('"'))
    print("Ends with quote:", content.endswith('"'))
    print("Length:", len(content))
    print("First 200 chars:")
    print(repr(content[:200]))
    print("Last 200 chars:")
    print(repr(content[-200:]))
    
    # Try parsing it if it is JSON-encoded
    if content.startswith('"') and content.endswith('"'):
        try:
            parsed = json.loads(content)
            print("Successfully parsed as JSON string. Decoded length:", len(parsed))
            # Let's save the decoded version to see if it fixes it
            # with open(file_path, 'w', encoding='utf-8') as f:
            #     f.write(parsed)
            # print("Wrote decoded version back to file!")
        except Exception as e:
            print("Failed to parse as JSON string:", e)
else:
    print("File does not exist")
