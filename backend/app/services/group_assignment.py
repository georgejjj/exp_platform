import random

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.participant import Participant

GROUPS = ["control", "feedback", "guidance", "feedback_guidance"]


async def assign_group(experiment_id, db: AsyncSession, method: str = "balanced_random") -> str:
    if method == "sequential":
        result = await db.execute(
            select(func.count()).where(Participant.experiment_id == experiment_id)
        )
        count = result.scalar() or 0
        return GROUPS[count % len(GROUPS)]

    # join_experiment holds the experiment lock until the new row commits.
    result = await db.execute(
        select(Participant.group, func.count())
        .where(Participant.experiment_id == experiment_id)
        .group_by(Participant.group)
    )
    counts = dict(result.all())
    least = min(counts.get(group, 0) for group in GROUPS)
    return random.choice([g for g in GROUPS if counts.get(g, 0) == least])
