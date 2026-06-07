import json

with open('analysis_panel_history.json', 'r', encoding='utf-8') as f:
    changes = json.load(f)

content = ''
for step_idx, name, args in changes:
    if step_idx == 942:
        break # Skip the disaster step!
    
    if name == 'write_to_file':
        code = args.get('CodeContent', '')
        # Handle stringified codecontent if it was stringified
        if isinstance(code, str) and code.startswith('"') and code.endswith('"') and '\\n' in code:
            try:
                code = json.loads(code)
            except: pass
        content = code
        print(f'Applied write_to_file at {step_idx}')
    
    elif name == 'multi_replace_file_content':
        chunks = args.get('ReplacementChunks', '[]')
        if isinstance(chunks, str):
            try:
                chunks = json.loads(chunks)
            except:
                chunks = []
        
        for idx, chunk in enumerate(chunks):
            target = chunk.get('TargetContent', '')
            replacement = chunk.get('ReplacementContent', '')
            
            # Handle if the chunks were stringified
            if isinstance(target, str) and target.startswith('"') and target.endswith('"') and '\\n' in target:
                try: target = json.loads(target)
                except: pass
            if isinstance(replacement, str) and replacement.startswith('"') and replacement.endswith('"') and '\\n' in replacement:
                try: replacement = json.loads(replacement)
                except: pass

            if target in content:
                content = content.replace(target, replacement, 1)
            else:
                print(f'WARNING: Chunk {idx} at step {step_idx} failed to match!')
        print(f'Applied multi_replace at {step_idx}')

with open(r'c:\Users\omkar\OneDrive\Desktop\Agent_Promte\extension-vscode\src\panels\AnalysisPanel.tsx', 'w', encoding='utf-8') as f:
    f.write(content)

print(f'Successfully recovered file! Final size: {len(content)} bytes')
