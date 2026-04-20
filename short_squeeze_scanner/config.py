# ============================================================
# Short Squeeze Scanner - 用户配置文件
# 根据自身需求修改以下参数
# ============================================================

# ── 资金管理 ─────────────────────────────────────────────────
TOTAL_CAPITAL    = 10_000    # 总资金 (USD)
RISK_PER_TRADE   = 0.02      # 每笔风险比例 (1% = 0.01, 2% = 0.02)
ATR_STOP_MULT    = 1.5       # 止损 = 入场价 - ATR × 此倍数
ATR_PERIOD       = 14        # ATR 计算周期 (天)

# ── 扫描过滤条件 ──────────────────────────────────────────────
MIN_SCORE        = 50        # 最低综合评分 (0-100), 低于此不显示
MIN_SHORT_FLOAT  = 10.0      # 最低 Short Float %
MIN_DAYS_COVER   = 2.0       # 最低 Days to Cover (天)
MIN_VOL_RATIO    = 1.2       # 最低量比 (今日成交量 / 20日均量)

# ── 胜率优化过滤器 ────────────────────────────────────────────
# 要求以下 4 个强信号维度中至少 N 个同时触发，才产生交易信号：
#   1. Short Float ≥ 20%
#   2. Days to Cover ≥ 5 天
#   3. 成交量比率 ≥ 2.5x
#   4. 突破20日高点 + 放量确认
REQUIRE_MULTI_SIGNAL  = False # True = 开启多维共振过滤
MIN_STRONG_SIGNALS    = 2     # 至少触发几个强信号 (建议 2)

# 仅在大盘（SPY）站上 20日均线时做多
# 熊市环境下即使信号强烈也不开仓
MARKET_REGIME_FILTER  = False # True = 开启市场环境过滤

# ── 显示设置 ──────────────────────────────────────────────────
SHOW_TOP_N       = 5         # 详细交易建议显示前 N 名
HISTORY_PERIOD   = "1y"      # 历史数据回溯期（1y 支持 MA200 计算，约 252 个交易日）

# ── Finviz 动态筛选器 ─────────────────────────────────────────
# True = 每次扫描前从 Finviz 实时拉取 watchlist（忽略下方 WATCHLIST）
# False = 使用下方手动维护的 WATCHLIST
USE_FINVIZ_SCREENER  = True

FINVIZ_SHORT_FLOAT   = 15    # 最低 Short Float %（支持: 5/10/15/20/25/30）
FINVIZ_MIN_PRICE     = 1.0   # 最低股价 ($)
FINVIZ_MAX_PRICE     = 200.0 # 最高股价 ($)
FINVIZ_MIN_AVG_VOL   = 500   # 最低日均成交量（千股，500 = 50万股）
FINVIZ_MAX_RESULTS   = 100   # 最多拉取标的数量

# ── 监控列表 ──────────────────────────────────────────────────
# USE_FINVIZ_SCREENER = False 时使用此列表；或作为 Finviz 失败时的备用
WATCHLIST = [
    # 传统高做空 / meme 股
    "GME", "AMC", "BB", "NOK", "SNDL",
    # 健康 / 医疗科技（高做空）
    "HIMS", "TDOC", "TALK",
    # 高波动 EV / 航天 / eVTOL
    "SPCE", "LCID", "RIVN", "GOEV", "ACHR", "JOBY",
    # 生物科技（高做空）
    "NVAX", "SAVA", "OCGN", "SENS", "PRAX",
    # 科技 / 金融科技
    "PLTR", "HOOD", "OPEN", "SKLZ", "DKNG", "UPST", "AFRM",
    # 消费 / 零售（高做空）
    "BYND", "CVNA", "W", "RKT",
    # 半导体 / 清洁能源（高做空）
    "WOLF", "STEM", "ARRY",
    # 其他热门做空标的
    "MVIS", "CLOV", "ATER", "SMCI",
    # 量子计算 / 新兴科技（高做空）
    "IONQ", "ARQQ", "QBTS", "RGTI",
    # 中概股 ADR（高波动）
    "FUTU", "TIGR", "MOMO",
]
