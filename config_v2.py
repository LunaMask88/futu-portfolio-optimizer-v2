"""
Futu Portfolio Optimizer V2 — 统一配置
======================================
所有参数集中管理，V1 参数全部保留，新增 V2 鲁棒性改进参数。
"""

import os

# ─── 目录 ──────────────────────────────────────────────────────────
_BASE        = os.path.dirname(os.path.abspath(__file__))
HISTORY_DIR  = os.path.join(_BASE, "run_history_v2")

# ─── V1 原有参数（保持不变）────────────────────────────────────────
RISK_FREE_RATE   = 0.045      # 年化无风险利率
DATA_YEARS       = 5          # 历史数据下载年限
LOOKBACK_DAYS    = 252        # 权重优化窗口（1年）
TOP_N            = 60         # 多因子预筛选候选池（美港合并竞争）
MAX_HOLDINGS     = 25         # 最终持仓股票数上限
MIN_WEIGHT       = 0.005      # 单股最小仓位
MIN_DATA_DAYS    = 200        # 最少数据天数
CASH_COL         = "CASH"
CASH_VOL         = 1e-5
PRED_WINDOW      = 60         # 价格趋势预测窗口
BLEND_ALPHA      = 0.4        # 预测收益混合比例
EVAL_WINDOWS     = [90, 180, 360, 720, 1260]  # 非重叠段边界（天）：[0-90],[90-180],[180-360],[360-720],[720-1260]
MARKET_CAP_MIN   = 1_000_000_000       # 美股市值下限（USD）
HK_MARKET_CAP_MIN= 10_000_000_000     # 港股市值下限（HKD 100亿）

CACHE_FILE           = os.path.join(_BASE, "universe_price_cache_v2.csv")
TICKER_CACHE_FILE    = os.path.join(_BASE, "largecap_tickers_cache.json")
HK_TICKER_CACHE_FILE = os.path.join(_BASE, "hk_tickers_cache.json")
CACHE_MAX_HOURS      = 20   # 必须 < 24h，确保次日 09:00 run 时缓存已过期，会重新下载前日收盘数据
TICKER_CACHE_DAYS    = 7
BATCH_SIZE           = 150
UNIVERSE_SIZE        = 500

RANK_W_SHARPE        = 0.35   # 绝对夏普比率
RANK_W_ANNUAL        = 0.20   # 绝对年化收益
RANK_W_DRAWDOWN      = 0.15   # 回撤控制
RANK_W_SHARPE_VS_SPY = 0.125  # 夏普超额 vs SPY
RANK_W_ANNUAL_VS_SPY = 0.125  # 年化超额 vs SPY
# softmax 动态温度参数
# 当策略评分高度分散（CV 大，有明显最优策略）时自动降温 → 权重向最优策略集中
# 当策略评分接近（CV 小，无明显优劣）时升温 → 权重均匀分摊
# 计算公式：temp = clip(SOFTMAX_TEMP_BASE × exp(-SOFTMAX_TEMP_DECAY × CV), MIN, MAX)
SOFTMAX_TEMP         = 1.2    # 保留用于兼容旧代码（apply_regime_boost 已改为动态）
SOFTMAX_TEMP_BASE    = 1.5    # 基准温度（CV → 0 时的上限）
SOFTMAX_TEMP_DECAY   = 0.5    # CV 每增加 1，温度衰减至 e^-0.5 ≈ 60%
SOFTMAX_TEMP_MIN     = 0.5    # 最低温度（信号极强时，防止过度集中）
SOFTMAX_TEMP_MAX     = 2.0    # 最高温度（信号极弱时，防止无意义均匀分摊）
MAX_STRATEGY_WEIGHT  = 0.25   # 集成中单策略混合权重上限（防止单策略主导）

# 历史评分时间衰减（_composite_score 中历史段 √T 权重乘以 exp(-age/HALFLIFE)）
# 半衰期 504 交易日 ≈ 2年：近 90 天权重 ≈ 0.91，5 年前权重 ≈ 0.14
SCORE_DECAY_HALFLIFE = 504    # 历史评分时间衰减半衰期（交易日）

