#!/usr/bin/env python3
"""
executor.py — 富途半自动调仓执行器
=====================================
读取 optimizer_v2.py 的最新输出 JSON，仅在 rebal_signal 为
rebal_month / regime_switch 时触发。

流程：
  1. 读取最新 JSON，检查调仓信号
  2. 拉取 USD/HKD 汇率（yfinance）
  3. 连接富途 OpenD，查询账户资产和当前持仓
  4. 计算每只标的的目标股数 vs 当前股数，生成差量订单
  5. 打印调仓清单（含建议限价），等待人工确认
  6. 输入 y 后批量提交限价单

用法：
  python3 executor.py                         # 正常运行（需信号触发）
  python3 executor.py --force                 # 忽略信号类型，强制显示清单
  python3 executor.py --dry-run               # 仅打印，不下单（测试用）
  python3 executor.py --paper                 # 使用富途模拟账户
  python3 executor.py --simulate              # 离线模拟：用 yfinance 价格，无需 OpenD
  python3 executor.py --simulate --sim-assets 35000  # 模拟指定账户资产金额

策略资金限制：
  账户总资产 USD 超过 30,000 时，超出部分不纳入策略仓位计算。
"""

import json
import sys
import math
import argparse
from pathlib import Path

# ── 常量 ─────────────────────────────────────────────────────────────────────
BASE_DIR             = Path(__file__).parent
HISTORY_DIR          = BASE_DIR / "run_history_v2"
STRATEGY_CAPITAL_CAP = 30_000.0          # 策略资金上限（USD）
TRIGGER_SIGNALS      = {"rebal_month", "regime_switch"}
FUTU_HOST            = "127.0.0.1"
FUTU_PORT            = 11111
MIN_ORDER_USD        = 100.0             # 低于此金额的订单自动跳过
CASH_COL             = "CASH"


# ── 参数解析 ──────────────────────────────────────────────────────────────────
def parse_args():
    p = argparse.ArgumentParser(description="富途半自动调仓执行器")
    p.add_argument("--force",      action="store_true", help="无论信号类型，强制显示调仓清单")
    p.add_argument("--dry-run",    action="store_true", help="仅打印清单，不提交订单")
    p.add_argument("--paper",      action="store_true", help="使用富途模拟账户")
    p.add_argument("--simulate",   action="store_true", help="离线模拟：用 yfinance 价格，不连 OpenD")
    p.add_argument("--sim-assets", type=float, default=32_000.0,
                   help="模拟模式下假设的账户总资产（USD，默认 32000）")
    return p.parse_args()


# ── 代码格式转换 ──────────────────────────────────────────────────────────────
def to_futu_code(ticker: str) -> str:
    """将 JSON ticker 转为富途代码格式。
    例：'2722.HK' → 'HK.02722'，'SCCO' → 'US.SCCO'
    """
    if ticker.endswith(".HK"):
        num = ticker.replace(".HK", "")
        return f"HK.{int(num):05d}"
    return f"US.{ticker}"


def from_futu_code(futu_code: str) -> str:
    """富途代码反推 JSON ticker（近似，用于处理当前持仓）。"""
    if futu_code.startswith("HK."):
        num = int(futu_code[3:])          # 去掉前导零
        return f"{num}.HK"
    if futu_code.startswith("US."):
        return futu_code[3:]
    return futu_code


def is_hk(ticker: str) -> bool:
    return ticker.endswith(".HK")


# ── 读取最新 JSON ─────────────────────────────────────────────────────────────
def get_latest_run() -> dict:
    files = sorted(HISTORY_DIR.glob("????????_??????.json"))
    if not files:
        raise FileNotFoundError(f"未找到运行记录：{HISTORY_DIR}")
    path = files[-1]
    data = json.loads(path.read_text(encoding="utf-8"))
    print(f"[读取] {path.name}  运行时间: {data.get('run_time', '?')}")
    return data


# ── USD/HKD 汇率 ──────────────────────────────────────────────────────────────
def get_usd_hkd_rate() -> float:
    """通过 yfinance 获取实时汇率，失败则使用 7.80 兜底。"""
    try:
        import yfinance as yf
        rate = yf.Ticker("HKDUSD=X").fast_info.get("last_price")
        if rate and rate > 0:
            return round(1.0 / rate, 4)
    except Exception:
        pass
    return 7.80


