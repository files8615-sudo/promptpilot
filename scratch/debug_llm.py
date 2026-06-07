import os
import time
from llm_service import LLMService

def debug_llm():
    print("Testing LLMService directly...")
    service = LLMService()
    
    print(f"Groq Available: {service.is_groq_available()}")
    print(f"OpenAI Available: {service.is_openai_available()}")
    
    request_data = {"raw_prompt": "Tell a joke about AI."}
    analysis_data = {"task_type": "general", "domain": "comedy"}
    base_prompt = "Joke template"
    
    start = time.perf_counter()
    result = service.enhance_prompt(
        request_data, 
        analysis_data, 
        base_prompt, 
        provider="groq",
        model="llama-3.1-8b-instant"
    )
    end = time.perf_counter()
    
    print(f"Result: {result}")
    print(f"Time Taken: {end - start:.2f} seconds")

if __name__ == "__main__":
    debug_llm()
