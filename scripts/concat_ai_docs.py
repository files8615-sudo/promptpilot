import os

ai_dir = os.path.join(os.getcwd(), ".ai")
output_file = os.path.join(os.getcwd(), "AI_KNOWLEDGE_BASE.md")

with open(output_file, "w", encoding="utf-8") as out_f:
    out_f.write("# Complete AI Architecture Knowledge Base\n\n")
    for filename in sorted(os.listdir(ai_dir)):
        if filename.endswith(".md"):
            filepath = os.path.join(ai_dir, filename)
            with open(filepath, "r", encoding="utf-8") as in_f:
                content = in_f.read()
                out_f.write(f"<!-- BEGIN {filename} -->\n")
                out_f.write(content)
                out_f.write(f"\n<!-- END {filename} -->\n\n---\n\n")

print(f"Successfully concatenated all files into {output_file}")