# ─── V2.3 扩展候选池（2026-05-10）─────────────────────────────────
# 在原40只美港股基础上，新增债券/防御板块/因子/小盘/航天ETF共17只：
# - 债券ETF提供熊市对冲；防御板块降低MDD；因子ETF捕捉市场风格；
# - 小盘/航天ETF暴露高增长赛道（类RKLB，但分散化风险）
# 回测效果：1年+57.2%/Sharpe 2.83，2年+44.1%/1.62，2026 YTD+24.5%
EXTRA_ETFS = [
    "TLT", "IEF",                        # 长/中期美债ETF
    "XLP", "XLU", "XLV", "XLE",          # 防御板块：消费/公用/医疗/能源
    "SPMO", "MTUM", "USMV", "QUAL",      # 因子ETF：动量/低波/质量
    "IWM", "IWO",                        # 小盘/小盘成长
    "ROKT", "ARKX", "XAR", "UFO", "ARKQ", # 航天/太空科技
]

# 强制纳入候选池（绕过流动性/质量过滤，直接加入多因子筛选候选池）
FORCE_INCLUDE    = ["GLD", "QQQ", "SPY", "MARUY", "ITOCY"] + EXTRA_ETFS

# 强制排除黑名单（壳股、数据异常、流动性极差）
FORCE_EXCLUDE: set = {
    "1757.HK",   # Global Chinese Business Club（壳股重组，成交量长期为零后爆炒）
}

# ─── V2 新增参数 ────────────────────────────────────────────────────
# 交易成本
COST_LISTED_BPS  = 10        # 美股主板双边 0.10%
COST_OTC_BPS     = 150       # OTC双边 1.50%
COST_HK_BPS      = 20        # 港股双边 0.20%（印花税0.1% + 经纪费）

# 权重上限（V1=0.25，V2 更严格）
MAX_WEIGHT_V2    = 0.10      # 主板单票上限
MAX_WEIGHT_OTC   = 0.05      # OTC单票上限

# 流动性过滤
MIN_ADV_USD      = 1_000_000   # 美股日均成交额下限（USD 100万）
MIN_ADV_HKD      = 10_000_000  # 港股日均成交额下限（HKD 1000万 ≈ USD 128万）
HK_ZERO_VOL_MAX  = 0.20        # 港股过去252天中零成交日比例上限（>20%视为壳股/仙股，排除）

# OOS 设置
OOS_DAYS         = 126       # 最近6个月锁定OOS

# 参数敏感性测试网格
SENSITIVITY_LOOKBACKS = [189, 252, 315]   # 约±25%扰动
SENSITIVITY_TOP_N     = [35, 40, 45]   # 围绕新 TOP_N=40 做±25%扰动
SENSITIVITY_GAMMAS    = [0.2, 0.3, 0.4]

# 制度判断
REGIME_MA_DAYS    = 200      # SPY 200日均线
REGIME_CONFIRM_DAYS = 3      # 连续N日同向才确认切换，防单日假突破

# OTC 股票集合（流动性差，单票上限5%）
OTC_TICKERS = {
    "MARUY", "ITOCY", "ENGIY", "NEMCL", "CMCLF",
    "MARUF", "GMBXF", "SMEGF", "MSBHF", "ZIJMF",
    "ATEYY", "SMERY", "MTSUY", "MITSY", "ZIJMY", "MIELY",
}

# 黄金相关标的集合（ETF + 主要矿商）
GOLD_TICKERS = {
    "GLD", "IAU", "GDX", "GDXJ",                        # 黄金/矿商ETF
    "NEM", "NEMCL", "AEM", "AU", "GOLD",                 # 四大金矿
    "ZIJMF", "ZIJMY",                                    # 紫金矿业
    "KGC", "AGI", "WPM", "FNV", "RGLD", "PAAS",         # 其他金矿/流媒体
}

# 集群集中度上限（单票上限之外的组合层约束）
GOLD_CLUSTER_MAX = 0.15   # 黄金相关标的总仓位上限 15%
OTC_CLUSTER_MAX  = 0.25   # OTC 标的总仓位上限 25%
HK_CLUSTER_MAX   = 0.10   # 港股（.HK）全局上限（fallback；被 HK_CAP_PER_STRATEGY 覆盖时不生效）

# 策略级别港股仓位上限（2026-05-12 回测验证：动量受益于港股，分散化策略被拖累）
# 未列出策略 → 默认 0.0（不持港股）
HK_CAP_PER_STRATEGY = {
    "横截面动量": 0.30,   # 动量选港股有效，30% 时 10Y 年化 +21.05%（vs 全局10%时 +15.77%）
    "制度集成":   0.20,   # 含动量成分，中间值
}

