from typing import Literal
from pydantic import BaseModel, Field


class ConversationMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., max_length=4000)


class AiChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    conversation_history: list[ConversationMessage] = Field(default_factory=list, max_length=50)


class AiChatResponse(BaseModel):
    kind: str  # text | topspend | savings | transfers | compare
    text: str
    payload: dict
