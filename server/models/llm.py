"""The existing mobile WebSocket request envelope, with bounded validation."""

from typing import Literal
from pydantic import BaseModel, Field


class PromptInput(BaseModel):
    rawtext: str = Field(min_length=1, max_length=1_000_000)
    prompt: str = Field(max_length=100_000)
    prompt_type: str = Field(default="", max_length=100)
    subscription: bool = False


class ModelParameters(BaseModel):
    llm: Literal["openai", "gemini", "anthropic"] = "openai"
    temperature: float = Field(default=0, ge=0, le=2, allow_inf_nan=False)


class CompletionRequest(BaseModel):
    input: PromptInput
    parameters: ModelParameters = Field(default_factory=ModelParameters)