# 制度混合权重：四制度（bull/bear × 高/低波动率）
VIX_THRESH_BULL = 25    # 牛市高低波分界（VIX < 25 = 低波）
VIX_THRESH_BEAR = 30    # 熊市高低波分界（VIX >= 30 = 高波）

# 制度自适应加成系数：综合评分 × boost → softmax → 全7策略混合权重
# 系数 > 1.0 = 该制度下偏好此策略；< 1.0 = 压制
# 进攻型（最大分散化/收缩最大分散）牛市加成；防御型（HRP/风险平价/最小波动）熊市加成
# 反转分散化在熊市/高波加成（均值回归信号在下跌后更有效）
# 横截面动量在牛市低波加成最高（趋势延续），熊市高波压制（动量崩溃风险）
REGIME_BOOST = {
    'bull_lv': {   # 牛市低波：进攻 + 动量最强
        "最大分散化":  1.5, "收缩最大分散": 1.4,
        "HRP层次RP":  0.7, "风险平价":   0.6,
        "最小波动":   0.5, "反转分散化":  0.8,
        "横截面动量":  2.2,
    },
    'bull_hv': {   # 牛市高波：均衡偏稳，动量有效但需控制
        "最大分散化":  1.2, "收缩最大分散": 1.2,
        "HRP层次RP":  1.1, "风险平价":   1.0,
        "最小波动":   1.0, "反转分散化":  1.0,
        "横截面动量":  1.3,
    },
    'bear_lv': {   # 熊市低波：防御，动量反转风险上升
        "最大分散化":  0.7, "收缩最大分散": 0.7,
        "HRP层次RP":  1.5, "风险平价":   1.4,
        "最小波动":   1.2, "反转分散化":  1.3,
        "横截面动量":  0.7,
    },
    'bear_hv': {   # 熊市高波：极度防御，动量崩溃风险高
        "最大分散化":  0.5, "收缩最大分散": 0.5,
        "HRP层次RP":  1.4, "风险平价":   1.3,
        "最小波动":   1.6, "反转分散化":  1.6,
        "横截面动量":  0.5,
    },
    # 向后兼容旧版无 VIX 数据的二制度字符串
    'bull': {
        "最大分散化":  1.5, "收缩最大分散": 1.4,
        "HRP层次RP":  0.7, "风险平价":   0.6,
        "最小波动":   0.5, "反转分散化":  0.8,
        "横截面动量":  2.2,
    },
    'bear': {
        "最大分散化":  0.7, "收缩最大分散": 0.7,
        "HRP层次RP":  1.5, "风险平价":   1.4,
        "最小波动":   1.2, "反转分散化":  1.3,
        "横截面动量":  0.7,
    },
}

# ─── 改进2：单向动态风险目标（V3：仅高波降仓，不加杠杆，现金享短债票息）───
VOL_TARGET    = 0.18   # 目标年化波动率 18%
VOL_LOOKBACK  = 63     # 估算实现波动率回溯天数（约 3 个月）
VOL_SCALE_MAX = 1.0    # 不加杠杆
VOL_SCALE_MIN = 0.50   # 极端高波时最低降至 50% 风险仓位，其余配置现金/短债 ETF

# ─── V3 组合约束：市场暴露上限与换手缓冲区 ─────────────────────────
HK_MARKET_CAP_WEIGHT  = 0.25   # 港股总仓位上限（防止高波港股在动量策略扎堆）
OTC_MARKET_CAP_WEIGHT = 0.10   # OTC 粉单总仓位上限（高冲击成本约束）
HOLDING_BUFFER_RANK   = 35     # 换手缓冲区：已有持仓跌出 Top 35 才卖出

# ─── 改进3：回撤熔断 ──────────────────────────────────────────────
DD_THRESHOLD  = -0.10  # 触发熔断：从近期高点回撤 -10%
DD_RECOVERY   = -0.05  # 解除熔断：回撤收窄至 -5%
DD_SCALE      = 0.5    # 熔断期间股票仓位缩放系数

# ─── 改进4：盈利质量过滤 ──────────────────────────────────────────
QUALITY_CACHE_DAYS = 7
QUALITY_CACHE_FILE = os.path.join(_BASE, "quality_cache.json")

# ─── 反拥挤因子（机构持仓比例，TTL 同质量缓存）────────────────────
CROWD_CACHE_FILE = os.path.join(_BASE, "crowd_cache.json")
CROWD_CACHE_DAYS = 7

