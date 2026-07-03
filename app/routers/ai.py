from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.ratelimit import limiter
from app.models.user import User
from app.schemas.ai import AiChatRequest
from app.services.ai_chat import handle_chat

router = APIRouter(prefix="/ai", tags=["ai"])


def _ok(data, message="OK"):
    return {"success": True, "data": data, "message": message}


@router.post("/chat")
@limiter.limit("10/minute")
async def chat(
    request: Request,
    payload: AiChatRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    response = await handle_chat(payload, db, current_user)
    return _ok(response.model_dump())
