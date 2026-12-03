from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.schemas.document import ChunkOut


class SessionCreate(BaseModel):
    title: str = "新对话"


class SessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    created_at: datetime


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    session_id: str
    role: str
    content: str
    references: str = "[]"
    created_at: datetime


class AskRequest(BaseModel):
    question: str
    kb_id: str | None = None
    top_k: int = 5
    similarity_threshold: float | None = None
    vector_weight: float | None = None


class AskResponse(BaseModel):
    message: MessageOut
    references: list[ChunkOut] = []


class RetrieveResponse(BaseModel):
    question: str
    elapsed_ms: int
    chunks: list[ChunkOut] = []