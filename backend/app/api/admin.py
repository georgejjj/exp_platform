from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_researcher
from app.database import get_db
from app.models.experiment import Experiment
from app.models.participant import Participant
from app.models.researcher import Researcher
from app.schemas.admin import (
    ExperimentCreate,
    ExperimentOut,
    ExperimentStats,
    ExperimentUpdate,
    ParticipantSummary,
)
from app.services.data_exporter import export_csv
from app.services.experiment_template import (
    initialize_experiment, replace_prices, validate_materials, validated_config,
)

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/experiments", response_model=list[ExperimentOut])
async def list_experiments(
    researcher: Researcher = Depends(get_current_researcher),
    db: AsyncSession = Depends(get_db),
):
    counts = (select(Participant.experiment_id, func.count().label("count"))
              .group_by(Participant.experiment_id).subquery())
    result = await db.execute(
        select(Experiment, func.coalesce(counts.c.count, 0))
        .outerjoin(counts, Experiment.id == counts.c.experiment_id)
        .order_by(Experiment.created_at.desc())
    )
    out = []
    for exp, count in result:
        out.append(ExperimentOut(
            id=str(exp.id),
            name=exp.name,
            code=exp.code,
            description=exp.description,
            status=exp.status,
            config=exp.config,
            participant_count=count,
            created_at=exp.created_at.isoformat(),
        ))
    return out


@router.post("/experiments", response_model=ExperimentOut)
async def create_experiment(
    req: ExperimentCreate,
    researcher: Researcher = Depends(get_current_researcher),
    db: AsyncSession = Depends(get_db),
):
    existing = await db.execute(
        select(Experiment).where(Experiment.code == req.code)
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="实验代码已存在")

    experiment = Experiment(name=req.name, code=req.code, description=req.description,
                            config=validated_config(req.config))
    await initialize_experiment(db, experiment)
    await db.commit()

    return ExperimentOut(
        id=str(experiment.id),
        name=experiment.name,
        code=experiment.code,
        description=experiment.description,
        status=experiment.status,
        config=experiment.config,
        participant_count=0,
        created_at=experiment.created_at.isoformat(),
    )


@router.put("/experiments/{experiment_id}", response_model=ExperimentOut)
async def update_experiment(
    experiment_id: str,
    req: ExperimentUpdate,
    researcher: Researcher = Depends(get_current_researcher),
    db: AsyncSession = Depends(get_db),
):
    experiment = await db.get(Experiment, experiment_id, with_for_update=True)
    if not experiment:
        raise HTTPException(status_code=404, detail="实验不存在")

    if req.name is not None:
        experiment.name = req.name
    if req.description is not None:
        experiment.description = req.description
    count = await db.scalar(select(func.count()).where(Participant.experiment_id == experiment.id))
    if req.config is not None:
        if count or experiment.status != "draft":
            raise HTTPException(409, "仅可修改尚未采集数据的草稿配置")
        experiment.config = validated_config({**experiment.config, **req.config})
        await replace_prices(db, experiment)
    if req.status is not None:
        if req.status == "active":
            await validate_materials(db, experiment)
        experiment.status = req.status
    await db.commit()

    return ExperimentOut(
        id=str(experiment.id),
        name=experiment.name,
        code=experiment.code,
        description=experiment.description,
        status=experiment.status,
        config=experiment.config,
        participant_count=count,
        created_at=experiment.created_at.isoformat(),
    )


@router.get("/experiments/{experiment_id}/stats", response_model=ExperimentStats)
async def get_experiment_stats(
    experiment_id: str,
    researcher: Researcher = Depends(get_current_researcher),
    db: AsyncSession = Depends(get_db),
):
    rows = await db.execute(
        select(Participant.group, Participant.current_step, func.count())
        .where(Participant.experiment_id == experiment_id)
        .group_by(Participant.group, Participant.current_step)
    )
    group_dist: dict[str, int] = {}
    step_dist: dict[str, int] = {}
    for group, step, count in rows:
        key = group or "unassigned"
        group_dist[key] = group_dist.get(key, 0) + count
        step_dist[step] = step_dist.get(step, 0) + count
    total = sum(step_dist.values())
    completed = step_dist.get("completed", 0) + step_dist.get("final_results", 0)
    in_progress = total - completed - step_dist.get("joined", 0)
    return ExperimentStats(
        total_participants=total,
        completed=completed,
        in_progress=in_progress,
        group_distribution=group_dist,
        step_distribution=step_dist,
    )


@router.get(
    "/experiments/{experiment_id}/participants",
    response_model=list[ParticipantSummary],
)
async def list_participants(
    experiment_id: str,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    researcher: Researcher = Depends(get_current_researcher),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Participant.id, Participant.nickname, Participant.group,
               Participant.current_step, Participant.bias_level, Participant.created_at)
        .where(Participant.experiment_id == experiment_id)
        .order_by(Participant.created_at.desc(), Participant.id.desc()).limit(limit).offset(offset)
    )
    return [
        ParticipantSummary(
            id=str(p.id),
            nickname=p.nickname,
            group=p.group,
            current_step=p.current_step,
            bias_level=p.bias_level,
            created_at=p.created_at.isoformat(),
        )
        for p in result
    ]


@router.get("/experiments/{experiment_id}/export/{data_type}")
async def export_data(
    experiment_id: str,
    data_type: str,
    researcher: Researcher = Depends(get_current_researcher),
    db: AsyncSession = Depends(get_db),
):
    if data_type not in {"trades", "questionnaires", "events"}:
        raise HTTPException(400, "无效的导出类型")
    filename = f"{data_type}.csv"
    return StreamingResponse(
        export_csv(data_type, experiment_id, db),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )
