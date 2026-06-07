import json
import os

prev_id = "7eb264df-0f6e-4e20-b2f6-3f3dc143fdc5"
transcript_path = f"C:\\Users\\omkar\\.gemini\\antigravity\\brain\\{prev_id}\\.system_generated\\logs\\transcript.jsonl"

if not os.path.exists(transcript_path):
    print("Previous conversation transcript does not exist!")
    exit(1)

with open(transcript_path, 'r', encoding='utf-8') as f:
    for i, line in enumerate(f):
        try:
            data = json.loads(line)
            content_str = str(data)
            if "api.py" in content_str and "Total Lines:" in content_str:
                for l in data.get("content", "").split('\n')[:15]:
                    if "Showing lines" in l or "Total Lines:" in l or "File Path:" in l:
                        print(f"Line {i} metadata: {l}")
        except Exception:
            pass
