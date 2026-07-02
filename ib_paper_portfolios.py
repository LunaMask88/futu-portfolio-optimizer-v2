#!/usr/bin/env python3
"""
IB Paper Trading — 10 Portfolio Tracker
========================================
追踪 10 个模拟组合，每个初始资金 USD 30,000：
  - 7 个独立策略（来自 all_strategies）
  - 1 个制度集成（来自 positions）
  - 1 个高股息低波动（来自 high_dividend_low_vol Excel）
  - 1 个 SPY 基准（买入持有）

用法：
  python3 ib_paper_portfolios.py --init          # 首次运行，初始化 10 个组合
  python3 ib_paper_portfolios.py                 # 每日更新价格 + 检查调仓信号
  python3 ib_paper_portfolios.py --rebalance     # 强制执行调仓（不管信号）
  python3 ib_paper_portfolios.py --ib-execute    # 同时提交制度集成组合到 IB Paper Trading
"""

import json, os, argparse, math, logging
from datetime import datetime, date
import pandas as pd
import numpy as np
import yfinance as yf

BASE_DIR    = os.path.dirname(os.path.abspath(__file__))
HISTORY_DIR = os.path.join(BASE_DIR, "run_history_v2")
STATE_FILE  = os.path.join(BASE_DIR, "ib_paper_state.json")
HDLV_EXCEL  = os.path.join(BASE_DIR, "high_dividend_low_vol", "高股息低波动模型.xlsx")

INITIAL_CAPITAL = 30_000  # USD per portfolio
USDHKD_FALLBACK = 7.78    # 港元固定汇率备用

# 现金扫入（Cash Sweep）：各组合剩余零头现金买入对应 ETF，消除 math.floor 资金闲置
CASH_SWEEP = {
    "横截面动量":  "SPMO",   # Invesco S&P 500 Momentum ETF
    "最大分散化":  "SPY",
    "收缩最大分散": "SPY",
    "HRP层次RP":  "SPY",
    "风险平价":   "SPY",
    "最小波动":   "SPY",
    "反转分散化":  "SPY",
    "制度集成":   "SPY",
}

STRATEGY_NAMES = [
    "最大分散化", "收缩最大分散", "HRP层次RP", "风险平价",
    "最小波动", "反转分散化", "横截面动量", "制度集成",
]
ALL_PORTFOLIOS = STRATEGY_NAMES + ["高股息低波动", "SPY基准"]

# ─── 工具函数 ────────────────────────────────────────────────────────────────

def load_latest_optimizer_json():
    """读取 run_history_v2/ 中最新的优化器 JSON"""
    files = sorted([
        f for f in os.listdir(HISTORY_DIR)
        if f.endswith(".json") and f[0].isdigit()
    ])
    if not files:
        raise FileNotFoundError("run_history_v2/ 中没有找到优化器 JSON 文件")
    path = os.path.join(HISTORY_DIR, files[-1])
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def get_hdlv_weights():
    """从高股息低波动 Excel 提取有效持仓权重（仅限 .HK 股票）"""
    try:
        import openpyxl
        wb = openpyxl.load_workbook(HDLV_EXCEL, data_only=True)
        ws = wb["最新持仓"]
        rows = list(ws.iter_rows(values_only=True))
        # 按列标题定位，避免 Excel 结构变化导致索引错位
        header = list(rows[1])  # 第 2 行是列标题
        def col(name):
            for i, h in enumerate(header):
                if h and name in str(h):
                    return i
            raise ValueError(f"列 '{name}' 在 Excel 中找不到")
        try:
            i_ticker    = col("代码")
            i_suggest   = col("评分建议%")
            i_blacklist = col("黑名单状态")
        except ValueError as e:
            print(f"⚠️  {e}")
            return {}
        weights = {}
        for row in rows[2:]:  # 跳过两行标题
            if not row[0] or not isinstance(row[0], (int, float)):
                break
            ticker      = str(row[i_ticker]) if row[i_ticker] else ""
            suggest_pct = row[i_suggest]
            blacklist   = str(row[i_blacklist]) if row[i_blacklist] else ""
            if ("✅" in blacklist and suggest_pct and float(suggest_pct) > 0
                    and ticker.endswith(".HK")):
                weights[ticker] = float(suggest_pct) / 100.0
        total = sum(weights.values())
        return {k: v / total for k, v in weights.items()} if total > 0 else {}
    except Exception as e:
        print(f"⚠️  读取高股息 Excel 失败: {e}，将用空权重")
        return {}


def get_usd_hkd_rate():
    """获取 USD/HKD 汇率"""
    try:
        t = yf.Ticker("USDHKD=X")
        hist = t.history(period="2d")
        if not hist.empty:
            return float(hist["Close"].iloc[-1])
    except Exception:
        pass
    return USDHKD_FALLBACK


def fetch_prices(tickers: list[str]) -> dict[str, float]:
    """批量获取收盘价（USD 计价）"""
    if not tickers:
        return {}
    usd_hkd = get_usd_hkd_rate()
    prices = {}
    try:
        data = yf.download(tickers, period="3d", auto_adjust=True, progress=False)
        close = data["Close"] if "Close" in data.columns else data
        latest = close.ffill().iloc[-1]
        for ticker in tickers:
            if ticker in latest.index and not math.isnan(latest[ticker]):
                raw = float(latest[ticker])
                # HK 股票转换为 USD
                prices[ticker] = raw / usd_hkd if ticker.endswith(".HK") else raw
    except Exception as e:
        print(f"⚠️  批量获取价格失败: {e}，尝试逐个获取")
        for ticker in tickers:
            try:
                hist = yf.Ticker(ticker).history(period="3d")
                if not hist.empty:
                    raw = float(hist["Close"].iloc[-1])
                    prices[ticker] = raw / usd_hkd if ticker.endswith(".HK") else raw
            except Exception:
                pass
    return prices


def calc_metrics(nav_history: list[dict]) -> dict:
    """计算绩效指标：总收益、年化收益、夏普比率、最大回撤"""
    if len(nav_history) < 2:
        return {"total_return": 0.0, "annual_return": 0.0, "sharpe": 0.0, "max_drawdown": 0.0, "days": len(nav_history)}
    navs = [r["nav"] for r in nav_history]
    rets = [navs[i] / navs[i-1] - 1 for i in range(1, len(navs))]
    days = len(nav_history) - 1
    total_ret = navs[-1] / navs[0] - 1
    annual_ret = (1 + total_ret) ** (252 / max(days, 1)) - 1 if days > 0 else 0.0
    rf_daily   = 0.045 / 252
    excess     = [r - rf_daily for r in rets]
    sharpe     = (np.mean(excess) / np.std(excess) * math.sqrt(252)) if len(excess) > 1 and np.std(excess) > 0 else 0.0
    peak = navs[0]
    max_dd = 0.0
    for nav in navs:
        peak = max(peak, nav)
        dd = nav / peak - 1
        max_dd = min(max_dd, dd)
    return {
        "total_return": round(total_ret, 4),
        "annual_return": round(annual_ret, 4),
        "sharpe": round(sharpe, 3),
        "max_drawdown": round(max_dd, 4),
        "days": days,
    }

# ─── 状态读写 ────────────────────────────────────────────────────────────────

def load_state() -> dict:
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_state(state: dict):
    state["last_updated"] = date.today().isoformat()
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    print(f"✅  状态已保存 → {STATE_FILE}")

# ─── 核心逻辑 ────────────────────────────────────────────────────────────────

def build_all_weights(opt_json: dict) -> dict[str, dict]:
    """构建 10 个组合的目标权重字典"""
    weights = {}
    # 7 个独立策略（来自 all_strategies）
    for name in STRATEGY_NAMES:
        if name == "制度集成":
            continue
        weights[name] = opt_json.get("all_strategies", {}).get(name, {})
    # 制度集成：来自顶层 positions（经波动率缩放的最终合成仓位）
    weights["制度集成"] = opt_json.get("positions", {})
    # 高股息低波动
    weights["高股息低波动"] = get_hdlv_weights()
    # SPY 基准
    weights["SPY基准"] = {"SPY": 1.0}
    return weights


