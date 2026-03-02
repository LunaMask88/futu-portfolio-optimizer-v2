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
TOP_N            = 30         # 多因子预筛选候选池
MAX_HOLDINGS     = 20         # 最终持仓股票数上限
MIN_WEIGHT       = 0.005      # 单股最小仓位
MIN_DATA_DAYS    = 200        # 最少数据天数
CASH_COL         = "CASH"
CASH_VOL         = 1e-5
PRED_WINDOW      = 60         # 价格趋势预测窗口
BLEND_ALPHA      = 0.4        # 预测收益混合比例
EVAL_WINDOWS     = [90, 180, 360, 720, 1260]
MARKET_CAP_MIN   = 1_000_000_000

CACHE_FILE       = os.path.join(_BASE, "universe_price_cache_v2.csv")
TICKER_CACHE_FILE= os.path.join(_BASE, "largecap_tickers_cache.json")  # 复用V1 ticker 缓存
CACHE_MAX_HOURS  = 24
TICKER_CACHE_DAYS= 7
BATCH_SIZE       = 150
UNIVERSE_SIZE    = 500

RANK_W_SHARPE    = 0.4
RANK_W_ANNUAL    = 0.4
RANK_W_DRAWDOWN  = 0.2

# 强制纳入候选池
FORCE_INCLUDE    = ["GLD", "QQQ", "SPY", "MARUY", "ITOCY"]

# ─── V2 新增参数 ────────────────────────────────────────────────────
# 交易成本
COST_LISTED_BPS  = 10        # 主板双边 0.10%
COST_OTC_BPS     = 150       # OTC双边 1.50%

# 权重上限（V1=0.25，V2 更严格）
MAX_WEIGHT_V2    = 0.10      # 主板单票上限
MAX_WEIGHT_OTC   = 0.05      # OTC单票上限

# 流动性过滤
MIN_ADV_USD      = 1_000_000  # 日均成交额 >$100万

# OOS 设置
OOS_DAYS         = 126       # 最近6个月锁定OOS

# 参数敏感性测试网格
SENSITIVITY_LOOKBACKS = [189, 252, 315]   # 约±25%扰动
SENSITIVITY_TOP_N     = [25, 30, 35]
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

# 制度混合权重：四制度（bull/bear × 高/低波动率）
VIX_THRESH_BULL = 25    # 牛市高低波分界（VIX < 25 = 低波）
VIX_THRESH_BEAR = 30    # 熊市高低波分界（VIX >= 30 = 高波）

REGIME_BLENDS = {
    'bull_lv': {"预测增强": 0.40, "分散增强": 0.35, "最大分散化": 0.25},  # 牛低波：进攻
    'bull_hv': {"最大分散化": 0.40, "分散增强": 0.35, "等权重": 0.25},    # 牛高波：防守进攻
    'bear_lv': {"最小波动":  0.35, "风险平价":  0.35, "HRP层次RP":  0.30}, # 熊低波：防御
    'bear_hv': {"最小波动":  0.40, "CVaR最小化": 0.30, "HRP层次RP": 0.30}, # 熊高波：极度防御
    # 向后兼容旧版 regime 字符串（无VIX数据时）
    'bull':    {"预测增强": 0.40, "分散增强": 0.35, "最大分散化": 0.25},
    'bear':    {"最小波动":  0.35, "风险平价":  0.35, "HRP层次RP":  0.30},
}

# ─── 改进2：动态风险目标 ───────────────────────────────────────────
VOL_TARGET    = 0.18   # 目标年化波动率 18%
VOL_LOOKBACK  = 21     # 估算实现波动率回溯天数
VOL_SCALE_MAX = 1.5    # 最大放大倍数（防止过度杠杆）
VOL_SCALE_MIN = 0.4    # 最小缩放倍数（防止完全清仓）

# ─── 改进3：回撤熔断 ──────────────────────────────────────────────
DD_THRESHOLD  = -0.10  # 触发熔断：从近期高点回撤 -10%
DD_RECOVERY   = -0.05  # 解除熔断：回撤收窄至 -5%
DD_SCALE      = 0.5    # 熔断期间股票仓位缩放系数

# ─── 改进4：盈利质量过滤 ──────────────────────────────────────────
QUALITY_CACHE_DAYS = 7
QUALITY_CACHE_FILE = os.path.join(_BASE, "quality_cache.json")

# ─── 改进5：Walk-Forward 参数 ─────────────────────────────────────
WF_TRAIN_YEARS = 5     # 训练窗口（年）
WF_TEST_YEARS  = 1     # 测试窗口（年）


# ─── 改进6：Fourier 周期预测 ──────────────────────────────────────
CYCLIC_PERIODS      = (63, 126, 252)  # 季度 / 半年 / 年度
CYCLIC_RIDGE_ALPHA  = 0.5             # L2 惩罚系数（越大越保守，压制弱周期）
CYCLIC_EXP_HALFLIFE = 252             # 指数时间加权半衰期（交易日，约1年）
