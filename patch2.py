content = open('api.py', encoding='utf-8').read()

old = 'if __name__ == "__main__":\n    uvicorn.run('
new = 'if __name__ == "__main__":\n    print(">>> ABOUT TO CALL uvicorn.run <<<", flush=True)\n    uvicorn.run('

if old in content:
    open('api.py', 'w', encoding='utf-8').write(content.replace(old, new, 1))
    print('Patched')
else:
    print('NOT FOUND - checking...')
    idx = content.find('uvicorn.run')
    print(repr(content[idx-50:idx+30]))
