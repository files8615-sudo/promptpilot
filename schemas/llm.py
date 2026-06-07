from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any

class EnhancedPromptResponse(BaseModel):
    """Schema for the LLM's prompt enhancement result."""
    status: str = Field(..., description="Either 'success' or 'needs_clarification'")
    content: Optional[str] = Field(None, description="The enhanced prompt text if successful")
    reason: Optional[str] = Field(None, description="Reason for clarification if needed")
    questions: Optional[List[str]] = Field(None, description="Clarifying questions if needed")

class JudgeDimension(BaseModel):
    clarity: int
    specificity: int
    context_completeness: int
    constraint_quality: int
    output_control: int

class JudgeResponse(BaseModel):
    """Schema for the LLM's prompt quality evaluation."""
    score: int = Field(..., ge=1, le=10)
    badge: str
    feedback: str
    dimensions: JudgeDimension
    top_weaknesses: List[str] = Field(default_factory=list)