# ── 富途连接 ──────────────────────────────────────────────────────────────────
def connect_futu():
    from futu import OpenQuoteContext, OpenSecTradeContext, TrdMarket
    quote_ctx = OpenQuoteContext(host=FUTU_HOST, port=FUTU_PORT)
    trade_ctx = OpenSecTradeContext(
        filter_trdmarket=TrdMarket.NONE,
        host=FUTU_HOST,
        port=FUTU_PORT,
    )
    return quote_ctx, trade_ctx


# ── 账户总资产（USD）────────────────────────────────────────────────────────────
def get_account_total_usd(trade_ctx, trd_env) -> float:
    from futu import RET_OK, Currency
    ret, data = trade_ctx.accinfo_query(trd_env=trd_env, currency=Currency.USD)
    if ret != RET_OK:
        raise RuntimeError(f"账户信息查询失败：{data}")
    return float(data["total_assets"].iloc[0])


# ── 当前持仓 ──────────────────────────────────────────────────────────────────
def get_current_positions(trade_ctx, trd_env) -> dict:
    """返回 {futu_code: qty(int)} 字典，仅含数量 > 0 的持仓。"""
    from futu import RET_OK
    ret, data = trade_ctx.position_list_query(trd_env=trd_env, refresh_cache=True)
    if ret != RET_OK:
        raise RuntimeError(f"持仓查询失败：{data}")
    result = {}
    for _, row in data.iterrows():
        qty = int(row["qty"])
        if qty > 0:
            result[row["code"]] = qty
    return result


# ── 价格快照（含 ask/bid）────────────────────────────────────────────────────
def get_snapshots(quote_ctx, futu_codes: list) -> dict:
    """
    返回 {futu_code: {last_price, ask_price, bid_price, suspension, lot_size}}
    lot_size 默认 1（美股），港股从 get_stock_basicinfo 获取。
    """
    from futu import RET_OK, Market
    result = {}

    # 分批查询（每批最多 200 个）
    batch_size = 200
    for i in range(0, len(futu_codes), batch_size):
        batch = futu_codes[i : i + batch_size]
        ret, data = quote_ctx.get_market_snapshot(batch)
        if ret != RET_OK:
            print(f"  [警告] 快照查询失败：{data}")
            continue
        for _, row in data.iterrows():
            last  = float(row["last_price"])
            ask   = float(row["ask_price"]) if float(row["ask_price"]) > 0 else last
            bid   = float(row["bid_price"]) if float(row["bid_price"]) > 0 else last
            result[row["code"]] = {
                "last_price": last,
                "ask_price":  ask,
                "bid_price":  bid,
                "suspension": bool(row.get("suspension", False)),
                "lot_size":   1,    # 默认，港股下一步覆盖
            }

    # 港股手数（lot_size）
    hk_codes = [c for c in futu_codes if c.startswith("HK.")]
    if hk_codes:
        ret, data = quote_ctx.get_stock_basicinfo(
            market=Market.HK, code_list=hk_codes
        )
        if ret == RET_OK:
            for _, row in data.iterrows():
                code = row["code"]
                if code in result:
                    result[code]["lot_size"] = int(row.get("lot_size", 1))

    return result


