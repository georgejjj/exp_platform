from typing import Literal

from pydantic import BaseModel, Field


class StockPrice(BaseModel):
    symbol: str
    price: float
    direction: str | None = None  # "up" or "down"
    change_pct: float | None = None


class HoldingInfo(BaseModel):
    symbol: str
    quantity: int
    avg_cost: float
    current_price: float
    market_value: float
    pnl: float
    pnl_pct: float


class TradingStartRequest(BaseModel):
    round_num: Literal[1, 2]


class TradingState(BaseModel):
    session_id: str
    round_num: int
    current_period: int
    total_periods: int
    observation_periods: int
    is_observation: bool
    guidance_required: bool
    status: str
    cash: float
    holdings: list[HoldingInfo]
    total_value: float
    prices: list[StockPrice]
    price_history: list[list[StockPrice]]  # past periods' prices
    pnl: float
    pnl_pct: float


class SessionRequest(BaseModel):
    session_id: str


class PeriodRequest(SessionRequest):
    period: int = Field(ge=0)
    stock_symbol: str


class TradeActionRequest(PeriodRequest):
    action: Literal["buy", "sell", "hold"]
    quantity: int = Field(default=0, ge=0)


class TradeActionResponse(BaseModel):
    success: bool
    message: str
    new_cash: float
    period_advanced: bool
    new_period: int
    is_last_period: bool
    state: TradingState


class GuidanceSubmitRequest(PeriodRequest):
    predicted_up_prob: float = Field(ge=0, le=1)
    response_time_ms: int | None = None


class GuidanceSubmitResponse(BaseModel):
    actual_up_prob: float
    shows_bias: bool
    bias_message: str | None = None


class SettlementResponse(BaseModel):
    round_num: int
    initial_cash: float
    final_cash: float
    final_portfolio_value: float
    pnl: float
    pnl_pct: float
    total_trades: int
    behavioral_fallacy_score: float | None
    streak_reversal_ratio: float | None
    next_step: str
