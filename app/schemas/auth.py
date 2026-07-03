from pydantic import BaseModel
import uuid


class GoogleAuthRequest(BaseModel):
    id_token: str


class UserSchema(BaseModel):
    id: str
    email: str
    name: str
    drive_folder_id: str | None = None

    model_config = {"from_attributes": True}


class AuthResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: UserSchema


class RefreshRequest(BaseModel):
    refresh_token: str


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class ApiResponse(BaseModel):
    success: bool
    data: object
    message: str
