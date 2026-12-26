from fastapi import Request, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import begin_write, get_db
from app.models.participant import Participant
from app.models.researcher import Researcher
from app.utils.security import decode_token

bearer_scheme = HTTPBearer()


async def get_current_participant(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> Participant:
    payload = decode_token(credentials.credentials)
    if not payload or payload.get("type") != "participant":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    participant_id = payload.get("sub")
    stmt = select(Participant).where(Participant.id == participant_id)
    if request.method == "POST":
        await begin_write(db)
        stmt = stmt.with_for_update()
    result = await db.execute(stmt)
    participant = result.scalar_one_or_none()
    if not participant:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Participant not found")
    return participant


async def get_current_researcher(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> Researcher:
    payload = decode_token(credentials.credentials)
    if not payload or payload.get("type") != "researcher":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    if request.method in {"POST", "PUT"}:
        await begin_write(db)
    researcher_id = payload.get("sub")
    result = await db.execute(
        select(Researcher).where(Researcher.id == researcher_id)
    )
    researcher = result.scalar_one_or_none()
    if not researcher:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Researcher not found")
    return researcher

def require_step(participant: Participant, *steps: str) -> None:
    if participant.current_step not in steps:
        raise HTTPException(409, "实验进度已变化，请返回首页继续实验")
