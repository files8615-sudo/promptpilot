import hashlib

def _generate_key(raw_prompt: str, audience: str, output_format: str, target_mode: str = "auto") -> str:
    prompt_hash = hashlib.sha256(raw_prompt.encode('utf-8')).hexdigest()
    return f"semantic_cache:{prompt_hash}:{audience or ''}:{output_format or ''}:{target_mode}"

test_prompt = "Write a code for a login page"
modes = ["fast", "smart", "pro", "architect", "auto"]

keys = {mode: _generate_key(test_prompt, "", "", target_mode=mode) for mode in modes}

print("VERIFYING CACHE KEY UNIQUENESS:")
for mode, key in keys.items():
    print(f"Mode: {mode.upper():<10} | Key: {key}")

unique_keys = len(set(keys.values()))
if unique_keys == len(modes):
    print("\n✅ SUCCESS: All modes have unique cache keys.")
else:
    print(f"\n❌ FAILURE: Only {unique_keys}/{len(modes)} keys are unique.")