# ── 权重再分配 ────────────────────────────────────────────────────────────────
def redistribute_weights(
    target_weights: dict,
    snapshots: dict,
    strategy_capital: float,
    usd_hkd: float,
) -> tuple:
    """
    检查哪些目标权重 > 0 的标的因手数/金额约束无法买入，
    将其权重按比例摊回到可买入的标的上。

    返回：(adjusted_weights, redist_log)
      adjusted_weights: 调整后的权重 dict（跳过的标的权重置 0）
      redist_log: [{"ticker", "original_weight", "added_to_n", "reason"}]
    """
    # 仅处理权重 > 0 的买入目标（weight=0 的清仓指令不参与再分配）
    buy_targets = {
        t: w for t, w in target_weights.items()
        if t != CASH_COL and w > 0
    }

    skipped = {}   # {ticker: reason}
    buyable = {}   # {ticker: weight}

    for ticker, weight in buy_targets.items():
        futu_code = to_futu_code(ticker)
        snap = snapshots.get(futu_code)

        if snap is None:
            skipped[ticker] = "快照获取失败"; continue
        if snap["suspension"]:
            skipped[ticker] = "已停牌"; continue
        if snap["last_price"] <= 0:
            skipped[ticker] = "价格为零"; continue

        price    = snap["last_price"]
        lot_size = snap["lot_size"]
        target_usd = weight * strategy_capital

        if is_hk(ticker):
            shares     = math.floor((target_usd * usd_hkd / price) / lot_size) * lot_size
            actual_usd = shares * price / usd_hkd
        else:
            shares     = math.floor(target_usd / price)
            actual_usd = shares * price

        if shares == 0:
            skipped[ticker] = f"取整后0手 (需${price*lot_size/usd_hkd if is_hk(ticker) else price:.0f}/手)"
        elif actual_usd < MIN_ORDER_USD:
            skipped[ticker] = f"金额过小 (${actual_usd:.0f})"
        else:
            buyable[ticker] = weight

    if not skipped:
        return dict(target_weights), []

    skip_total   = sum(buy_targets[t] for t in skipped)
    buyable_total = sum(buyable.values())

    if buyable_total <= 0:
        return dict(target_weights), []

    # 按原始权重比例摊回
    scale     = (buyable_total + skip_total) / buyable_total
    adjusted  = dict(target_weights)
    for ticker in buyable:
        adjusted[ticker] = buyable[ticker] * scale
    for ticker in skipped:
        adjusted[ticker] = 0.0   # 买不了，置 0（不生成买单）

    redist_log = [
        {
            "ticker":          t,
            "original_weight": buy_targets[t],
            "added_to_n":      len(buyable),
            "reason":          r,
        }
        for t, r in skipped.items()
    ]

    return adjusted, redist_log


# ── 计算订单差量 ──────────────────────────────────────────────────────────────
def calc_orders(
    target_weights: dict,
    strategy_capital: float,
    current_positions: dict,
    snapshots: dict,
    usd_hkd: float,
) -> list:
    """
    返回订单列表，每项为 dict：
      skip=False: {ticker, futu_code, side, qty, price, currency,
                   value_local, value_usd, note, skip}
      skip=True:  {ticker, futu_code, note, skip}
    """
    orders = []

    # 合并目标权重：目标中没有的当前持仓 → 目标权重设为 0（清仓）
    all_tickers = dict(target_weights)
    for futu_code in current_positions:
        ticker = from_futu_code(futu_code)
        if ticker not in all_tickers and ticker != CASH_COL:
            all_tickers[ticker] = 0.0

    for ticker, weight in all_tickers.items():
        if ticker == CASH_COL:
            continue

        futu_code = to_futu_code(ticker)
        snap = snapshots.get(futu_code)

        if snap is None:
            orders.append({"ticker": ticker, "futu_code": futu_code,
                           "note": "快照获取失败", "skip": True})
            continue

        if snap["suspension"]:
            orders.append({"ticker": ticker, "futu_code": futu_code,
                           "note": "已停牌", "skip": True})
            continue

        last_price = snap["last_price"]
        lot_size   = snap["lot_size"]
        hk         = is_hk(ticker)
        currency   = "HKD" if hk else "USD"

        if last_price <= 0:
            orders.append({"ticker": ticker, "futu_code": futu_code,
                           "note": "价格为零", "skip": True})
            continue

        # 目标持股数（向下取整到整手）
        target_usd = weight * strategy_capital
        if hk:
            target_local     = target_usd * usd_hkd
            target_shares_f  = target_local / last_price
        else:
            target_shares_f  = target_usd / last_price

        target_shares  = math.floor(target_shares_f / lot_size) * lot_size
        current_shares = current_positions.get(futu_code, 0)
        diff           = target_shares - current_shares

        if diff == 0:
            continue

        # 限价：买单用 ask，卖单用 bid
        if diff > 0:
            limit_price = snap["ask_price"]
            side = "BUY"
        else:
            limit_price = snap["bid_price"]
            side = "SELL"

        qty = abs(diff)

        if hk:
            value_local = qty * limit_price
            value_usd   = value_local / usd_hkd
        else:
            value_local = qty * limit_price
            value_usd   = value_local

        # 金额过小，跳过
        if value_usd < MIN_ORDER_USD:
            orders.append({"ticker": ticker, "futu_code": futu_code,
                           "note": f"金额过小 (${value_usd:.0f})", "skip": True})
            continue

        orders.append({
            "ticker":      ticker,
            "futu_code":   futu_code,
            "side":        side,
            "qty":         qty,
            "price":       limit_price,
            "currency":    currency,
            "value_local": value_local,
            "value_usd":   value_usd,
            "note":        "",
            "skip":        False,
        })

    return orders


