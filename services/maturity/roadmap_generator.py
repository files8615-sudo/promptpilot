from typing import Dict, Any, List

class RoadmapGenerator:
    """
    Analyzes the current maturity scores and generates actionable next steps.
    """
    
    def __init__(self, maturity_results: Dict[str, Any]):
        self.maturity_results = maturity_results

    def generate(self) -> List[Dict[str, str]]:
        roadmap = []
        
        subsystems = self.maturity_results.get("subsystems", {})
        
        for name, data in subsystems.items():
            score = data.get("score", 1)
            if score < 4:
                roadmap.append({
                    "subsystem": name,
                    "action": f"Upgrade {name} to level {score + 1}",
                    "effort": "Medium",
                    "priority": "High" if score <= 2 else "Medium"
                })
                
        # If overall score is good but some missing parts
        if len(roadmap) == 0:
            roadmap.append({
                "subsystem": "Platform",
                "action": "Maintain Level 4/5 operations, conduct quarterly audits.",
                "effort": "Low",
                "priority": "Low"
            })
            
        return roadmap
