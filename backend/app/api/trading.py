from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_participant, require_step
from app.database import get_db
from app.models.experiment import Experiment, PriceSequence
from app.models.guidance import GuidanceResponse
from app.models.participant import Participant
from app.models.trading import PortfolioSnapshot, TradeAction, TradingSession
from app.schemas.trading import (
    GuidanceSubmitRequest,
    GuidanceSubmitResponse,
    HoldingInfo,
    SettlementResponse,
    SessionRequest,
    StockPrice,
    TradeActionRequest,
    TradeActionResponse,
    TradingStartRequest,
    TradingState,
)
from app.services.fallacy_scorer import calculate_behavioral_score
from app.services.trading_engine import (
    calculate_streak,
    execute_trade,
    is_streak_reversal_bet,
    validate_trade,
)

router = APIRouter(prefix="/api/trading", tags=["trading"])


async def _get_prices(
    experiment_id: str, round_num: int, through: int, db: AsyncSession
) -> list[dict]:
    result = await db.execute(
        select(PriceSequence.stock_symbol, PriceSequence.period, PriceSequence.price, PriceSequence.direction)
        .where(
            PriceSequence.experiment_id == experiment_id,
            PriceSequence.round_num == round_num,
            PriceSequence.period <= through,
        )
        .order_by(PriceSequence.stock_symbol, PriceSequence.period)
    )
    return [
        {
            "stock_symbol": p.stock_symbol,
            "period": p.period,
            "price": p.price,
            "direction": p.direction,
        }
        for p in result
    ]


async def _snapshot(session, db):
    snapshot = await db.scalar(select(PortfolioSnapshot).where(
        PortfolioSnapshot.trading_session_id == session.id,
        PortfolioSnapshot.period == session.current_period,
    ))
    if not snapshot:
        raise HTTPException(409, "缺少当前期资产快照")
    return snapshot


def _guided(session, participant):
    return (session.round_num == 2 and participant.group in ("guidance", "feedback_guidance")
            and session.observation_periods <= session.current_period < session.total_periods)


async def _guidance(session, db):
    return await db.scalar(select(GuidanceResponse).where(
        GuidanceResponse.trading_session_id == session.id,
        GuidanceResponse.period == session.current_period,
    ))


async def _active_session(participant, db, req=None):
    require_step(participant, "phase1_trading", "phase2_trading")
    rnd = 2 if participant.current_step == "phase2_trading" else 1
    row = (await db.execute(select(TradingSession, PortfolioSnapshot).join(
        PortfolioSnapshot,
        (PortfolioSnapshot.trading_session_id == TradingSession.id)
        & (PortfolioSnapshot.period == TradingSession.current_period),
    ).where(
        TradingSession.participant_id == participant.id,
        TradingSession.round_num == rnd,
        TradingSession.status == "active",
    ).order_by(TradingSession.created_at.desc()).limit(1))).first()
    if not row:
        raise HTTPException(404, "没有进行中的交易或快照")
    session, snapshot = row
    if req and (session.id != req.session_id or session.current_period != req.period
                or session.current_period >= session.total_periods):
        raise HTTPException(409, "交易期数已变化，请刷新进度")
    return session, snapshot


async def _load_state(session, snapshot, participant, db):
    prices = await _get_prices(participant.experiment_id, session.round_num, session.current_period, db)
    required = _guided(session, participant) and await _guidance(session, db) is None
    return _build_trading_state(session, prices, snapshot, required)


@router.post("/start", response_model=TradingState)
async def start_trading(
    req: TradingStartRequest,
    participant: Participant = Depends(get_current_participant),
    db: AsyncSession = Depends(get_db),
):
    if req.round_num == 1:
        require_step(participant, "personality_feedback", "phase1_trading")
    else:
        require_step(participant, "phase2_trading")
    experiment = await db.get(Experiment, participant.experiment_id)
    if not experiment:
        raise HTTPException(status_code=404, detail="实验不存在")

    config = experiment.config
    total_periods = config.get("total_periods", 20) + config.get("observation_periods", 2)
    initial_cash = config.get("initial_cash", 100000)

    # First check for an active session to resume
    active_result = await db.execute(
        select(TradingSession).where(
            TradingSession.participant_id == participant.id,
            TradingSession.round_num == req.round_num,
            TradingSession.status == "active",
        ).order_by(TradingSession.created_at.desc()).limit(1)
    )
    session = active_result.scalar_one_or_none()

    if session:
        snapshot = await _snapshot(session, db)
    else:
        session = TradingSession(
            participant_id=participant.id,
            round_num=req.round_num,
            total_periods=total_periods,
            observation_periods=config.get("observation_periods", 2),
            initial_cash=initial_cash,
            current_period=0,
        )
        db.add(session)
        await db.flush()

        snapshot = PortfolioSnapshot(
            trading_session_id=session.id,
            period=0,
            cash=initial_cash,
            holdings={},
            total_value=initial_cash,
        )
        db.add(snapshot)

        step = "phase1_trading" if req.round_num == 1 else "phase2_trading"
        participant.current_step = step
        await db.commit()

    return await _load_state(session, snapshot, participant, db)


@router.get("/state", response_model=TradingState)
async def get_trading_state(
    participant: Participant = Depends(get_current_participant),
    db: AsyncSession = Depends(get_db),
):
    session, snapshot = await _active_session(participant, db)
    return await _load_state(session, snapshot, participant, db)


@router.post("/action", response_model=TradeActionResponse)
async def submit_trade_action(
    req: TradeActionRequest,
    participant: Participant = Depends(get_current_participant),
    db: AsyncSession = Depends(get_db),
):
    session, snapshot = await _active_session(participant, db, req)
    round_num = session.round_num
    if _guided(session, participant):
        prediction = await _guidance(session, db)
        if not prediction or prediction.stock_symbol != req.stock_symbol:
            raise HTTPException(409, "请先完成本期预测")

    if session.current_period < session.observation_periods and req.action != "hold":
        raise HTTPException(status_code=400, detail="观察期内只能观望")

    cash = snapshot.cash
    holdings = dict(snapshot.holdings) if snapshot.holdings else {}

    prices = await _get_prices(participant.experiment_id, round_num, session.current_period + 1, db)
    current_prices = {
        p["stock_symbol"]: p for p in prices if p["period"] == session.current_period
    }

    price_info = current_prices.get(req.stock_symbol)
    if not price_info:
        raise HTTPException(status_code=400, detail="股票代码无效")

    price = price_info["price"]

    valid, msg = validate_trade(
        req.action, req.quantity, price, cash, holdings, req.stock_symbol
    )
    if not valid:
        raise HTTPException(status_code=400, detail=msg)

    streak_len, streak_dir = calculate_streak(
        [p for p in prices if p["period"] <= session.current_period],
        req.stock_symbol,
    )
    reversal_bet = is_streak_reversal_bet(req.action, req.quantity, streak_dir)

    new_cash, new_holdings = execute_trade(
        req.action, req.quantity, price, cash, holdings, req.stock_symbol
    )

    trade = TradeAction(
        trading_session_id=session.id,
        period=session.current_period,
        stock_symbol=req.stock_symbol,
        action=req.action,
        quantity=req.quantity,
        price=price,
        total_amount=round(req.quantity * price, 2),
        streak_length=streak_len,
        streak_direction=streak_dir,
        is_streak_reversal_bet=reversal_bet,
    )
    # The participant lock serializes writes. Also guard the period in SQL so
    # a stale client can never apply its decision to the following period.
    advanced = await db.execute(
        update(TradingSession).where(
            TradingSession.id == req.session_id, TradingSession.current_period == req.period,
            TradingSession.status == "active",
        ).values(current_period=req.period + 1).execution_options(synchronize_session="evaluate")
    )
    if advanced.rowcount != 1:
        raise HTTPException(409, "本期已提交")
    db.add(trade)
    is_last = session.current_period >= session.total_periods

    # Calculate total value at new period
    next_prices = {
        p["stock_symbol"]: p for p in prices if p["period"] == session.current_period
    }
    if current_prices.keys() != next_prices.keys():
        raise HTTPException(409, "下一期价格不完整")
    total_value = new_cash
    for sym, h in new_holdings.items():
        total_value += h["quantity"] * next_prices[sym]["price"]

    new_snapshot = PortfolioSnapshot(
        trading_session_id=session.id,
        period=session.current_period,
        cash=new_cash,
        holdings=new_holdings,
        total_value=round(total_value, 2),
    )
    db.add(new_snapshot)
    state = _build_trading_state(session, prices, new_snapshot, _guided(session, participant))
    await db.commit()

    return TradeActionResponse(
        state=state,
        success=True,
        message="交易成功" if req.action != "hold" else "已观望",
        new_cash=new_cash,
        period_advanced=True,
        new_period=session.current_period,
        is_last_period=is_last,
    )


