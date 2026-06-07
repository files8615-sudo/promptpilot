import os

REPLACEMENTS = {
    "->": "->",
    "--": "--",
    "*": "*",
    "'": "'",
    "'": "'",
    """: '"',
    """: '"',
}

def fix_chars():
    for root, dirs, files in os.walk("."):
        for file in files:
            if file.endswith(".py"):
                path = os.path.join(root, file)
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        content = f.read()
                    
                    original_content = content
                    for char, replacement in REPLACEMENTS.items():
                        if char in content:
                            content = content.replace(char, replacement)
                    
                    if content != original_content:
                        print(f"Updating: {path}")
                        with open(path, "w", encoding="utf-8") as f:
                            f.write(content)
                except Exception as e:
                    print(f"Error processing {path}: {e}")

if __name__ == "__main__":
    fix_chars()