# ── 打印调仓清单 ──────────────────────────────────────────────────────────────
def display_orders(
    run_data: dict,
    orders: list,
    strategy_capital: float,
    total_usd: float,
    usd_hkd: float,
    dry_run: bool,
    redist_log: list = None,
):
    regime   = run_data.get("regime", "?")
    signal   = run_data.get("rebal_signal", "?")
    run_time = run_data.get("run_time", "?")
    vol_sc   = run_data.get("vol_scale", 1.0)

    tag = "  [DRY RUN]" if dry_run else ""
    print()
    print("=" * 76)
    print(f"  富途调仓清单{tag}")
    print(f"  运行时间 : {run_time}")
    print(f"  制度     : {regime}   信号: {signal}   波动率缩放: {vol_sc:.4f}")
    print(f"  账户资产 : ${total_usd:,.2f} USD   策略资金: ${strategy_capital:,.2f} USD   USD/HKD: {usd_hkd:.3f}")
    print("=" * 76)

    active  = [o for o in orders if not o["skip"]]
    skipped = [o for o in orders if     o["skip"]]

    if not active:
        print("  （无需执行的订单）")
    else:
        # 先卖后买，方便阅读
        active_sorted = sorted(active, key=lambda o: (0 if o["side"] == "SELL" else 1, o["ticker"]))

        header = f"  {'#':>3}  {'方向':^4}  {'代码':<12}  {'数量':>7}  {'限价':>12}  {'金额(本币)':>13}  {'金额USD':>10}"
        print(header)
        print("  " + "-" * 72)

        for i, o in enumerate(active_sorted, 1):
            side_cn     = "卖出" if o["side"] == "SELL" else "买入"
            price_str   = f"{o['currency']} {o['price']:.3f}"
            local_str   = f"{o['currency']} {o['value_local']:>10,.0f}"
            usd_str     = f"${o['value_usd']:>8,.0f}"
            print(f"  {i:>3}  {side_cn:^4}  {o['ticker']:<12}  {o['qty']:>7,}  "
                  f"{price_str:>12}  {local_str:>13}  {usd_str:>10}")

        buy_usd  = sum(o["value_usd"] for o in active if o["side"] == "BUY")
        sell_usd = sum(o["value_usd"] for o in active if o["side"] == "SELL")
        print()
        print(f"  合计买入: ${buy_usd:,.0f} USD   合计卖出: ${sell_usd:,.0f} USD   净变动: ${buy_usd - sell_usd:+,.0f} USD")

    if skipped:
        print()
        skip_summary = ", ".join(f"{o['ticker']}({o['note']})" for o in skipped)
        print(f"  跳过 {len(skipped)} 只：{skip_summary}")

    # 权重再分配说明
    if redist_log:
        print()
        skip_w = sum(e["original_weight"] for e in redist_log)
        print(f"  [权重再分配] 以下 {len(redist_log)} 只无法买入，合计权重 {skip_w:.2%} 已按比例摊回至其余 {redist_log[0]['added_to_n']} 只标的：")
        for e in redist_log:
            print(f"    {e['ticker']:<12} 原权重 {e['original_weight']:.2%}  原因: {e['reason']}")

    print("=" * 76)


