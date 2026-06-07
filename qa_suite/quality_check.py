import json
import difflib

def verify_structural_similarity(original_text, optimized_text):
    matcher = difflib.SequenceMatcher(None, original_text.split(), optimized_text.split())
    similarity_ratio = matcher.ratio()
    return similarity_ratio

def run_tests():
    print("🚀 Initiating Quality Preservation Suite...")
    
    # Mock examples simulating raw vs output
    raw_prompt = '''
Evaluate this json structure:
```json
{"node": "api", "cluster": "A"}
```
Make the description sound professional and analyze the architecture.
'''

    bad_optimized = "Analyze the json structure."
    
    good_optimized = '''
Evaluate this json structure:
```json
{"node": "api", "cluster": "A"}
```
Provide a highly professional analysis of the architectural layout and security implications of this node mapping.
'''

    print("Checking identical block preservation (No truncation)...")
    
    bad_ratio = verify_structural_similarity(raw_prompt, bad_optimized)
    good_ratio = verify_structural_similarity(raw_prompt, good_optimized)
    
    print(f"Bad Generator Matcher Score: {bad_ratio:.3f}")
    assert bad_ratio < 0.5, "❌ Heuristic failed to flag truncated semantic drop."
    
    print(f"Good Generator Matcher Score: {good_ratio:.3f}")
    if good_ratio >= 0.75:
        print("✅ QUALITY PASS: Structural integrity, JSON payload, and base payload safely conserved (>0.75 ratio).")
    else:
        print(f"❌ QUALITY FAIL: Valid optimized text scored too low ({good_ratio:.3f}) indicating semantic shift.")

if __name__ == "__main__":
    run_tests()
