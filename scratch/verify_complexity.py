import sys
import os
sys.path.append(os.getcwd())

from domain.models import PromptRequest
from services.analyzer import HeuristicPromptAnalyzer

def verify():
    analyzer = HeuristicPromptAnalyzer()
    
    test_cases = [
        {
            "name": "Basic Prompt",
            "prompt": "write a summary",
            "constraints": [],
            "expected": "basic"
        },
        {
            "name": "Intermediate Prompt",
            "prompt": "Create a React dashboard with a table. Ensure it uses Tailwind CSS.",
            "constraints": [],
            "expected": "intermediate"
        },
        {
            "name": "Advanced Prompt",
            "prompt": "Develop a marketing strategy. Constraints: must be under $500, avoid social media. Output format: PDF report.",
            "constraints": ["must be under $500", "avoid social media"],
            "expected": "advanced"
        },
        {
            "name": "Expert Prompt",
            "prompt": "Design a microservices architecture. Discuss trade-offs between REST and gRPC. Define metrics for latency and fault tolerance. Scope: only includes backend components.",
            "constraints": [],
            "expected": "expert"
        }
    ]
    
    for tc in test_cases:
        request = PromptRequest(
            raw_prompt=tc["prompt"],
            constraints=tc["constraints"]
        )
        result = analyzer._detect_complexity_level(tc["prompt"], request)
        print(f"Test: {tc['name']}")
        print(f"  Prompt: {tc['prompt'][:40]}...")
        print(f"  Detected: {result}")
        print(f"  Match: {'[OK]' if result == tc['expected'] else '[FAIL] (Expected ' + tc['expected'] + ')'}")
        print("-" * 40)

if __name__ == "__main__":
    verify()
