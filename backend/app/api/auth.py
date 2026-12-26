from uuid import uuid4
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_participant
from app.database import begin_write, get_db
from app.models.experiment import Experiment
from app.models.participant import Participant
from app.models.researcher import Researcher
from app.schemas.auth import (
    AdminLoginRequest,
    AdminLoginResponse,
    JoinRequest,
    JoinResponse,
)
from app.services.group_assignment import assign_group
from app.utils.security import create_access_token, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/join", response_model=JoinResponse)
async def join_experiment(req: JoinRequest, db: AsyncSession = Depends(get_db)):
    await begin_write(db)
    result = await db.execute(
        select(Experiment).where(
            Experiment.code == req.experiment_code,
            Experiment.status == "active",
        ).with_for_update()
    )
    experiment = result.scalar_one_or_none()
    if not experiment:
        raise HTTPException(status_code=404, detail="实验代码无效或实验未激活")

    method = experiment.config.get("group_assignment", "balanced_random")
    group = await assign_group(experiment.id, db, method)

    participant_id = str(uuid4())
    token = create_access_token({"sub": participant_id, "type": "participant"})
    participant = Participant(
        id=participant_id,
        experiment_id=experiment.id,
        session_token=token,
        group=group,
        nickname=req.nickname,
        current_step="joined",
    )
    db.add(participant)
    await db.commit()

    return JoinResponse(
        token=token,
        participant_id=str(participant.id),
        experiment_id=str(experiment.id),
        group=group,
        current_step="joined",
    )


@router.post("/admin/login", response_model=AdminLoginResponse)
async def admin_login(req: AdminLoginRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Researcher).where(Researcher.username == req.username)
    )
    researcher = result.scalar_one_or_none()
    if not researcher or not verify_password(req.password, researcher.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
        )

    token = create_access_token(
        {"sub": str(researcher.id), "type": "researcher"},
        expires_minutes=480,
    )
    return AdminLoginResponse(
        token=token,
        username=researcher.username,
        display_name=researcher.display_name,
    )

@router.get("/me")
async def current_progress(participant: Participant = Depends(get_current_participant)):
    return {
        "participant_id": participant.id,
        "experiment_id": participant.experiment_id,
        "group": participant.group,
        "current_step": participant.current_step,
    }