def init_portfolio(name: str, weights: dict, prices: dict, today: str, regime: str) -> dict:
    """用目标权重和当前价格初始化一个组合"""
    capital  = INITIAL_CAPITAL
    cash     = capital
    positions = {}
    trades    = []

    for ticker, w in sorted(weights.items(), key=lambda x: -x[1]):
        if ticker == "CASH" or w <= 0:
            continue
        price = prices.get(ticker)
        if not price or price <= 0:
            print(f"  ⚠️  {ticker} 无价格，跳过")
            continue
        alloc  = capital * w
        shares = math.floor(alloc / price)
        if shares <= 0:
            continue
        cost = shares * price
        if cost > cash:
            shares = math.floor(cash / price)
            if shares <= 0:
                continue
            cost = shares * price
        cash -= cost
        positions[ticker] = {
            "shares": shares,
            "avg_cost_usd": round(price, 4),
            "current_price_usd": round(price, 4),
        }
        trades.append({
            "datetime": datetime.now().isoformat(timespec="seconds"),
            "ticker": ticker,
            "action": "buy",
            "shares": shares,
            "price_usd": round(price, 4),
            "total_usd": round(cost, 2),
        })

    nav = cash + sum(
        p["shares"] * p["current_price_usd"] for p in positions.values()
    )
    print(f"  📁 {name:12s}  持仓 {len(positions):2d} 只  现金 ${cash:,.0f}  NAV ${nav:,.0f}")
    port = {
        "cash_usd": round(cash, 2),
        "positions": positions,
        "nav_history": [{"date": today, "nav": round(nav, 2), "regime": regime}],
        "trades": trades,
    }
    # Cash Sweep：零头现金买入指定 ETF
    port = _cash_sweep(port, name, prices)
    return port


def _cash_sweep(port: dict, portfolio_name: str, prices: dict) -> dict:
    """将组合剩余现金扫入 CASH_SWEEP 指定的 ETF（消除 floor 零头闲置）"""
    sweep_ticker = CASH_SWEEP.get(portfolio_name)
    if not sweep_ticker:
        return port
    price = prices.get(sweep_ticker)
    if not price or price <= 0:
        return port
    cash = port["cash_usd"]
    shares_to_buy = math.floor(cash / price)
    if shares_to_buy <= 0:
        return port
    cost = shares_to_buy * price
    port["cash_usd"] = round(cash - cost, 2)
    if sweep_ticker in port["positions"]:
        pos = port["positions"][sweep_ticker]
        old_shares = pos["shares"]
        new_total = old_shares + shares_to_buy
        pos["avg_cost_usd"] = round(
            (old_shares * pos["avg_cost_usd"] + shares_to_buy * price) / new_total, 4
        )
        pos["shares"] = new_total
        pos["current_price_usd"] = round(price, 4)
    else:
        port["positions"][sweep_ticker] = {
            "shares": shares_to_buy,
            "avg_cost_usd": round(price, 4),
            "current_price_usd": round(price, 4),
        }
    port["trades"].append({
        "datetime": datetime.now().isoformat(timespec="seconds"),
        "ticker": sweep_ticker,
        "action": "buy",
        "shares": shares_to_buy,
        "price_usd": round(price, 4),
        "total_usd": round(cost, 2),
        "note": "cash_sweep",
    })
    print(f"    💰 Cash Sweep: ${cash:.0f} → {shares_to_buy}股 {sweep_ticker} "
          f"(剩余 ${port['cash_usd']:.0f})")
    return port


def update_nav(state: dict, prices: dict, regime: str) -> dict:
    """用最新价格更新每个组合的 NAV（不调仓）"""
    today = date.today().isoformat()
    for name, port in state["portfolios"].items():
        for ticker, pos in port["positions"].items():
            p = prices.get(ticker)
            if p and p > 0:
                pos["current_price_usd"] = round(p, 4)
        nav = port["cash_usd"] + sum(
            p["shares"] * p["current_price_usd"] for p in port["positions"].values()
        )
        port["nav_history"].append({"date": today, "nav": round(nav, 2), "regime": regime})
        # 去重（同一天只保留最新一条）
        seen = {}
        for rec in port["nav_history"]:
            seen[rec["date"]] = rec
        port["nav_history"] = sorted(seen.values(), key=lambda x: x["date"])
    return state


