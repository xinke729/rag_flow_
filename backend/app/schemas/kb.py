from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class KBCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str = ""


class KBOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    description: str
    ragflow_dataset_id: str
    ragflow_chat_id: str
    created_at: datetime