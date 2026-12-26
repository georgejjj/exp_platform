import { useState, useEffect, useCallback } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import {
  startTrading,
  getSettlement,
  submitTradeAction,
  submitGuidanceResponse,
  completeTrading,
} from '../../api';
import { useAuth } from '../../context/AuthContext';
import { useExperiment } from '../../context/ExperimentContext';
import { useEventLogger } from '../../hooks/useEventLogger';
import type { SettlementData, TradingState } from '../../types';
import SingleStockView from '../../components/trading/SingleStockView';
import GuidancePopup from '../../components/trading/GuidancePopup';
import AlertBanner from '../../components/shared/AlertBanner';

export default function TradingPage() {
  const { roundNum } = useParams<{ roundNum: string }>();
  const round = Number(roundNum) || 1;
  const navigate = useNavigate();
  const { setStep } = useAuth();
  const { setRound1Settlement, setRound2Settlement } = useExperiment();
  const { log } = useEventLogger();

  const [state, setState] = useState<TradingState | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const showSettlement = useCallback((result: SettlementData) => {
    if (round === 1) {
      setRound1Settlement(result);
      setStep('post_test');
    } else {
      setRound2Settlement(result);
      setStep('completed');
    }
    navigate(`/settlement/${round}`, { replace: true });
  }, [navigate, round, setStep, setRound1Settlement, setRound2Settlement]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setState(null);
    setError('');
    (async () => {
      try {
        const { data } = await startTrading(round);
        if (cancelled) return;
        setState(data);
        log('trading_start', `trading_round${round}`);
      } catch {
        // A lost settlement response can leave a completed session on this URL.
        try {
          const { data } = await getSettlement(round);
          if (!cancelled) showSettlement(data);
        } catch {
          if (!cancelled) setError('无法加载交易数据，请返回首页继续实验。');
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [round, log, showSettlement]);

  const finishedId = state && state.current_period >= state.total_periods ? state.session_id : null;
  useEffect(() => {
    if (!finishedId) return;
    let cancelled = false;
    completeTrading(finishedId).then(({ data }) => {
      if (!cancelled) showSettlement(data);
    }).catch(() => {
      if (!cancelled) setError('结算失败，交易记录已保存。');
    });
    return () => { cancelled = true; };
  }, [finishedId, showSettlement]);

  const handleTrade = async (symbol: string, action: string, quantity: number) => {
    if (!state || finishedId) return;
    setError('');
    try {
      const { data } = await submitTradeAction(state.session_id, state.current_period, symbol, action, quantity);
      log('trade_action', `trading_round${round}`, { symbol, action, quantity, period: state.current_period });
      setState(data.state);
    } catch (err: any) {
      const detail = err.response?.data?.detail;
      setError(typeof detail === 'string' ? detail : '未能确认交易，请刷新页面恢复进度。');
    }
  };

  const handleGuidanceSubmit = async (predictedProb: number) => {
    if (!state) throw new Error('没有交易数据');
    const { data } = await submitGuidanceResponse(
      state.session_id, state.current_period, state.prices[0].symbol, predictedProb
    );
    return data;
  };

  const handleGuidanceClose = () => {
    setState(current => current && { ...current, guidance_required: false });
  };

  if (finishedId) return (
    <div className="min-h-screen grid place-content-center gap-4">
      <p>{error || '正在结算…'}</p>
      {error && <button className="btn-primary" onClick={() => window.location.reload()}>恢复结算</button>}
    </div>
  );

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-ink-50">
        <div className="text-ink-400">加载交易数据...</div>
      </div>
    );
  }

  if (!state) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-ink-50 px-4">
        <div>
          <AlertBanner type="error" message={error || '交易数据加载失败'} />
          <button className="btn-primary mt-3" onClick={() => navigate('/')}>返回首页</button>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-ink-50">
      <div className="bg-ink-900 px-4 py-3 flex justify-between items-center">
        <h1 className="font-serif font-bold text-white">
          第{round === 1 ? '一' : '二'}轮交易
        </h1>
        <div className="font-mono text-sm text-amber-500">
          {state.current_period}/{state.total_periods}
        </div>
      </div>

      <div className="max-w-lg mx-auto px-4 py-4">
        {error && (
          <div className="mb-4">
            <AlertBanner type="error" message={error} onClose={() => setError('')} />
          </div>
        )}

        <SingleStockView
          state={state}
          onTrade={handleTrade}
          disabled={state.guidance_required}
        />
      </div>

      {state.guidance_required && state.prices[0] && (
        <GuidancePopup
          stockSymbol={state.prices[0].symbol}
          onSubmit={handleGuidanceSubmit}
          onClose={handleGuidanceClose}
        />
      )}
    </div>
  );
}