# ── 提交限价单 ────────────────────────────────────────────────────────────────
def submit_orders(trade_ctx, orders: list, trd_env):
    from futu import RET_OK, TrdSide, OrderType

    success, failed = 0, 0
    print()
    for o in orders:
        if o["skip"]:
            continue
        trd_side = TrdSide.BUY if o["side"] == "BUY" else TrdSide.SELL
        ret, data = trade_ctx.place_order(
            price      = round(o["price"], 3),
            qty        = o["qty"],
            code       = o["futu_code"],
            trd_side   = trd_side,
            order_type = OrderType.NORMAL,   # 限价单
            trd_env    = trd_env,
            remark     = "executor_v2",
        )
        if ret == RET_OK:
            order_id = data["order_id"].iloc[0]
            print(f"  OK  {o['side']:4s}  {o['ticker']:<12}  {o['qty']:>7,}  @ {o['price']:.3f}  订单号: {order_id}")
            success += 1
        else:
            print(f"  ERR {o['side']:4s}  {o['ticker']:<12}  失败: {data}")
            failed += 1

    print()
    print(f"  提交完成：成功 {success} 单，失败 {failed} 单")


# ── 模拟模式：用 yfinance 获取价格 ───────────────────────────────────────────
def get_snapshots_simulate(tickers: list, usd_hkd: float) -> dict:
    """
    --simulate 专用：直接用 yfinance 拉最新收盘价，返回与 get_snapshots 相同格式。
    港股 lot_size 从 yfinance info.lotSize 获取，失败则默认 100。
    """
    import yfinance as yf

    result = {}
    print(f"  [yfinance] 拉取 {len(tickers)} 只标的价格（可能需要 30-60 秒）...")

    # yfinance 批量下载
    yf_tickers = tickers  # HK 格式 "2722.HK" yfinance 直接支持
    raw = yf.download(yf_tickers, period="2d", auto_adjust=True, progress=False)

    # 取最新收盘价
    close = raw["Close"] if "Close" in raw.columns else raw
    last_prices = close.iloc[-1] if len(close) > 0 else {}

    for ticker in tickers:
        futu_code = to_futu_code(ticker)
        price = float(last_prices.get(ticker, 0)) if hasattr(last_prices, "get") else 0.0
        if price <= 0:
            # 单独补拉
            try:
                info = yf.Ticker(ticker).fast_info
                price = float(getattr(info, "last_price", 0) or 0)
            except Exception:
                price = 0.0

        lot_size = 1
        if is_hk(ticker):
            try:
                lot_size = int(yf.Ticker(ticker).info.get("lotSize", 100))
            except Exception:
                lot_size = 100

        result[futu_code] = {
            "last_price": price,
            "ask_price":  price,   # 模拟模式用收盘价代替 ask/bid
            "bid_price":  price,
            "suspension": price <= 0,
            "lot_size":   lot_size,
        }

    ok  = sum(1 for v in result.values() if v["last_price"] > 0)
    bad = len(result) - ok
    print(f"  成功: {ok} 只  |  获取失败(将跳过): {bad} 只")
    return result


