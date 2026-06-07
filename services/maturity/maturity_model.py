from dataclasses import dataclass
from typing import Dict, List, Any

@dataclass
class MaturityLevel:
    level: int
    name: str
    description: str

MATURITY_LEVELS = [
    MaturityLevel(1, "Ad Hoc", "Processes are undocumented and driven by individual effort."),
    MaturityLevel(2, "Repeatable", "Basic processes are established but may not be strictly followed."),
    MaturityLevel(3, "Defined", "Processes are documented, standardized, and integrated."),
    MaturityLevel(4, "Managed", "Processes are measured and controlled using quantitative metrics."),
    MaturityLevel(5, "Optimizing", "Continuous improvement is enabled by quantitative feedback.")
]

class MaturityModel:
    """
    Defines the Platform Maturity Model.
    Evaluates different subsystems to generate an overall maturity score.
    """
    def __init__(self, subsystems: List[Any]):
        self.subsystems = subsystems

    async def evaluate(self) -> Dict[str, Any]:
        results = {}
        total_score = 0
        max_possible = len(self.subsystems) * 5
        
        for subsystem in self.subsystems:
            score_data = await subsystem.score()
            results[subsystem.name] = score_data
            total_score += score_data["score"]
            
        overall_level = int(round(total_score / len(self.subsystems))) if self.subsystems else 1
        
        return {
            "overall_level": overall_level,
            "overall_name": MATURITY_LEVELS[overall_level - 1].name if overall_level <= 5 else "Unknown",
            "subsystems": results
        }
