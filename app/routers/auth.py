from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.core.database import get_db
from app.core.security import create_access_token
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.auth import GoogleAuthRequest, AuthResponse, UserSchema
from app.services.google_auth import verify_google_id_token

router = APIRouter(prefix="/auth", tags=["auth"])


def _ok(data, message="OK"):
    return {"success": True, "data": data, "message": message}


@router.post("/google")
async def google_login(payload: GoogleAuthRequest, db: AsyncSession = Depends(get_db)):
    info = verify_google_id_token(payload.id_token)

    result = await db.execute(select(User).where(User.google_id == info["google_id"]))
    user = result.scalar_one_or_none()

    if user:
        user.email = info["email"]
        user.name = info["name"]
    else:
        user = User(
            google_id=info["google_id"],
            email=info["email"],
            name=info["name"],
        )
        db.add(user)
        await db.flush()

    token = create_access_token(str(user.id))
    return _ok(
        AuthResponse(
            access_token=token,
            user=UserSchema(
                id=str(user.id),
                email=user.email,
                name=user.name,
                drive_folder_id=user.drive_folder_id,
            ),
        ).model_dump(),
        "Login successful",
    )


@router.get("/me")
async def get_me(current_user: User = Depends(get_current_user)):
    return _ok(
        UserSchema(
            id=str(current_user.id),
            email=current_user.email,
            name=current_user.name,
            drive_folder_id=current_user.drive_folder_id,
        ).model_dump()
    )
