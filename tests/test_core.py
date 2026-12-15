"""核心函数单元测试

运行方式（在项目根目录）：
    python -m pytest tests/ -v
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import math
import numpy as np
import pandas as pd
import pytest

from backtest_v2 import (
    calc_metrics,
    apply_vol_target,
    apply_drawdown_cb,
    _comp_scores,
)
from config_v2 import (
    CASH_COL,
    VOL_SCALE_MAX,
    DD_THRESHOLD, DD_RECOVERY,
    RANK_W_SHARPE, RANK_W_ANNUAL, RANK_W_DRAWDOWN,
)


# ── calc_metrics ─────────────────────────────────────────────────────────────

class TestCalcMetrics:

    def test_empty_series_all_nan(self):
        m = calc_metrics(pd.Series([], dtype=float), rf_daily=0.0)
        assert all(math.isnan(v) for v in m.values())

    def test_flat_zero_return(self):
        # 每日零收益 → 总收益=0，最大回撤=0，卡玛比率未定义
        rets = pd.Series([0.0] * 252)
        m = calc_metrics(rets, rf_daily=0.0)
        assert abs(m["总收益率"]) < 1e-10
        assert abs(m["最大回撤"]) < 1e-10
        assert math.isnan(m["卡玛比率"])

    def test_positive_monotonic(self):
        # 每日 +0.1%，无回撤，夏普 > 0
        rets = pd.Series([0.001] * 252)
        m = calc_metrics(rets, rf_daily=0.0)
        assert m["年化收益"] > 0
        assert m["夏普比率"] > 0
        assert abs(m["最大回撤"]) < 1e-10

    def test_drawdown_magnitude(self):
        # 涨10天再跌10天：回撤在5%~20%之间
        rets = pd.Series([0.01] * 10 + [-0.01] * 10)
        m = calc_metrics(rets, rf_daily=0.0)
        assert m["最大回撤"] < -0.05
        assert m["最大回撤"] > -0.20

    def test_calmar_consistency(self):
        # calmar = 年化收益 / abs(最大回撤)，两种算法结果一致
        rets = pd.Series([0.002] * 100 + [-0.015] * 20 + [0.002] * 100)
        m = calc_metrics(rets, rf_daily=0.0)
        if not math.isnan(m["卡玛比率"]):
            expected = m["年化收益"] / abs(m["最大回撤"])
            assert abs(m["卡玛比率"] - expected) < 1e-10


# ── apply_vol_target ──────────────────────────────────────────────────────────

class TestApplyVolTarget:

    @staticmethod
    def _returns(n_days: int, daily_vol: float, n_assets: int = 3):
        rng = np.random.default_rng(42)
        data = rng.standard_normal((n_days, n_assets)) * daily_vol
        cols = [f"A{i}" for i in range(n_assets)] + [CASH_COL]
        full = np.hstack([data, np.zeros((n_days, 1))])
        return pd.DataFrame(full, columns=cols)

    def test_short_history_returns_original(self):
        # 历史天数 < lookback，不缩放
        df = self._returns(10, 0.01)
        tickers = list(df.columns)
        w = np.array([0.3, 0.3, 0.3, 0.1])
        w_out, _, scale = apply_vol_target(w, df, tickers, lookback=20)
        np.testing.assert_array_equal(w_out, w)
        assert scale == 1.0

    def test_high_vol_scales_down(self):
        # V3 已恢复单向波动率目标（scale ∈ [0.5, 1.0]），高波时应自动降仓增持现金
        df = self._returns(300, 0.05)
        tickers = list(df.columns)
        n = len(tickers)
        w = np.array([1 / (n - 1)] * (n - 1) + [0.0])
        w_out, _, scale = apply_vol_target(w, df, tickers)
        assert scale < 1.0
        assert w_out[-1] > w[-1]

    def test_low_vol_hits_upper_cap(self):
        # 日波动0.001% → 年化极低，scale 触达 VOL_SCALE_MAX
        df = self._returns(300, 0.00001)
        tickers = list(df.columns)
        n = len(tickers)
        w = np.array([1 / (n - 1)] * (n - 1) + [0.0])
        _, _, scale = apply_vol_target(w, df, tickers)
        assert scale == VOL_SCALE_MAX

    def test_weights_sum_to_one(self):
        # 调整后权重之和仍为 1.0
        df = self._returns(300, 0.015)
        tickers = list(df.columns)
        w = np.array([0.25, 0.25, 0.25, 0.25])
        w_out, _, _ = apply_vol_target(w, df, tickers)
        assert abs(w_out.sum() - 1.0) < 1e-9


# ── apply_drawdown_cb ─────────────────────────────────────────────────────────

class TestApplyDrawdownCb:

    @staticmethod
    def _w_tickers():
        return np.array([0.45, 0.45, 0.10]), ["A", "B", CASH_COL]

    def test_no_trigger_small_drawdown(self):
        # 回撤约0.5%，远高于 DD_THRESHOLD(-10%) → 不触发
        rets = pd.Series([0.001] * 60 + [-0.001] * 5)
        w, tickers = self._w_tickers()
        w_out, _, triggered = apply_drawdown_cb(w, rets, tickers)
        assert not triggered
        np.testing.assert_array_equal(w_out, w)

    def test_trigger_large_drawdown(self):
        # 上涨后大幅下跌 → 回撤超过 DD_THRESHOLD(-10%)
        rets = pd.Series([0.01] * 20 + [-0.02] * 20)
        w, tickers = self._w_tickers()
        w_out, cur_dd, triggered = apply_drawdown_cb(w, rets, tickers)
        assert triggered
        assert cur_dd < DD_THRESHOLD
        assert w_out[0] < w[0]   # 非现金权重被压缩

    def test_hysteresis_retains_trigger(self):
        # prev_triggered=True，构造 cur_dd ≈ -7.3%（在 -10% 和 -5% 之间）
        # up 50天 +0.5%：peak ≈ 1.2833；down 5天 -1.5%：cur ≈ 1.1894，dd ≈ -7.3%
        rets = pd.Series([0.005] * 50 + [-0.015] * 5)
        w, tickers = self._w_tickers()
        w_out, cur_dd, triggered = apply_drawdown_cb(
            w, rets, tickers, prev_triggered=True)
        assert DD_THRESHOLD < cur_dd < DD_RECOVERY, \
            f"前提失效：cur_dd={cur_dd:.4f} 不在滞回区间 ({DD_THRESHOLD}, {DD_RECOVERY})"
        assert triggered   # 滞回：prev_triggered=True → 保持触发

    def test_release_after_recovery(self):
        # 回撤约0.5%，高于 DD_RECOVERY(-5%)，即使 prev_triggered=True 也解除
        rets = pd.Series([0.001] * 60 + [-0.001] * 5)
        w, tickers = self._w_tickers()
        w_out, _, triggered = apply_drawdown_cb(
            w, rets, tickers, prev_triggered=True)
        assert not triggered
        np.testing.assert_array_equal(w_out, w)

    def test_insufficient_data_no_trigger(self):
        # 数据少于5天 → 直接返回原始权重，不触发
        rets = pd.Series([0.001] * 3)
        w, tickers = self._w_tickers()
        w_out, dd, triggered = apply_drawdown_cb(w, rets, tickers)
        assert not triggered
        assert dd == 0.0


# ── _comp_scores ──────────────────────────────────────────────────────────────

class TestCompScores:

    @staticmethod
    def _res(sharpe, annual, maxdd):
        return {"夏普比率": sharpe, "年化收益": annual, "最大回撤": maxdd}

    def test_spy_excluded_from_output(self):
        results = {
            "A":      self._res(1.2, 0.15, -0.08),
            "B":      self._res(0.8, 0.10, -0.12),
            "SPY基准": self._res(0.9, 0.11, -0.10),
        }
        scores = _comp_scores(results)
        assert "SPY基准" not in scores
        assert set(scores.keys()) == {"A", "B"}

    def test_better_strategy_higher_score(self):
        # 所有维度都优的策略得分更高
        results = {
            "优": self._res(2.0, 0.25, -0.04),
            "劣": self._res(0.3, 0.03, -0.30),
        }
        scores = _comp_scores(results)
        assert scores["优"] > scores["劣"]

    def test_scores_in_unit_interval(self):
        results = {
            "A": self._res(1.5, 0.18, -0.07),
            "B": self._res(1.0, 0.12, -0.12),
            "C": self._res(0.4, 0.04, -0.22),
        }
        for name, s in _comp_scores(results).items():
            assert 0.0 <= s <= 1.0, f"{name} 得分 {s:.4f} 越界 [0,1]"

    def test_single_strategy_no_spy(self):
        # 单策略：绝对3维 min-max → 0.5；无SPY时超额维度 → 0.0
        # 期望 = RANK_W_SHARPE*0.5 + RANK_W_ANNUAL*0.5 + RANK_W_DRAWDOWN*0.5
        results = {"X": self._res(1.0, 0.10, -0.10)}
        scores = _comp_scores(results)
        expected = RANK_W_SHARPE * 0.5 + RANK_W_ANNUAL * 0.5 + RANK_W_DRAWDOWN * 0.5
        assert abs(scores["X"] - expected) < 1e-10


# ── build_final_weights ──────────────────────────────────────────────────────

class TestBuildFinalWeights:

    def test_final_ensemble_capped_at_max_holdings(self):
        from optimizer_v2 import build_final_weights
        from config_v2 import MAX_HOLDINGS, CASH_COL

        rng = np.random.default_rng(7)
        tickers = [f"STK{i:02d}" for i in range(55)] + [CASH_COL]
        dates = pd.bdate_range("2025-01-02", periods=450)
        rets = pd.DataFrame(
            rng.normal(0.0005, 0.012, size=(len(dates), len(tickers))),
            index=dates, columns=tickers,
        )
        rets[CASH_COL] = 0.00015

        # 3 base strategies with disjoint 25-stock holdings -> union > 50 stocks
        all_w = {}
        for sname, offset in (("最大分散化", 0), ("收缩最大分散", 15), ("横截面动量", 30)):
            w = np.zeros(len(tickers))
            w[offset:offset + 25] = 1.0 / 25.0
            all_w[sname] = w

        final_w, *_ = build_final_weights(
            all_w, rets, tickers, regime="bull_lv", rf_daily=0.00015,
            prev_holdings={"STK50", "STK51"},
        )
        non_cash_active = [
            tickers[i] for i, wt in enumerate(final_w)
            if tickers[i] != CASH_COL and wt >= 1e-6
        ]
        assert len(non_cash_active) <= MAX_HOLDINGS, (
            f"Final ensemble should hold <= {MAX_HOLDINGS} non-cash tickers, got {len(non_cash_active)}"
        )
        assert abs(final_w.sum() - 1.0) < 1e-6
