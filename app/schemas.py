from datetime import datetime
from pydantic import BaseModel, Field
from .models import JobStatus, UserRole


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=80)
    password: str = Field(min_length=6, max_length=120)
    full_name: str | None = Field(default=None, max_length=150)
    role: UserRole = UserRole.operator


class UserOut(BaseModel):
    id: int
    username: str
    full_name: str | None
    role: UserRole
    is_active: bool
    created_at: datetime

    class Config:
        from_attributes = True


class ApiKeyOut(BaseModel):
    id: int
    name: str
    created_at: datetime
    last_used_at: datetime | None
    is_active: bool

    class Config:
        from_attributes = True


class CreatedApiKeyResponse(BaseModel):
    api_key: str
    item: ApiKeyOut


class FileResultOut(BaseModel):
    id: str
    original_filename: str
    transportadora: str | None
    codigo_rastreio: str | None
    num_nf: str | None
    chave_acesso_nf: str | None
    score: int
    is_fake: bool
    error_message: str | None

    class Config:
        from_attributes = True


class JobOut(BaseModel):
    id: str
    original_batch_name: str | None
    status: JobStatus
    total_files: int
    processed_files: int
    success_files: int
    failed_files: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error_message: str | None
    files: list[FileResultOut] = []

    class Config:
        from_attributes = True