def rebalance_portfolio(port: dict, new_weights: dict, prices: dict, today: str) -> dict:
    """根据新权重执行调仓，返回更新后的组合状态"""
    # 计算当前总资产（USD）
    total = port["cash_usd"] + sum(
        p["shares"] * p["current_price_usd"] for p in port["positions"].values()
    )
    # 目标持仓（股数）
    target_shares: dict[str, int] = {}
    for ticker, w in new_weights.items():
        if ticker == "CASH" or w <= 0:
            continue
        price = prices.get(ticker) or port["positions"].get(ticker, {}).get("current_price_usd", 0)
        if price > 0:
            target_shares[ticker] = math.floor(total * w / price)

    # 计算差量
    all_tickers = set(list(port["positions"].keys()) + list(target_shares.keys()))
    orders = []
    for ticker in all_tickers:
        current = port["positions"].get(ticker, {}).get("shares", 0)
        target  = target_shares.get(ticker, 0)
        diff    = target - current
        if diff == 0:
            continue
        price = prices.get(ticker) or port["positions"].get(ticker, {}).get("current_price_usd", 0)
        if price <= 0:
            continue
        orders.append({"ticker": ticker, "diff": diff, "price": price})

    # 先执行卖单（释放现金），再执行买单
    sells = [o for o in orders if o["diff"] < 0]
    buys  = [o for o in orders if o["diff"] > 0]
    cash  = port["cash_usd"]

    for o in sells + buys:
        ticker, diff, price = o["ticker"], o["diff"], o["price"]
        value = abs(diff) * price
        action = "sell" if diff < 0 else "buy"
        if action == "buy" and value > cash + 1:
            diff = math.floor(cash / price)
            if diff <= 0:
                continue
            value = diff * price
        elif action == "sell":
            diff = abs(diff)

        cash += value if action == "sell" else -value
        if ticker not in port["positions"]:
            port["positions"][ticker] = {"shares": 0, "avg_cost_usd": price, "current_price_usd": price}

        pos = port["positions"][ticker]
        if action == "buy":
            total_shares = pos["shares"] + diff
            pos["avg_cost_usd"] = round(
                (pos["shares"] * pos["avg_cost_usd"] + diff * price) / total_shares, 4
            ) if total_shares > 0 else price
            pos["shares"] = total_shares
        else:
            pos["shares"] = max(0, pos["shares"] - diff)

        pos["current_price_usd"] = round(price, 4)
        port["trades"].append({
            "datetime": datetime.now().isoformat(timespec="seconds"),
            "ticker": ticker,
            "action": action,
            "shares": int(diff),
            "price_usd": round(price, 4),
            "total_usd": round(value, 2),
        })

    # 清除持仓为 0 的标的
    port["positions"] = {k: v for k, v in port["positions"].items() if v["shares"] > 0}
    port["cash_usd"] = round(cash, 2)
    return port


def _hk_tick_size(price_hkd: float) -> float:
    """返回 SEHK 标准最小价格变动单位（按港交所规则）"""
    if price_hkd < 0.25:   return 0.001
    if price_hkd < 0.5:    return 0.005
    if price_hkd < 10.0:   return 0.010
    if price_hkd < 20.0:   return 0.020
    if price_hkd < 100.0:  return 0.050
    if price_hkd < 200.0:  return 0.100
    if price_hkd < 500.0:  return 0.200
    if price_hkd < 1000.0: return 0.500
    if price_hkd < 2000.0: return 1.000
    return 2.000


# 港股常见手数（股/手），未列出的默认 100
HK_LOT_SIZES: dict[str, int] = {
    "0005.HK": 100,   # 汇丰
    "0823.HK": 100,   # 领展
    "0941.HK": 500,   # 中国移动
    "1088.HK": 500,   # 中国神华
    "0778.HK": 1000,  # 置富产业
    "6823.HK": 1000,  # 香港电讯
    "1361.HK": 2000,  # 361度
}


def _hk_lot_size(ticker: str) -> int:
    return HK_LOT_SIZES.get(ticker, 100)


