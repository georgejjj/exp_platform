"""Project CSV columns in SQL and bound the encoder's memory to one batch."""
import csv
import io
from collections.abc import AsyncIterator
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import EventLog, Participant, QuestionnaireResponse, TradeAction, TradingSession


def _statement(kind: str):
    p = Participant
    if kind == "trades":
        s, t = TradingSession, TradeAction
        return (
            ["participant_id", "nickname", "group", "round", "period", "stock", "action",
             "quantity", "price", "total_amount", "streak_length", "streak_direction",
             "is_reversal_bet", "timestamp"],
            select(p.id, p.nickname, p.group, s.round_num, t.period, t.stock_symbol, t.action,
                   t.quantity, t.price, t.total_amount, t.streak_length, t.streak_direction,
                   t.is_streak_reversal_bet, t.created_at)
            .select_from(p).join(s, s.participant_id == p.id).join(t, t.trading_session_id == s.id)
            .order_by(p.id, s.round_num, s.id, t.period),
        )
    if kind == "questionnaires":
        q = QuestionnaireResponse
        return (
            ["participant_id", "nickname", "group", "phase", "question_id", "selected_option",
             "is_correct", "response_time_ms", "timestamp"],
            select(p.id, p.nickname, p.group, q.phase, q.question_id,
                   q.selected_option, q.is_correct, q.response_time_ms, q.created_at)
            .join(q, q.participant_id == p.id).order_by(p.id, q.phase, q.question_id),
        )
    if kind == "events":
        e = EventLog
        return (
            ["participant_id", "nickname", "event_type", "page", "data",
             "client_timestamp", "server_timestamp"],
            select(p.id, p.nickname, e.event_type, e.page, e.data, e.client_timestamp, e.created_at)
            .join(e, e.participant_id == p.id).order_by(p.id, e.created_at, e.id),
        )
    raise ValueError(kind)


async def export_csv(kind: str, experiment_id: str, db: AsyncSession) -> AsyncIterator[bytes]:
    header, query = _statement(kind)
    query = query.where(Participant.experiment_id == experiment_id).execution_options(yield_per=1000)
    result = await db.stream(query)
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow(header)
    try:
        async for rows in result.partitions(1000):
            for row in rows:
                writer.writerow(value.isoformat() if isinstance(value, datetime)
                                else "" if value == {} else value for value in row)
            yield buf.getvalue().encode()
            buf.seek(0)
            buf.truncate()
        if buf.tell():
            yield buf.getvalue().encode()
    finally:
        await result.close()
