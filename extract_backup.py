import json
import sys

log_file = r'C:\Users\omkar\.gemini\antigravity\brain\a9c10019-2b29-4e72-ba01-fccf73010ca8\.system_generated\logs\overview.txt'

with open(log_file, 'r', encoding='utf-8') as f:
    for line in f:
        try:
            data = json.loads(line.strip())
            if data.get('type') == 'TOOL_RESPONSE' and data.get('tool_name') == 'view_file':
                output = data.get('output', '')
                if 'routers/governance.py' in output and 'Total Lines:' in output:
                    with open('governance_backup.txt', 'w', encoding='utf-8') as out:
                        out.write(output)
                    print("Found and wrote governance_backup.txt")
                    break
        except Exception as e:
            pass