@router.post("/guidance-response", response_model=GuidanceSubmitResponse)
async def submit_guidance_response(
    req: GuidanceSubmitRequest,
    participant: Participant = Depends(get_current_participant),
    db: AsyncSession = Depends(get_db),
):
    session, _ = await _active_session(participant, db, req)
    if not _guided(session, participant):
        raise HTTPException(409, "本期无需引导预测")
    if await _guidance(session, db):
        raise HTTPException(409, "本期已完成预测，请刷新进度")

    experiment = await db.get(Experiment, participant.experiment_id)
    assets = experiment.config.get("assets", [])
    asset = next((a for a in assets if a["symbol"] == req.stock_symbol), None)
    if not asset:
        raise HTTPException(400, "股票代码无效")
    actual_prob = asset.get("up_prob", 0.5)

    prices = await _get_prices(participant.experiment_id, 2, session.current_period, db)
    streak_len, streak_dir = calculate_streak(
        [p for p in prices if p["period"] <= session.current_period],
        req.stock_symbol,
    )

    shows_bias = False
    bias_type = None
    bias_message = None

    if streak_len >= 2:
        if streak_dir == "up" and req.predicted_up_prob < actual_prob - 0.15:
            shows_bias = True
            bias_type = "gambler_fallacy"
            bias_message = (
                f"提示：该股票连续上涨{streak_len}期，但每期上涨概率仍为"
                f"{actual_prob * 100:.0f}%，不会因为之前的走势而改变。"
            )
        elif streak_dir == "down" and req.predicted_up_prob > actual_prob + 0.15:
            shows_bias = True
            bias_type = "gambler_fallacy"
            bias_message = (
                f"提示：该股票连续下跌{streak_len}期，但每期上涨概率仍为"
                f"{actual_prob * 100:.0f}%，不会因为之前的走势而改变。"
            )

    guidance = GuidanceResponse(
        participant_id=participant.id,
        trading_session_id=session.id,
        period=session.current_period,
        stock_symbol=req.stock_symbol,
        predicted_up_prob=req.predicted_up_prob,
        actual_up_prob=actual_prob,
        shows_bias=shows_bias,
        bias_type=bias_type,
        streak_length=streak_len,
        streak_direction=streak_dir,
        response_time_ms=req.response_time_ms,
    )
    db.add(guidance)
    await db.commit()

    return GuidanceSubmitResponse(
        actual_up_prob=actual_prob,
        shows_bias=shows_bias,
        bias_message=bias_message,
    )


async def _settlement(
    session: TradingSession, db: AsyncSession, count: int | None = None,
) -> SettlementResponse:
    if count is None:
        count = await db.scalar(select(func.count()).select_from(TradeAction).where(
            TradeAction.trading_session_id == session.id, TradeAction.action != "hold",
        ))
    return SettlementResponse(
        round_num=session.round_num, initial_cash=session.initial_cash,
        final_cash=session.final_cash, final_portfolio_value=session.final_portfolio_value,
        pnl=session.pnl, pnl_pct=session.pnl_pct, total_trades=count,
        behavioral_fallacy_score=session.behavioral_fallacy_score,
        streak_reversal_ratio=session.streak_reversal_ratio,
        next_step="post_test" if session.round_num == 1 else "final_results",
    )


