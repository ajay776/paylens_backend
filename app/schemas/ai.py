from pydantic import BaseModel


class ConversationMessage(BaseModel):
    role: str  # "user" or "assistant"
    content: str


class AiChatRequest(BaseModel):
    message: str
    conversation_history: list[ConversationMessage] = []


class AiChatResponse(BaseModel):
    kind: str  # text | topspend | savings | transfers | compare
    text: str
    payload: dict
