from __future__ import annotations

from typing import Dict
from services.cost_service import MODEL_RATES


def calculate_cost_for_model(model: str, tokens: int) -> float:
    rate = MODEL_RATES.get(model, MODEL_RATES.get(model.split("-")[0], 0.01))
    return float(tokens) / 1000.0 * rate


def suggest_cheaper_model(current_model: str) -> str:
    # Return the cheapest model available
    sorted_models = sorted(MODEL_RATES.items(), key=lambda kv: kv[1])
    if sorted_models:
        return sorted_models[0][0]
    return current_model
