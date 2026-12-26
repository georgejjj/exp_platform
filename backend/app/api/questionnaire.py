from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_participant, require_step
from app.database import get_db
from app.models import Experiment, Participant, Questionnaire, QuestionnaireResponse
from app.schemas.questionnaire import (
    AnswerRequest, AnswerResponse, CompleteRequest, CompleteResponse, QuestionnaireOut,
)
from app.services.fallacy_scorer import calculate_cognitive_score, determine_bias_level

router = APIRouter(prefix="/api/questionnaire", tags=["questionnaire"])
Phase = Literal["pre_test", "post_test"]


async def _questionnaire(db, participant, phase, expected_id=None):
    q = await db.scalar(select(Questionnaire).where(
        Questionnaire.experiment_id == participant.experiment_id,
        Questionnaire.phase == phase,
    ))
    if not q or (expected_id is not None and q.id != expected_id):
        raise HTTPException(404, "未找到本实验对应阶段的问卷")
    return q


def _responses(participant, q):
    return select(QuestionnaireResponse).where(
        QuestionnaireResponse.participant_id == participant.id,
        QuestionnaireResponse.questionnaire_id == q.id,
        QuestionnaireResponse.phase == q.phase,
    )


@router.get("/{phase}", response_model=QuestionnaireOut)
async def get_questionnaire(
    phase: Phase,
    participant: Participant = Depends(get_current_participant),
    db: AsyncSession = Depends(get_db),
):
    require_step(participant, phase)
    q = await _questionnaire(db, participant, phase)
    answers = (await db.scalars(_responses(participant, q))).all()
    # QuestionItem deliberately excludes answer keys and explanations.
    return QuestionnaireOut(questionnaire_id=q.id, phase=phase, questions=q.questions,
                            total=len(q.questions), answered_ids=[a.question_id for a in answers])


@router.post("/{phase}/answer", response_model=AnswerResponse)
async def submit_answer(
    phase: Phase,
    req: AnswerRequest,
    participant: Participant = Depends(get_current_participant),
    db: AsyncSession = Depends(get_db),
):
    require_step(participant, phase)
    q = await _questionnaire(db, participant, phase, req.questionnaire_id)
    item = next((i for i in q.questions if i["id"] == req.question_id), None)
    if not item:
        raise HTTPException(404, "题目不存在")
    option = next((o for o in item["options"] if o["key"] == req.selected_option), None)
    if option is None:
        raise HTTPException(400, "无效选项")
    previous = await db.scalar(_responses(participant, q).where(
        QuestionnaireResponse.question_id == req.question_id))
    if previous and previous.selected_option != req.selected_option:
        raise HTTPException(409, "该题已有答案，不能重复作答")
    correct = bool(option.get("is_correct"))
    exp = await db.get(Experiment, participant.experiment_id)
    explain = exp.config.get("show_explanations", False)
    if not previous:
        db.add(QuestionnaireResponse(participant_id=participant.id, phase=phase,
                                     is_correct=correct, **req.model_dump()))
        await db.commit()
    return AnswerResponse(is_correct=correct, show_explanation=explain,
                          explanation=item.get("explanation") if explain else None)


@router.post("/{phase}/complete", response_model=CompleteResponse)
async def complete_questionnaire(
    phase: Phase,
    req: CompleteRequest,
    participant: Participant = Depends(get_current_participant),
    db: AsyncSession = Depends(get_db),
):
    next_step = "race_car_game" if phase == "pre_test" else "analysis"
    require_step(participant, phase, next_step)
    q = await _questionnaire(db, participant, phase, req.questionnaire_id)
    answers = (await db.scalars(_responses(participant, q))).all()
    if (not answers or len(answers) != len(q.questions)
            or {a.question_id for a in answers} != {item["id"] for item in q.questions}):
        raise HTTPException(409, "请完成所有题目后再提交")
    score, correct, total = calculate_cognitive_score([{"is_correct": a.is_correct} for a in answers])
    bias_level = None
    if phase == "pre_test":
        bias_level = determine_bias_level(100 - score)
        participant.bias_level = bias_level
    participant.current_step = next_step
    await db.commit()
    return CompleteResponse(score=score, total_questions=total, correct_count=correct,
                            bias_level=bias_level, next_step=next_step)