def _make_ib_contract(ticker: str):
    """根据 ticker 格式生成 IB Contract 对象"""
    from ib_async import Stock, Forex
    if ticker.endswith(".HK"):
        # 港股：去掉 .HK 后缀，用 SEHK 交易所，HKD 计价
        ib_sym = ticker[:-3].lstrip("0") or ticker[:-3]  # "0941.HK" → "941"
        return Stock(ib_sym, "SEHK", "HKD")
    else:
        # 美股/OTC/ADR：全部走 SMART 路由，USD 计价
        return Stock(ticker, "SMART", "USD")


def submit_to_ib(weights: dict, prices: dict, current_positions: dict,
                 total_usd: float, dry_run: bool = False):
    """通过 ib_async 提交制度集成组合调仓到 IB Paper Trading（TWS 端口 7497）

    参数：
        weights          目标权重字典 {ticker: weight}
        prices           当前价格（USD）{ticker: price_usd}
        current_positions 当前持仓股数 {ticker: shares}
        total_usd        组合总资产（USD）
        dry_run          True = 仅打印预览，不实际下单
    """
    try:
        from ib_async import IB, LimitOrder, util
        util.logToConsole(logging.WARNING)  # 抑制 ib_async 冗余日志
    except ImportError:
        print("  ⚠️  ib_async 未安装，请先运行：pip install ib_async")
        return

    usd_hkd = get_usd_hkd_rate()

    # ── 计算订单列表 ──────────────────────────────────────────────────────
    orders_to_place = []
    for ticker, w in weights.items():
        if ticker == "CASH" or w <= 0:
            continue
        price_usd = prices.get(ticker, 0)
        if price_usd <= 0:
            continue
        is_hk   = ticker.endswith(".HK")
        lot     = _hk_lot_size(ticker) if is_hk else 1
        # 港股须按手数（lot）取整，否则 IB 会拒绝订单
        raw_target = math.floor(total_usd * w / price_usd)
        target     = (raw_target // lot) * lot if lot > 1 else raw_target
        current    = current_positions.get(ticker, 0)
        diff       = target - current
        if abs(diff) < lot:   # 差量不足一手，忽略
            continue
        # 港股差量也须是整手的倍数
        if is_hk and lot > 1:
            diff = (diff // lot) * lot
            if diff == 0:
                continue
        # IB 下单价格（港股用 HKD，美股用 USD）
        price_ib = round(price_usd * usd_hkd, 3) if is_hk else round(price_usd, 2)
        orders_to_place.append({
            "ticker": ticker,
            "diff": diff,
            "price_ib": price_ib,
            "price_usd": price_usd,
            "is_hk": is_hk,
        })

    if not orders_to_place:
        print("  ℹ️   无需调仓（所有标的差量为 0）")
        return

    # ── 打印预览 ──────────────────────────────────────────────────────────
    sells = [o for o in orders_to_place if o["diff"] < 0]
    buys  = [o for o in orders_to_place if o["diff"] > 0]
    print(f"\n  {'[DRY-RUN] ' if dry_run else ''}IB Paper Trading 调仓预览")
    print(f"  账户本金：USD {total_usd:,.0f}  |  订单数：{len(orders_to_place)}")
    print(f"  {'─'*52}")
    for o in sells + buys:
        action = "卖出" if o["diff"] < 0 else "买入"
        ccy    = "HKD" if o["ticker"].endswith(".HK") else "USD"
        print(f"  {action}  {abs(o['diff']):>4} 股  {o['ticker']:<12}  @ {ccy} {o['price_ib']:.3f}")
    print(f"  {'─'*52}")

    if dry_run:
        print("  [DRY-RUN] 预览完成，未实际下单")
        return

    # ── 连接 IB TWS ───────────────────────────────────────────────────────
    ib = IB()
    try:
        ib.connect("127.0.0.1", 7497, clientId=10)  # 7497 = TWS Paper Trading
        print(f"  ✅  已连接 IB TWS (Paper Trading)  账户: {ib.managedAccounts()}")
    except Exception as e:
        print(f"  ❌  IB 连接失败: {e}")
        print("      请确认：① TWS 已开启  ② 已选择 Paper Trading 模式")
        print("      TWS → Configure → API → Enable ActiveX and Socket Clients ✓")
        return

    # ── 验证合约 + 提交限价单 ─────────────────────────────────────────────
    submitted, failed = 0, 0
    for o in sells + buys:   # 先卖后买
        ticker   = o["ticker"]
        diff     = o["diff"]
        price_ib = o["price_ib"]
        action   = "SELL" if diff < 0 else "BUY"
        qty      = abs(diff)

        try:
            contract = _make_ib_contract(ticker)
            qualified = ib.qualifyContracts(contract)
            if not qualified:
                print(f"  ⚠️   {ticker} 合约验证失败，跳过")
                failed += 1
                continue

            # 限价单：买用 ask+1tick，卖用 bid-1tick（模拟市价成交）
            tick = (_hk_tick_size(price_ib) if o.get("is_hk")
                    else (0.01 if price_ib < 10 else 0.05 if price_ib < 100 else 0.1))
            lmt  = round(price_ib + tick if action == "BUY" else price_ib - tick, 3)
            order  = LimitOrder(action, qty, lmt)
            trade  = ib.placeOrder(contract, order)
            ib.sleep(0.3)   # 给 TWS 处理时间

            status = trade.orderStatus.status
            print(f"  📤  {action:<4} {qty:>4} 股  {ticker:<12}  限价 {lmt:.3f}  [{status}]")
            submitted += 1
        except Exception as e:
            print(f"  ❌  {ticker} 下单失败: {e}")
            failed += 1

    print(f"\n  ✅  提交完成：{submitted} 笔成功 / {failed} 笔失败")
    ib.disconnect()
    print("  IB 连接已断开")

# ─── 主流程 ──────────────────────────────────────────────────────────────────

def cmd_init():
    """初始化 10 个组合"""
    print("=" * 60)
    print("🚀  初始化 10 个 IB Paper Trading 模拟组合")
    print(f"    初始资金：USD {INITIAL_CAPITAL:,} / 组合")
    print("=" * 60)

    opt = load_latest_optimizer_json()
    today  = opt.get("run_date", date.today().isoformat())
    regime = opt.get("regime", "unknown")
    all_weights = build_all_weights(opt)

    # 收集所有需要的 tickers
    all_tickers = set()
    for w in all_weights.values():
        all_tickers.update(t for t in w if t != "CASH")
    print(f"\n📡  获取 {len(all_tickers)} 只股票的最新价格...")
    prices = fetch_prices(list(all_tickers))
    print(f"    成功获取 {len(prices)} 只价格\n")

    state = {
        "inception_date": today,
        "initial_capital_usd": INITIAL_CAPITAL,
        "portfolios": {},
    }
    for name in ALL_PORTFOLIOS:
        weights = all_weights.get(name, {})
        if not weights:
            print(f"  ⚠️  {name} 权重为空，跳过")
            continue
        state["portfolios"][name] = init_portfolio(name, weights, prices, today, regime)

    save_state(state)
    print(f"\n✅  初始化完成，共 {len(state['portfolios'])} 个组合")
    print("   下一步：运行 python3 ib_dashboard.py 生成 HTML 仪表盘")


def cmd_update(force_rebalance: bool = False, ib_execute: bool = False):
    """每日更新：刷新价格 + 视信号调仓"""
    print("=" * 60)
    print("📊  每日更新 — IB Paper Trading 模拟组合")
    print("=" * 60)

    # 非交易日（周六/周日）不写入 NAV，避免产生无效记录
    if date.today().weekday() >= 5:
        day_name = "周六" if date.today().weekday() == 5 else "周日"
        print(f"   今日为{day_name}（非交易日），跳过 NAV 更新")
        return

    if not os.path.exists(STATE_FILE):
        print("❌  状态文件不存在，请先运行 --init")
        return

    state   = load_state()
    opt     = load_latest_optimizer_json()
    regime  = opt.get("regime", "unknown")
    signal  = opt.get("rebal_signal", "watch")
    print(f"   制度：{regime}  |  调仓信号：{signal}")

    # 收集所有 tickers（含 cash sweep ETF）
    all_tickers = set()
    for port in state["portfolios"].values():
        all_tickers.update(port["positions"].keys())
    all_weights = build_all_weights(opt)
    for w in all_weights.values():
        all_tickers.update(t for t in w if t != "CASH")
    all_tickers.update(CASH_SWEEP.values())  # 确保 sweep ETF 有价格

    print(f"\n📡  获取 {len(all_tickers)} 只股票的最新价格...")
    prices = fetch_prices(list(all_tickers))
    print(f"    成功获取 {len(prices)} 只价格")

    # 更新 NAV
    state = update_nav(state, prices, regime)

    # 判断是否调仓
    should_rebalance = force_rebalance or signal in ("monthly", "regime_switch")
    momentum_cooldown = opt.get("momentum_cooldown", False)

    if should_rebalance:
        print(f"\n🔄  触发调仓（{signal if not force_rebalance else '强制'}）...")
        for name in ALL_PORTFOLIOS:
            if name not in state["portfolios"]:
                continue
            # 动量 Cooldown：regime switch 时跳过动量组合（避免买入旧 regime 赢家）
            if name == "横截面动量" and momentum_cooldown and not force_rebalance:
                print(f"  🧊  {name} cooldown：regime切换，保留现有持仓")
                continue
            weights = all_weights.get(name, {})
            if not weights:
                continue
            state["portfolios"][name] = rebalance_portfolio(
                state["portfolios"][name], weights, prices, date.today().isoformat()
            )
            # Cash Sweep：调仓后零头现金买入指定 ETF
            state["portfolios"][name] = _cash_sweep(
                state["portfolios"][name], name, prices)
            print(f"  ✅  {name} 调仓完成")

        # IB 提交（仅制度集成）
        if ib_execute and "制度集成" in state["portfolios"]:
            print("\n📤  提交制度集成组合到 IB Paper Trading...")
            port = state["portfolios"]["制度集成"]
            total = port["cash_usd"] + sum(
                p["shares"] * p["current_price_usd"] for p in port["positions"].values()
            )
            current_pos = {t: p["shares"] for t, p in port["positions"].items()}
            submit_to_ib(all_weights["制度集成"], prices, current_pos, total,
                         dry_run=False)
    else:
        print(f"\n   信号为 '{signal}'，今日不调仓，仅更新价格")

    # 打印绩效摘要
    print("\n📈  绩效摘要：")
    print(f"  {'组合':<14} {'NAV':>10} {'总收益':>8} {'夏普':>7} {'最大回撤':>9}")
    print("  " + "-" * 55)
    for name, port in state["portfolios"].items():
        nav = port["nav_history"][-1]["nav"] if port["nav_history"] else 0
        m = calc_metrics(port["nav_history"])
        print(f"  {name:<14} ${nav:>9,.0f} {m['total_return']:>+7.1%} {m['sharpe']:>7.2f} {m['max_drawdown']:>8.1%}")

    save_state(state)


def main():
    parser = argparse.ArgumentParser(description="IB Paper Trading — 10 Portfolio Tracker")
    parser.add_argument("--init",        action="store_true", help="初始化 10 个组合（首次运行）")
    parser.add_argument("--rebalance",   action="store_true", help="强制执行调仓（忽略信号）")
    parser.add_argument("--ib-execute",  action="store_true", help="提交制度集成组合到 IB Paper Trading")
    parser.add_argument("--ib-preview",  action="store_true", help="预览 IB 订单（不实际下单）")
    args = parser.parse_args()

    if args.init:
        cmd_init()
    elif args.ib_preview:
        # 仅预览 IB 订单，不更新本地状态
        state = load_state()
        opt   = load_latest_optimizer_json()
        all_weights = build_all_weights(opt)
        port  = state["portfolios"].get("制度集成", {})
        total = port.get("cash_usd", 0) + sum(
            p["shares"] * p["current_price_usd"] for p in port.get("positions", {}).values()
        )
        all_tickers = set(t for t in all_weights.get("制度集成", {}) if t != "CASH")
        all_tickers.update(port.get("positions", {}).keys())
        prices = fetch_prices(list(all_tickers))
        current_pos = {t: p["shares"] for t, p in port.get("positions", {}).items()}
        submit_to_ib(all_weights["制度集成"], prices, current_pos, total, dry_run=True)
    else:
        cmd_update(force_rebalance=args.rebalance, ib_execute=args.ib_execute)


if __name__ == "__main__":
    main()
