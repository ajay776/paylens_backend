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
    user: UserSchema


class ApiResponse(BaseModel):
    success: bool
    data: object
    message: str
