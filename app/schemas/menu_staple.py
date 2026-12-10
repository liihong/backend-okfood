"""主食的入参和出参。不放进菜品大 schema，避免和菜品字段缠在一起。"""

from pydantic import BaseModel, Field


class StapleUpsertIn(BaseModel):
    """新建时省略 id；更新时带 id。"""

    id: int | None = Field(None, ge=1)
    name: str = Field(..., min_length=1, max_length=200)
    is_enabled: bool = True


class StapleAdminOut(BaseModel):
    id: int
    name: str
    is_enabled: bool
    created_at: str
