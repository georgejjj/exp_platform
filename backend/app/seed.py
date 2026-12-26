"""Seed the demo without replacing existing experiments."""
import asyncio

from sqlalchemy import select

from app.database import Base, async_session, engine
from app.models import Experiment, Researcher
from app.services.experiment_template import initialize_experiment, validated_config
from app.utils.security import hash_password


async def seed():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with async_session() as db:
        # Check if admin exists
        result = await db.execute(select(Researcher).where(Researcher.username == "admin"))
        if not result.scalar_one_or_none():
            admin = Researcher(
                username="admin",
                hashed_password=hash_password("admin123"),
                display_name="管理员",
                role="admin",
            )
            db.add(admin)

        # Check if demo experiment exists
        result = await db.execute(select(Experiment).where(Experiment.code == "DEMO2026"))
        if not result.scalar_one_or_none():
            await initialize_experiment(db, Experiment(
                name="演示实验", code="DEMO2026", description="演示用行为金融实验",
                status="active", config=validated_config({}),
            ))

        await db.commit()
        print("Seed completed: admin (admin/admin123), demo experiment (DEMO2026)")


if __name__ == "__main__":
    asyncio.run(seed())
