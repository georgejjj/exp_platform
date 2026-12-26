from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_participant
from app.database import get_db
from app.models import GuidanceResponse, Participant, QuestionnaireResponse, TradingSession
from app.schemas.analysis import ComprehensiveAnalysis, FinalResults
from app.services.analysis_engine import build_comprehensive_analysis, build_final_results

router = APIRouter(prefix="/api/analysis", tags=["analysis"])


async def _report_inputs(participant: Participant, db: AsyncSession):
    answers = {"pre_test": [], "post_test": []}
    rows = await db.execute(
        select(QuestionnaireResponse.phase, QuestionnaireResponse.is_correct)
        .where(QuestionnaireResponse.participant_id == participant.id,
               QuestionnaireResponse.phase.in_(answers.keys()))
    )
    for phase, correct in rows:
        answers[phase].append({"is_correct": correct})

    # Settlement already stored the scores. Preserve those historical values.
    rows = await db.execute(
        select(TradingSession.id, TradingSession.round_num, TradingSession.pnl,
               TradingSession.pnl_pct, TradingSession.behavioral_fallacy_score,
               TradingSession.streak_reversal_ratio)
        .where(TradingSession.participant_id == participant.id, TradingSession.status == "completed")
        .order_by(TradingSession.completed_at.desc())
    )
    sessions = {}
    for row in rows.mappings():
        sessions.setdefault(row["round_num"], dict(row))
    if not all(answers.values()) or 1 not in sessions:
        raise HTTPException(409, "请先完成问卷与第一轮交易")
    return answers["pre_test"], answers["post_test"], sessions[1], sessions.get(2, {})


@router.get("/comprehensive", response_model=ComprehensiveAnalysis)
async def get_comprehensive_analysis(
    participant: Participant = Depends(get_current_participant),
    db: AsyncSession = Depends(get_db),
):
    inputs = await _report_inputs(participant, db)
    return build_comprehensive_analysis(*inputs, participant.group or "control")


@router.get("/final-results", response_model=FinalResults)
async def get_final_results(
    participant: Participant = Depends(get_current_participant),
    db: AsyncSession = Depends(get_db),
):
    pre, post, first, second = await _report_inputs(participant, db)
    if not second:
        raise HTTPException(409, "需要完成两轮交易才能查看最终结果")
    count = await db.scalar(select(func.count()).select_from(GuidanceResponse).where(
        GuidanceResponse.trading_session_id == second["id"],
    ))
    return build_final_results(pre, post, first, second, count, participant.group or "control")