# ── 主流程 ────────────────────────────────────────────────────────────────────
def main():
    args = parse_args()

    from futu import TrdEnv
    trd_env = TrdEnv.SIMULATE if args.paper else TrdEnv.REAL

    # 1. 读取最新运行结果
    run_data = get_latest_run()
    signal   = run_data.get("rebal_signal", "")

    if not args.force and signal not in TRIGGER_SIGNALS:
        print(f"[信号] 当前信号: [{signal}]，不触发调仓")
        print(f"       仅 {TRIGGER_SIGNALS} 触发。如需强制执行，加 --force 参数")
        sys.exit(0)

    target_weights = run_data.get("positions", {})

    # 2. 汇率
    print("[汇率] 获取 USD/HKD...")
    usd_hkd = get_usd_hkd_rate()
    print(f"       USD/HKD = {usd_hkd:.4f}")

    # ── 模拟模式（不连 OpenD）────────────────────────────────────────────────
    if args.simulate:
        print("[模拟] 离线模式，跳过 OpenD 连接")
        total_usd        = args.sim_assets
        strategy_capital = min(total_usd, STRATEGY_CAPITAL_CAP)
        current_positions = {}   # 假设空仓（全量买入）
        print(f"       假设账户总资产: ${total_usd:,.2f} USD")
        print(f"       策略资金:       ${strategy_capital:,.2f} USD"
              + (f"  （已封顶 ${STRATEGY_CAPITAL_CAP:,.0f}）"
                 if total_usd > STRATEGY_CAPITAL_CAP else ""))
        print(f"       假设当前持仓:   空仓（从零建仓）")

        target_tickers = [t for t in target_weights if t != CASH_COL]
        snapshots = get_snapshots_simulate(target_tickers, usd_hkd)

        adj_weights, redist_log = redistribute_weights(
            target_weights, snapshots, strategy_capital, usd_hkd
        )
        if redist_log:
            print(f"[再分配] {len(redist_log)} 只无法买入，权重已摊回至其余标的")

        orders = calc_orders(
            adj_weights, strategy_capital,
            current_positions, snapshots, usd_hkd,
        )
        display_orders(run_data, orders, strategy_capital, total_usd, usd_hkd,
                       dry_run=True, redist_log=redist_log)
        print("\n[模拟] 仅展示，不提交任何订单。")
        return

    # ── 真实模式（连接 OpenD）────────────────────────────────────────────────
    print("[连接] 富途 OpenD...")
    try:
        quote_ctx, trade_ctx = connect_futu()
    except Exception as e:
        print(f"[错误] 连接失败：{e}")
        print("       请确认富途 OpenD 已启动（127.0.0.1:11111）")
        sys.exit(1)

    try:
        # 4. 账户资产
        print("[账户] 查询总资产...")
        total_usd        = get_account_total_usd(trade_ctx, trd_env)
        strategy_capital = min(total_usd, STRATEGY_CAPITAL_CAP)
        print(f"       账户总资产: ${total_usd:,.2f} USD")
        print(f"       策略资金:   ${strategy_capital:,.2f} USD"
              + (f"  （已封顶 ${STRATEGY_CAPITAL_CAP:,.0f}，超出部分不参与策略）"
                 if total_usd > STRATEGY_CAPITAL_CAP else ""))

        # 5. 当前持仓
        print("[持仓] 查询当前持仓...")
        current_positions = get_current_positions(trade_ctx, trd_env)
        print(f"       当前持有 {len(current_positions)} 只标的")

        # 6. 价格快照（目标 + 当前持仓 取并集）
        target_tickers = [t for t in target_weights if t != CASH_COL]
        futu_codes_set = set(to_futu_code(t) for t in target_tickers)
        futu_codes_set.update(current_positions.keys())
        futu_codes = list(futu_codes_set)

        print(f"[报价] 拉取 {len(futu_codes)} 只标的快照...")
        snapshots = get_snapshots(quote_ctx, futu_codes)
        print(f"       成功获取 {len(snapshots)} 只")

        # 7. 权重再分配 + 计算差量订单
        adj_weights, redist_log = redistribute_weights(
            target_weights, snapshots, strategy_capital, usd_hkd
        )
        if redist_log:
            print(f"[再分配] {len(redist_log)} 只无法买入，权重已摊回至其余标的")

        orders = calc_orders(
            adj_weights, strategy_capital,
            current_positions, snapshots, usd_hkd,
        )

        # 8. 显示清单
        display_orders(run_data, orders, strategy_capital, total_usd, usd_hkd,
                       args.dry_run, redist_log=redist_log)

        active_orders = [o for o in orders if not o["skip"]]
        if not active_orders:
            print("\n无有效订单，退出。")
            sys.exit(0)

        if args.dry_run:
            print("\n[DRY RUN] 不提交真实订单，退出。")
            sys.exit(0)

        # 9. 人工确认
        print()
        confirm = input("确认下单？(y=全部执行 / n=取消)：").strip().lower()
        if confirm != "y":
            print("已取消，未提交任何订单。")
            sys.exit(0)

        # 10. 提交
        submit_orders(trade_ctx, orders, trd_env)

    finally:
        quote_ctx.close()
        trade_ctx.close()


if __name__ == "__main__":
    main()
