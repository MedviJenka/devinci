from pydantic import BaseModel, Field


class EvaluationSchema(BaseModel):
    confidence_score: float = Field(...,           description="Confidence score", ge=0.0, le=100)
    notes:            str   = Field(...,           description="Notes taken from this context ans session")
    improvements:     str   = Field(...,           description="Improvements taken from this context ans session")
    should_rerun:     bool  = Field(default=False, description="Whether or not the agent should rerun")
