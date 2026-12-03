from datetime import datetime

from pydantic import BaseModel, ConfigDict


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    kb_id: str
    filename: str
    file_type: str
    size: int
    status: str
    error: str
    chunk_count: int
    ragflow_document_id: str
    created_at: datetime


class ChunkOut(BaseModel):
    id: str
    content: str
    document_id: str = ""
    document_name: str = ""
    page: int | None = None
    similarity: float | None = None