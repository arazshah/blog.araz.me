from pydantic import BaseModel
from typing import Optional
from datetime import datetime

class PostBase(BaseModel):
    title: str
    ascii_art: Optional[str] = None
    content: str
    tags: Optional[str] = None
    read_time: Optional[str] = "3 min"

class PostCreate(PostBase):
    pass

class PostResponse(PostBase):
    id: int
    author: str
    created_at: datetime

    class Config:
        from_attributes = True

class Token(BaseModel):
    access_token: str
    token_type: str