"""Replace the entire uvicorn.run block with a fast-start version."""
import re

content = open('api.py', encoding='utf-8').read()

# Find the entire if __name__ == "__main__": block
old_marker = 'if __name__ == "__main__":\n    print(">>> ABOUT TO CALL uvicorn.run <<<", flush=True)\n    uvicorn.run('

# Find where the block starts
start = content.find('if __name__ == "__main__":\n    print(">>> ABOUT TO CALL uvicorn.run')
if start == -1:
    start = content.find('if __name__ == "__main__":\n    uvicorn.run(')

# Find the closing ')' of uvicorn.run — count parens from 'uvicorn.run('
run_start = content.find('uvicorn.run(', start)
depth = 0
i = run_start + len('uvicorn.run(')
depth = 1
while i < len(content) and depth > 0:
    if content[i] == '(':
        depth += 1
    elif content[i] == ')':
        depth -= 1
    i += 1

end = i  # character after the closing ')'

old_block = content[start:end]

new_block = '''if __name__ == "__main__":
    import os as _os
    # FIX: Use reload_dirs to watch ONLY Python source directories.
    # Previously reload=True with reload_excludes caused Uvicorn/watchfiles to
    # scan ALL files (including node_modules, .venv with 100k+ files) before
    # applying exclusions -- causing a 2+ minute hang on Windows.
    # reload_dirs restricts the watcher to only the specified directories,
    # skipping node_modules, .venv, frontend, etc. entirely.
    _src_dirs = [
        _os.path.dirname(_os.path.abspath(__file__)),  # project root .py files
    ]
    # Only include subdirs that contain Python source
    _watch_subdirs = ["routers", "services", "database", "middleware", "workers",
                      "config", "domain", "auth", "dependencies"]
    _reload_dirs = [d for d in [_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), s)
                                for s in _watch_subdirs]
                    if _os.path.isdir(d)]
    _reload_dirs.append(_os.path.dirname(_os.path.abspath(__file__)))  # root .py files

    uvicorn.run(
        "api:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        reload_dirs=_reload_dirs,
    )'''

if old_block:
    content = content[:start] + new_block + content[end:]
    open('api.py', 'w', encoding='utf-8').write(content)
    print(f"Patched {len(old_block)} chars → {len(new_block)} chars")
    print("Old block preview:", repr(old_block[:80]))
else:
    print("ERROR: block not found")
