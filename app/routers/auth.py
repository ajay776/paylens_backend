from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update
from app.core.database import get_db
from app.core.config import settings
from app.core.ratelimit import limiter
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_refresh_token,
)
from app.core.deps import get_current_user
from app.models.user import User
from app.models.refresh_token import RefreshToken
from app.schemas.auth import GoogleAuthRequest, AuthResponse, RefreshRequest, TokenPair, UserSchema
from app.services.google_auth import verify_google_id_token

router = APIRouter(prefix="/auth", tags=["auth"])


def _ok(data, message="OK"):
    return {"success": True, "data": data, "message": message}


async def _issue_token_pair(user: User, db: AsyncSession) -> tuple[str, str]:
    """Create an access token and a persisted (hashed) refresh token for a user."""
    access = create_access_token(str(user.id))
    refresh = generate_refresh_token()
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_refresh_token(refresh),
            expires_at=datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_expire_days),
        )
    )
    await db.flush()
    return access, refresh


@router.post("/google")
@limiter.limit("10/minute")
async def google_login(request: Request, payload: GoogleAuthRequest, db: AsyncSession = Depends(get_db)):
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

    access, refresh = await _issue_token_pair(user, db)
    return _ok(
        AuthResponse(
            access_token=access,
            refresh_token=refresh,
            user=UserSchema(
                id=str(user.id),
                email=user.email,
                name=user.name,
                drive_folder_id=user.drive_folder_id,
            ),
        ).model_dump(),
        "Login successful",
    )


@router.post("/refresh")
@limiter.limit("10/minute")
async def refresh_tokens(request: Request, payload: RefreshRequest, db: AsyncSession = Depends(get_db)):
    token_hash = hash_refresh_token(payload.refresh_token)
    result = await db.execute(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
    stored = result.scalar_one_or_none()

    if not stored:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")

    now = datetime.now(timezone.utc)

    # Reuse of an already-revoked token signals theft — revoke the whole family
    if stored.revoked_at is not None:
        await db.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == stored.user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token already used")

    if stored.expires_at <= now:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token expired")

    user = await db.get(User, stored.user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")

    # Rotate: revoke the presented token and issue a fresh pair
    stored.revoked_at = now
    access, refresh = await _issue_token_pair(user, db)
    return _ok(
        TokenPair(access_token=access, refresh_token=refresh).model_dump(),
        "Token refreshed",
    )


@router.post("/logout")
async def logout(
    payload: RefreshRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    token_hash = hash_refresh_token(payload.refresh_token)
    await db.execute(
        update(RefreshToken)
        .where(
            RefreshToken.token_hash == token_hash,
            RefreshToken.user_id == current_user.id,
            RefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=datetime.now(timezone.utc))
    )
    return _ok(None, "Logged out")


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