@router.get("/settlement/{round_num}", response_model=SettlementResponse)
async def get_settlement(
    round_num: int,
    participant: Participant = Depends(get_current_participant),
    db: AsyncSession = Depends(get_db),
):
    session = await db.scalar(select(TradingSession).where(
        TradingSession.participant_id == participant.id,
        TradingSession.round_num == round_num,
        TradingSession.status == "completed",
    ).order_by(TradingSession.completed_at.desc()).limit(1))
    if not session:
        raise HTTPException(404, "尚未结算")
    return await _settlement(session, db)


@router.post("/complete", response_model=SettlementResponse)
async def complete_trading(
    req: SessionRequest,
    participant: Participant = Depends(get_current_participant),
    db: AsyncSession = Depends(get_db),
):
    session = await db.get(TradingSession, req.session_id)
    if not session or session.participant_id != participant.id:
        raise HTTPException(404, "未找到交易")
    if session.status == "completed":
        return await _settlement(session, db)
    require_step(participant, f"phase{session.round_num}_trading")
    if session.status != "active" or session.current_period != session.total_periods:
        raise HTTPException(409, "请完成全部交易期后再结算")

    snapshot = await _snapshot(session, db)
    trades = (await db.execute(select(
        TradeAction.action, TradeAction.streak_length, TradeAction.is_streak_reversal_bet
    ).where(TradeAction.trading_session_id == session.id))).mappings().all()
    if len(trades) != session.total_periods:
        raise HTTPException(409, "交易记录与期数不一致")
    score, ratio = calculate_behavioral_score(trades)

    # The final decision carries the return from T-1 to T, like every other decision.
    session.status = "completed"
    session.final_cash = session.final_portfolio_value = snapshot.total_value
    session.pnl = round(snapshot.total_value - session.initial_cash, 2)
    session.pnl_pct = round(session.pnl / session.initial_cash * 100, 2)
    session.behavioral_fallacy_score = score
    session.streak_reversal_ratio = ratio
    session.completed_at = datetime.now(timezone.utc)
    participant.current_step = "post_test" if session.round_num == 1 else "completed"
    response = await _settlement(session, db, sum(t["action"] != "hold" for t in trades))
    await db.commit()
    return response


def _build_trading_state(
    session: TradingSession,
    prices: list[dict],
    snapshot: PortfolioSnapshot,
    guidance_required: bool,
) -> TradingState:
    history = [[] for _ in range(session.current_period + 1)]
    for p in prices:
        if p["period"] <= session.current_period:
            history[p["period"]].append(StockPrice(
                symbol=p["stock_symbol"], price=p["price"], direction=p["direction"],
            ))
    stock_prices = history[-1]
    current_prices = {stock.symbol: stock.price for stock in stock_prices}
    holdings_list = []
    for sym, h in (snapshot.holdings or {}).items():
        current_price = current_prices[sym]
        qty = h["quantity"]
        mv = round(qty * current_price, 2)
        cost_basis = round(qty * h["avg_cost"], 2)
        pnl_val = round(mv - cost_basis, 2)
        pnl_pct_val = round(pnl_val / cost_basis * 100, 2) if cost_basis > 0 else 0
        holdings_list.append(HoldingInfo(
            symbol=sym,
            quantity=qty,
            avg_cost=h["avg_cost"],
            current_price=current_price,
            market_value=mv,
            pnl=pnl_val,
            pnl_pct=pnl_pct_val,
        ))

    total_value = snapshot.total_value
    initial = session.initial_cash
    pnl = round(total_value - initial, 2)
    pnl_pct = round(pnl / initial * 100, 2) if initial > 0 else 0

    return TradingState(
        guidance_required=guidance_required,
        session_id=str(session.id),
        round_num=session.round_num,
        current_period=session.current_period,
        total_periods=session.total_periods,
        observation_periods=session.observation_periods,
        is_observation=session.current_period < session.observation_periods,
        status=session.status,
        cash=snapshot.cash,
        holdings=holdings_list,
        total_value=total_value,
        prices=stock_prices,
        price_history=history,
        pnl=pnl,
        pnl_pct=pnl_pct,
    )
