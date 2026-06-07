import json
import sys

log_file = r'C:\Users\omkar\.gemini\antigravity\brain\a9c10019-2b29-4e72-ba01-fccf73010ca8\.system_generated\logs\overview.txt'
with open(log_file, 'r', encoding='utf-8') as f:
    for line in f:
        if 'routers/governance.py' in line:
            print("Found in line, type:", type(line))
            if 'view_file' in line:
                print("view_file is in line too")
                try:
                    data = json.loads(line)
                    if data.get('type') == 'TOOL_RESPONSE' and data.get('tool_name') == 'view_file':
                        print("Found TOOL_RESPONSE view_file")
                except Exception as e:
                    print("JSON error", e)
