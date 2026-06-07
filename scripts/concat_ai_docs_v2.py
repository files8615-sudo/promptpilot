import os

ai_dir = os.path.join(os.getcwd(), ".ai")
output_file = os.path.join(os.getcwd(), "AI_KNOWLEDGE_BASE.md")

with open(output_file, "w", encoding="utf-8") as out_f:
    out_f.write("# Complete AI Architecture Knowledge Base\n\n")
    for root, dirs, files in os.walk(ai_dir):
        for filename in sorted(files):
            if filename.endswith(".md"):
                filepath = os.path.join(root, filename)
                rel_path = os.path.relpath(filepath, ai_dir)
                with open(filepath, "r", encoding="utf-8") as in_f:
                    content = in_f.read()
                    out_f.write(f"<!-- BEGIN {rel_path} -->\n")
                    out_f.write(content)
                    out_f.write(f"\n<!-- END {rel_path} -->\n\n---\n\n")

print(f"Successfully concatenated all files into {output_file}")