# ─── 动量 IC 熔断 ──────────────────────────────────────────────────
MOMENTUM_IC_LOOKBACK  = 90    # 计算 IC 的回溯天数
MOMENTUM_IC_FORWARD   = 21    # 前向收益窗口（约1个月）
MOMENTUM_IC_THRESHOLD = 0.03  # IC 低于此值开始线性降低动量加成
MOMENTUM_IC_FLOOR     = -0.05 # IC 低于此值触发最低加成
MOMENTUM_IC_MIN_BOOST = 1.0   # 最低加成（等效于无制度偏好）

# ─── RPW：滚动绩效权重（Rolling Performance Weight）────────────────
# 用各策略近 63 天已实现夏普动态调整 REGIME_BOOST，与静态表加权混合。
# 核心思想：近期表现好的策略自动获得更高权重，适应市场状态变化。
RPW_ROLL_WIN     = 63    # 滚动窗口（交易日，约3个月）
RPW_STATIC_BLEND = 0.50  # 静态 REGIME_BOOST 占比（其余为滚动绩效驱动）
RPW_BOOST_MIN    = 0.30  # 滚动 boost 最低值（防止策略被完全压制）
RPW_BOOST_MAX    = 2.50  # 滚动 boost 最高值（防止单策略主导）

# ─── OPT-1：混合动量参数 ──────────────────────────────────────────
# 混合 12m 与 3m 动量信号，3m 对 V 型反弹响应更快；0 = 纯12m原始动量
MOM_BLEND_SHORT  = 0.30  # 3月动量权重（12月动量权重 = 1 - MOM_BLEND_SHORT）

# ─── OPT-3：IS窗口条件夏普驱动动态boost参数 ─────────────────────
# 在训练窗口内按制度分组计算各策略条件夏普，归一化后与静态REGIME_BOOST混合
WF_MIN_REGIME_DAYS   = 20   # IS窗口内某制度的最少天数（低于此则跳过该制度）
WF_BOOST_MIN         = 0.30 # 动态boost最低值（制度内最差策略的乘数下限）
WF_BOOST_MAX         = 2.50 # 动态boost最高值（制度内最优策略的乘数上限）
WF_BOOST_STATIC_BLEND = 0.30 # 静态REGIME_BOOST占比（其余70%为条件夏普驱动）

# ─── RSP 广度过滤（第4层 boost 调节）────────────────────────────────
# RSP（等权 S&P 500）vs SPY 滚动63日相对收益 Z-score 衡量市场广度。
# z < RSP_BREADTH_EXIT_Z → 广度收窄（mega-cap 主导），自动降进攻升防御。
RSP_ROLL_WIN       = 63     # 滚动相对收益窗口（约3个月）
RSP_ZSCORE_WIN     = 252    # Z-score 滚动窗口（约1年）
RSP_BREADTH_EXIT_Z = -1.5   # 广度 z < 此值触发防御调节
RSP_OFFENSIV_MULT  = 0.55   # 进攻性策略在广度不足时的权重乘数（横截面动量/最大分散化等）
RSP_DEFENSIV_MULT  = 1.45   # 防御性策略在广度不足时的权重乘数（最小波动/风险平价）

# ─── 仓位漂移触发 ──────────────────────────────────────────────────
# 最终集成仓位相对上次调仓日的单边换手率 ≥ 该阈值时，触发 drift 调仓信号
# 单边换手率 = sum(|w_new - w_old|) / 2
# 15% 约等于 3 只 5% 仓位的标的全换；低于 10% 日常漂移较多、噪音大
REBAL_DRIFT_THRESHOLD = 0.15

# ─── 改进5：Walk-Forward 参数 ─────────────────────────────────────
WF_TRAIN_YEARS = 5     # 训练窗口（年）
WF_TEST_YEARS  = 1     # 测试窗口（年）


# ─── 改进7：EWMA 协方差矩阵 ───────────────────────────────────────
EWMA_HALFLIFE   = 63   # EWMA协方差半衰期（交易日，约3个月）；近期数据权重约3×历史

# ─── 改进6：Fourier 周期预测 ──────────────────────────────────────
CYCLIC_PERIODS      = (63, 126, 252)  # 季度 / 半年 / 年度
CYCLIC_RIDGE_ALPHA  = 0.5             # L2 惩罚系数（越大越保守，压制弱周期）
CYCLIC_EXP_HALFLIFE = 252             # 指数时间加权半衰期（交易日，约1年）
