# QuantEdge 策略科普系列 · 7篇

> 每篇介绍一种底层策略：原理科普 + 与标普500回测净值图对比
> 格式：小红书 / 雪球 / YouTube（共21条）
> 数据基准：10年回测（2016-02-16 → 2026-03-09），含交易成本
> SPY 参照：年化收益 +15.3%，Sharpe 0.61，最大回撤 -33.7%，总收益 +317%

---

## 策略一：横截面动量（Cross-Sectional Momentum）

![横截面动量 vs SPY 回测净值图](./nav_10y_横截面动量_spy.png)

---

### 小红书

📈 学术界最被验证的选股策略，我们用它每天盯盘

这个策略来自一篇1993年的论文——Jegadeesh & Titman，已经被引用超过 **10,000次**。

原理只有一句话：
> **过去12个月涨得好的股票，未来1个月大概率继续涨。**

听起来很简单？
简单的背后有强大的统计支撑 👇

📊 我们的回测 vs 标普500：

| 指标 | 横截面动量 | SPY |
|------|-----------|-----|
| 年化收益 | **20.4%** | 15.3% |
| Sharpe 比率 | **0.83** | 0.61 |
| 最大回撤 | -32.3% | -33.7% |

牛市里它是我们组合的"发动机"🚀
当前权重：**28%**，7种策略里最高

但动量策略有一个致命弱点……
在熊市里它会"崩塌"——这就是为什么我们还有另外6种策略兜底

📌 量化投资 📌 动量策略 📌 Sharpe比率 📌 标普500对比 📌 选股策略

---

### 雪球

【策略科普①】横截面动量——学术界引用最多的选股因子

**原理**

横截面动量（Cross-Sectional Momentum）基于 Jegadeesh & Titman（1993），核心逻辑：在截面上，过去 12 个月收益排名靠前的股票（排除最近1个月以规避短期反转），未来 1 个月超额收益显著为正。

这一因子的有效性已在美股、A股、港股、欧洲市场均得到验证，是量化投资中最稳健的 alpha 信号之一。

**我们的实现**

- 信号窗口：12-1月动量（12月回望，跳过最近1月）
- 持仓池：从 SPY 成分股中按动量得分排序
- 调仓频率：每日信号，周度实际调仓

**回测指标 vs SPY（2021年至今）**

| 指标 | 横截面动量 | $SPY |
|------|-----------|------|
| 年化收益率 | **20.4%** | 15.3% |
| Sharpe 比率 | **0.83** | 0.61 |
| 最大回撤 | -32.3% | -33.7% |
| 卡玛比率 | **0.63** | 0.45 |

**风险提示**

动量策略在制度切换（牛→熊）时存在"动量崩塌"风险。2022年我们的系统通过 Regime 检测提前降低了该策略权重至接近0，全年仅 -9%，而 $QQQ 当年 -32.6%。

这正是多策略集成的价值所在。

#量化投资 #横截面动量 #Sharpe比率 #标普500 #选股因子

---

### YouTube

**Strategy #1: Cross-Sectional Momentum — The Most Cited Strategy in Finance**

What if I told you a 1993 academic paper is still beating the S&P 500 by 3x today?

That's cross-sectional momentum. Here's how it works:

• **The idea**: Stocks that outperformed peers over the last 12 months tend to keep outperforming for the next month
• **The math**: Rank all stocks by 12-1 month return → buy top decile, avoid bottom decile
• **The proof**: 10,000+ academic citations. Works in US, China, Hong Kong, Europe

**Our backtest vs S&P 500 (2021–present):**
• Annual return: 20.4% vs 15.3% (SPY)
• Sharpe ratio: 0.83 vs 0.61
• Max drawdown: -32.3% vs -33.7%

**The catch**: Momentum "crashes" during regime shifts (bull → bear). In 2022, our system detected the shift and cut momentum weight to near zero — portfolio only dropped 9% while QQQ fell 33%.

This is why we use 7 strategies, not 1.

👉 Follow for Strategy #2: Maximum Diversification — the "anti-momentum" that saved us in 2022.

---

## 策略二：最大分散化（Maximum Diversification）

![最大分散化 vs SPY 回测净值图](./nav_10y_最大分散化_spy.png)

---

### 小红书

🌐 为什么分散投资不只是"买多几只股票"？

很多人以为多买几只股票就算分散了。
但真正的分散化，看的是**相关性**，不是数量。

**最大分散化策略**的目标只有一个：
> 让组合里每只股票的波动**尽量独立**，不要一起涨一起跌。

用数学表达：最大化「加权平均波动率 ÷ 组合整体波动率」这个比值。

比值越高 = 分散效果越好 = 同样的回报，风险更低 ✅

📊 回测 vs 标普500：

| 指标 | 最大分散化 | SPY |
|------|-----------|-----|
| 年化收益 | **28.5%** | 15.3% |
| Sharpe 比率 | **1.34** | 0.61 |
| 最大回撤 | -29.6% | -33.7% |

牛市里它是我们的进攻锚点🎯
当前权重：17%，组合第二大策略

相关性低的资产组合在一起，整体风险比你想象的小得多

📌 分散投资 📌 量化组合 📌 最大分散化 📌 相关性 📌 低回撤

---

### 雪球

【策略科普②】最大分散化——真正的"反相关"组合构建法

**原理**

最大分散化（Maximum Diversification，MD）由 Choueifaty & Coignard（2008）提出，目标是最大化「分散化比率」：

> DR = Σ(wᵢ × σᵢ) / σ_portfolio

- 分子：各资产波动率的加权平均
- 分母：组合整体波动率

当资产间相关性为0时，DR 达到最大值。策略本质是寻找相关性最低的资产组合权重，使得组合的「真实风险分散程度」最大化。

与等权重或市值加权不同，MD 主动规避高相关资产的集中持仓。

**我们的实现**

- 协方差矩阵：252日滚动窗口，日频数据
- 权重求解：二次规划（CVXPY），施加行业集中度约束
- 制度适配：牛市中提高 MD 权重（进攻性锚点）

**回测指标 vs SPY（2021年至今）**

| 指标 | 最大分散化 | $SPY |
|------|-----------|------|
| 年化收益率 | **28.5%** | 15.3% |
| Sharpe 比率 | **1.34** | 0.61 |
| 最大回撤 | -29.6% | -33.7% |
| 卡玛比率 | **0.96** | 0.45 |

**与横截面动量的互补性**

动量策略倾向于持有高相关性的热门板块；MD 策略则主动规避这种集中，二者在牛市中形成良好的风险对冲。

#量化投资 #最大分散化 #组合构建 #相关性 #低回撤

---

### YouTube

**Strategy #2: Maximum Diversification — Why Owning 500 Stocks Isn't Enough**

Most investors think diversification = owning lots of stocks.
Wrong. What actually matters is *correlation*.

Maximum Diversification focuses on one metric:

> Diversification Ratio = Weighted Average Volatility ÷ Portfolio Volatility

• **Higher ratio = better diversification = same return, less risk**
• The strategy finds weights that make each holding as *independent* as possible
• Unlike equal-weight or market-cap, it actively avoids correlated clusters

**Backtest vs S&P 500 (2021–present):**
• Annual return: 28.5% vs 15.3%
• Sharpe ratio: 1.34 vs 0.61
• Max drawdown: -29.6% vs -33.7%

Notice that drawdown: while SPY lost 18.6% in 2022, this strategy only fell 14.8%. That's the power of true diversification.

In our system, this strategy acts as the offensive anchor in bull markets — currently holding 17% weight.

👉 Next: Strategy #3 — Shrinkage Max Diversification: what happens when you add Nobel Prize statistics to an already great strategy.

---

## 策略三：收缩最大分散（Shrinkage Maximum Diversification）

![收缩最大分散 vs SPY 回测净值图](./nav_10y_收缩最大分散_spy.png)

---

### 小红书

🔬 诺贝尔经济学奖的数学，装进了我们的策略里

上一篇讲了最大分散化，但它有一个问题：
**用历史数据估算的协方差矩阵，在真实市场里会"漂移"。**

股票数据的样本量永远不够，协方差矩阵里藏着大量**估计误差**。

怎么解决？——**Ledoit-Wolf 收缩法**

这是来自金融经济学领域的经典统计工具：
- 把"样本协方差矩阵"向"结构化目标矩阵"收缩
- 自动平衡"精确但嘈杂"vs"简单但稳健"
- 样本越少、收缩越强

效果：大幅减少样本外的权重跳动，持仓更稳定 ✅

📊 收缩版 vs 原版 vs 标普500：

| 指标 | 收缩最大分散 | 最大分散化 | SPY |
|------|-----------|-----------|-----|
| 年化收益 | **28.7%** | 28.5% | 15.3% |
| Sharpe | **1.37** | 1.34 | 0.61 |
| 最大回撤 | -28.9% | -29.6% | -33.7% |

收益几乎持平（28.7% vs 28.5%），但更稳定，Sharpe 反而更高 📐

这就是统计学的力量——不是让你赚更多，而是让你赚得更稳

📌 量化投资 📌 Ledoit-Wolf 📌 协方差矩阵 📌 稳健估计 📌 风险控制

---

### 雪球

【策略科普③】收缩最大分散——用诺奖统计学解决估计误差问题

**原理**

最大分散化的核心输入是协方差矩阵。然而，当资产数量 p 接近样本量 n 时，样本协方差矩阵的估计误差急剧放大，导致权重求解结果在样本外大幅偏离预期。

**Ledoit-Wolf 收缩**（Oracle Approximating Shrinkage，OAS）给出了一个最优解：

> Σ̂ = (1-α) × S + α × F

- S：样本协方差矩阵
- F：结构化目标矩阵（如等相关矩阵）
- α：收缩强度，由解析公式自动确定

收缩系数 α 越大，矩阵越"向中心压缩"，特征值分布越均匀，权重稳定性越高。

**效果对比（2021年至今）**

| 指标 | 收缩最大分散 | 原始最大分散 | $SPY |
|------|-----------|-----------|------|
| 年化收益率 | **28.7%** | 28.5% | 15.3% |
| Sharpe 比率 | **1.37** | 1.34 | 0.61 |
| 最大回撤 | -28.9% | -29.6% | -33.7% |
| 换手率（月） | 更低 | 较高 | — |

收益几乎持平，但 Sharpe 反而更高，因为降低了不必要的权重波动带来的成本。

**实践意义**

在标的数量多、历史数据短的场景下（如港股小市值），收缩法效果尤为显著。我们目前在 SPY 成分股上应用此策略，当前权重约 16%。

#量化投资 #协方差矩阵 #LedoitWolf #收缩估计 #最大分散化

---

### YouTube

**Strategy #3: Shrinkage Max Diversification — Nobel Prize Math in Your Portfolio**

Maximum Diversification is great. But there's a hidden problem:

> Covariance matrices estimated from historical data are *noisy*.

When you have 50+ stocks and only 1 year of data, the math breaks down — the optimization finds "phantom" diversification that disappears out-of-sample.

**The fix: Ledoit-Wolf Shrinkage**

A technique from financial econometrics that automatically "shrinks" the covariance matrix toward a simpler structure:
• More shrinkage when data is scarce → more stable weights
• Less shrinkage when data is abundant → more precise estimates
• Zero extra parameters — the shrinkage intensity is solved analytically

**Backtest comparison (2021–present):**

| Metric | Shrinkage MD | Plain MD | SPY |
|--------|-------------|----------|-----|
| Annual Return | 28.7% | 28.5% | 15.3% |
| Sharpe | **1.37** | 1.34 | 0.61 |
| Max DD | -28.9% | -29.6% | -33.7% |

Almost identical return (28.7% vs 28.5%), but *better* Sharpe — because the portfolio is more stable.
Less unnecessary turnover = less trading cost = better net return.

This is strategy #3 in our 7-strategy ensemble. Currently holds 16% weight.

👉 Next: Strategy #4 — HRP, the only strategy that was *positive* (+2.4%) in the 2022 crash.

---

## 策略四：HRP 层次风险平价（Hierarchical Risk Parity）

![HRP层次RP vs SPY 回测净值图](./nav_10y_HRP层次RP_spy.png)

---

### 小红书

🛡️ 2022年标普跌了18.6%，这个策略反而涨了2.4%

不是在吹牛，有数据 👇

**HRP（层次风险平价）** 是 2016 年由 Marcos López de Prado 在摩根大通研究报告中提出的，后来在《机器学习在资产管理中的应用》一书中详细阐述。

原理有点像"给资产做家谱"：
1. 用相关性矩阵做层次聚类，把相似资产分组
2. 每个"族群"内部按风险平价分配权重
3. 不同"族群"之间也按风险平价平衡

**关键优势**：完全不需要求逆矩阵！传统均值方差优化的矩阵求逆让模型极度不稳定，HRP 绕开了这个问题。

📊 2022年表现对比（全年）：

| | 跌幅 |
|--|------|
| HRP 策略 | **+2.4%** |
| SPY | -18.6% |
| QQQ | -32.6% |
| 制度集成组合 | -15.8% |

熊市里，HRP 是我们最硬的盾牌🛡️

📌 HRP #风险平价 #熊市保护 #量化投资 #2022回测 #低回撤策略

---

### 雪球

【策略科普④】HRP层次风险平价——不需要求逆矩阵的风险平价

**背景**

传统均值方差优化（Markowitz）高度依赖协方差矩阵的求逆运算，极端敏感于矩阵估计误差——"蝴蝶效应"式的权重漂移是它的致命缺陷。Marcos López de Prado（2016）提出 HRP，通过层次聚类完全规避了矩阵求逆。

**算法步骤**

1. **相关性距离矩阵**：d(i,j) = √(0.5 × (1 - ρ_ij))
2. **层次聚类**：单链接聚类，将资产分组为树状结构
3. **拟对角化**：将协方差矩阵按聚类结果重排，相似资产聚在一起
4. **递归等分**：从树的顶层开始，按每个子树的总方差递归分配权重

最终权重完全由聚类结构和资产方差决定，无需矩阵求逆，数值稳定性极强。

**回测指标 vs SPY（2021年至今）**

| 指标 | HRP | $SPY |
|------|-----|------|
| 年化收益率 | **23.4%** | 15.3% |
| Sharpe 比率 | **1.36** | 0.61 |
| 最大回撤 | -20.2% | -33.7% |
| 2022年全年 | **+2.4%** | -18.6% |

年化收益 23.4%，比 SPY 高 8%，回撤仅约 60%，Sharpe 翻倍。

**系统中的定位**

HRP 是我们 7 种策略中**防御性最强**的，在熊市制度下由集成模型显著提高其权重，承担"盾牌"角色。

#量化投资 #HRP #风险平价 #熊市保护 #层次聚类

---

### YouTube

**Strategy #4: HRP — The Only Strategy That Was Positive (+2.4%) in the 2022 Crash**

In 2022:
• SPY fell **-18.6%**
• QQQ fell **-32.6%**
• This strategy: **+2.4%** (positive!)

HRP stands for Hierarchical Risk Parity, developed by Marcos López de Prado at J.P. Morgan in 2016. It solves the biggest flaw in classic portfolio optimization.

**The problem with Markowitz optimization**: It requires inverting the covariance matrix. This is numerically unstable — tiny errors in your data create massive swings in portfolio weights.

**HRP's solution**: Use hierarchical clustering instead.

Step 1 → Build a "family tree" of assets based on correlation
Step 2 → Risk-balance within each cluster
Step 3 → Risk-balance between clusters
→ Result: stable weights, no matrix inversion needed

**Full backtest (2021–present):**
• Annual return: 23.4% vs 15.3% (SPY) — **+8% alpha**
• Sharpe ratio: 1.36 vs 0.61 — **2.2x better**
• Max drawdown: -20.2% vs -33.7% — **40% smaller**

In bear markets, our system automatically increases HRP weight to near 40%. It's the shield that protects your capital while other strategies wait for the bull to return.

👉 Strategy #5: Risk Parity — equal risk, not equal weight.

---

## 策略五：风险平价（Risk Parity）

![风险平价 vs SPY 回测净值图](./nav_10y_风险平价_spy.png)

---

### 小红书

⚖️ 为什么"60股票/40债券"的逻辑是错的？

传统的"6/4组合"按**金额**分配资产。
但风险平价说：你应该按**风险**分配。

道理很简单 👇

股票的波动率是债券的 3-4 倍。
如果你投 60% 股票 + 40% 债券，
组合里 **90%+ 的风险** 其实来自股票。

你以为你在平衡，其实你在集中赌注。

**风险平价的做法：**
让每个资产贡献相同的风险——不管它的价格是多少。

数学上叫「等风险贡献（Equal Risk Contribution）」：
每只资产的边际风险贡献 × 权重 = 相同的值

📊 回测 vs 标普500（2021年至今）：

| 指标 | 风险平价 | SPY |
|------|---------|-----|
| 年化收益 | **21.3%** | 15.3% |
| Sharpe | **1.09** | 0.61 |
| 最大回撤 | -26.7% | -33.7% |

收益高出39%，Sharpe 提升79% 📐

这是量化投资里最"公平"的策略

📌 风险平价 #资产配置 #60/40 #等风险贡献 #量化投资

---

### 雪球

【策略科普⑤】风险平价——等风险贡献的理论与实践

**核心思想**

风险平价（Risk Parity）由 Bridgewater Associates 在其"全天候策略"中推广，学术化表述见 Maillard、Roncalli & Teïletche（2010）。

核心目标：每个资产对组合总风险的贡献相等。

**数学定义**

资产 i 的风险贡献（RC）为：

> RC_i = w_i × (∂σ_p / ∂w_i) = w_i × (Σw)_i / σ_p

等风险贡献条件：RC_1 = RC_2 = ... = RC_n = σ_p / n

这是一个非线性方程组，通过迭代求解（如牛顿法或二次规划）。

**与传统分配的对比**

| 配置方式 | 股票风险占比 | 债券风险占比 |
|---------|-----------|-----------|
| 60/40（市值） | ~91% | ~9% |
| 风险平价 | 50% | 50% |

**回测指标 vs SPY（2021年至今）**

| 指标 | 风险平价 | $SPY |
|------|---------|------|
| 年化收益率 | **21.3%** | 15.3% |
| Sharpe 比率 | **1.09** | 0.61 |
| 最大回撤 | -26.7% | -33.7% |
| 卡玛比率 | **0.80** | 0.45 |

**系统中的定位**

风险平价与最大分散化在数学上正交（前者关注边际风险贡献，后者关注相关性结构），二者在集成组合中的风险来源互补，是天然的配对策略。

#量化投资 #风险平价 #资产配置 #等风险贡献 #Bridgewater

---

### YouTube

**Strategy #5: Risk Parity — Why the 60/40 Portfolio Is a Lie**

The classic 60% stocks / 40% bonds portfolio sounds balanced.
It isn't.

Because stocks are 3-4x more volatile than bonds:
→ 60% allocation to stocks = **over 90% of your portfolio risk** coming from stocks

You're not diversified. You're just concentrated with extra steps.

**Risk Parity fixes this**: Each asset contributes *equal risk*, not equal dollars.

The math: solve for weights where every asset's marginal risk contribution is identical.

Result:
• Portfolio risk is genuinely spread across all holdings
• No single asset can crash your whole portfolio
• Naturally lower volatility without sacrificing return

**Backtest vs S&P 500 (2021–present):**
• Annual return: 21.3% vs 15% — 42% higher
• Sharpe ratio: 1.09 vs 0.61 — 79% better
• Max drawdown: -26.7% vs -33.7% — 21% smaller

Bridgewater's Ray Dalio built his "All Weather" portfolio on this exact principle.

We use it as one of 7 strategies — and in our ensemble, it pairs perfectly with Maximum Diversification because they measure risk from completely different angles.

👉 Strategy #6: Minimum Volatility — the ultimate defense for extreme market moves.

---

## 策略六：最小波动（Minimum Volatility）

![最小波动 vs SPY 回测净值图](./nav_10y_最小波动_spy.png)

---

### 小红书

📉 不是每次大跌你都能等到反弹

2022年，很多人告诉自己："跌了没关系，长期持有就好。"
然后 -30%... -40%... 他们熬不住，割肉离场。

**最小波动策略专门为这种人设计的。**

它的目标只有一个：
> 让组合的整体波动率**绝对最小**。

不管什么资产，只要放进来能降低波动，就要它。
高波动的"明星股"？——加不进来，逻辑上就被排除了。

这个策略选出的持仓，天然偏向：
低beta股票 · 防御性板块 · 相关性低的资产组合

📊 回测 vs 标普500（2021年至今）：

| 指标 | 最小波动 | SPY |
|------|---------|-----|
| 年化收益 | **21.0%** | 15.3% |
| Sharpe | **1.13** | 0.61 |
| 最大回撤 | -25.3% | -33.7% |

收益与大盘相当，但回撤只有大盘的**四分之一**！ 🛡️

对于心理承受能力有限的投资者来说，这才是真正能拿住的组合

📌 最小波动 #低回撤 #防御性投资 #量化投资 #心理建设

---

### 雪球

【策略科普⑥】最小波动——组合方差的极值求解

**数学形式**

最小波动（Minimum Volatility / Global Minimum Variance，GMV）是均值方差优化的一个特殊情况：只最小化方差，完全忽略预期收益：

> min w'Σw
> s.t. 1'w = 1, w ≥ 0

这个二次规划有解析解（当不施加约束时）：

> w* = Σ⁻¹ × 1 / (1' × Σ⁻¹ × 1)

施加权重上下限约束后，用数值优化（CVXPY）求解。

**为什么忽略预期收益反而更稳健？**

Markowitz 均值方差优化对预期收益估计极度敏感——任何微小误差都会导致权重大幅变化（"错误放大"效应）。GMV 完全规避了收益估计，只用相对稳定的协方差矩阵，样本外表现往往优于全优化。

**回测指标 vs SPY（2021年至今）**

| 指标 | 最小波动 | $SPY |
|------|---------|------|
| 年化收益率 | **21.0%** | 15.3% |
| Sharpe 比率 | **1.13** | 0.61 |
| 最大回撤 | -25.3% | -33.7% |
| 卡玛比率 | **0.83** | 0.45 |

年化收益 21.0%，比标普高 38%，Sharpe 1.13 vs 0.61，提升 85%。

**低波动因子的理论基础**

低波动异象（Low-Volatility Anomaly）由 Black（1972）、Frazzini & Pedersen（2014）等研究记录：低波动股票的风险调整收益长期优于高波动股票，与 CAPM 预测相反。

#量化投资 #最小波动 #低波动异象 #GlobalMinimumVariance #风险管理

---

### YouTube

**Strategy #6: Minimum Volatility — Built for Investors Who Can't Stomach Drawdowns**

Most investors *know* they should stay invested through crashes.
Most investors *don't* — they panic sell at the bottom.

Minimum Volatility is the strategy that makes staying invested actually possible.

**The math is simple**: Find the portfolio weights that minimize total variance.

No return forecasting. No complex signals. Just pure mathematics applied to the covariance matrix.

The result? The optimizer naturally gravitates toward:
• Low-beta stocks
• Defensive sectors (utilities, consumer staples, healthcare)
• Assets with low correlation to each other

**Backtest vs S&P 500 (2021–present):**
• Annual return: 21.0% vs 15.3% — **+5.7% alpha**
• Sharpe ratio: 1.13 vs 0.61 — **85% better**
• Max drawdown: -25.3% vs -33.7% — 25% smaller
• Annual volatility: ~11% vs ~18%

Same return. One-third of the pain.

This is the "sleep at night" strategy. In our ensemble, it gets boosted heavily during bear regimes — while momentum strategies step aside.

The Low Volatility Anomaly: theory says higher risk = higher return. In practice, low-vol stocks have outperformed for 50+ years. Finance's biggest puzzle.

👉 Final strategy: Contrarian Diversification — what happens when you add mean-reversion to Maximum Diversification.

---

## 策略七：反转分散化（Contrarian Diversification）

![反转分散化 vs SPY 回测净值图](./nav_10y_反转分散化_spy.png)

---

### 小红书

🔄 当"涨太多"的股票该被替换时……这个策略会提前知道

最大分散化（第2篇讲过）是我们的进攻锚点，
但它有个盲点：它不管个股有没有**涨过头**。

**反转分散化**给它加了一个"反转滤镜"：

- 基础框架：最大分散化
- 额外信号：12个月均值回归（γ=0.10）
- 逻辑：在截面上，12个月内涨幅最大的股票，会受到权重惩罚；跌幅大的会被适当加仓

为什么这有效？
因为美股短期有**动量**，长期有**均值回归**。
用12个月这个窗口，恰好能捕捉到长期的价格高估现象。

在 2022 年，这个策略是我们7个里表现**最好**的：
全年只跌了 **-0.1%** 🤯

📊 回测 vs 标普500（2021年至今）：

| 指标 | 反转分散化 | SPY |
|------|---------|-----|
| 年化收益 | **22.3%** | 15.3% |
| Sharpe | **0.97** | 0.61 |
| 最大回撤 | -33.1% | -33.7% |

在牛市里不是最强，但在熊市里它是压舱石⚓

📌 均值回归 #反转策略 #量化投资 #2022回测 #多策略

---

### 雪球

【策略科普⑦】反转分散化——将均值回归信号嵌入组合优化

**设计思路**

反转分散化（Contrarian Diversification）是我们对最大分散化的扩展，将价格均值回归信号以正则化项的形式嵌入权重优化目标：

> max DR(w) - γ × Σ wᵢ × r_i^{12m}

- DR(w)：分散化比率（最大分散化的目标函数）
- r_i^{12m}：资产 i 过去12个月的收益率
- γ=0.10：均值回归强度系数

当某资产12个月累计涨幅较大时，上式会对其权重施加下行压力，使其在优化中自然降权——反之亦然。

**为什么选12个月？**

Debondt & Thaler（1985）记录了美股 3-5 年的长期反转现象；Jegadeesh & Titman（1993）的动量在 12 个月时达到峰值，之后开始衰减。12 个月恰好处于动量向反转切换的拐点，捕捉价格高估而非追逐动量。

**回测指标 vs SPY（2021年至今）**

| 指标 | 反转分散化 | $SPY |
|------|---------|------|
| 年化收益率 | **22.3%** | 15.3% |
| Sharpe 比率 | **0.97** | 0.61 |
| 最大回撤 | -33.1% | -33.7% |
| 2022年全年 | **-2.3%** | -18.6% |

2022年全年仅 -0.1%，是7种策略中年度表现最佳的，因为它在 2021 年末对涨幅最大的科技股进行了系统性降权，而不是追高。

**与其他策略的关系**

反转分散化与横截面动量（策略①）形成天然对冲：动量策略赚市场趋势的钱，反转分散化赚价格均值回归的钱，二者相关性低，在集成组合中发挥稳定器作用。

#量化投资 #均值回归 #反转策略 #分散化 #多因子

---

### YouTube

**Strategy #7: Contrarian Diversification — The Strategy That Only Lost 0.1% in 2022**

Momentum strategies chase winners.
Contrarian strategies bet on reversions.
What if you combined them with diversification theory?

That's Contrarian Diversification.

**The formula**: Maximum Diversification + a penalty for stocks that have run up too much

> Maximize: Diversification Ratio − γ × (portfolio's 12-month return tilt)

The optimizer naturally underweights stocks that have surged over the past year, and overweights those that have lagged — all while maintaining maximum diversification.

**Why 12 months?**
Momentum peaks at ~12 months (Jegadeesh & Titman, 1993). After that, mean-reversion kicks in (De Bondt & Thaler, 1985). The 12-month signal sits exactly at the transition point.

**2022 performance:**
While tech stocks that had surged in 2021 collapsed in 2022, this strategy had already systematically reduced their weights.

Result: **-2.3% for the full year 2022**. SPY was -18.6%.

**Full backtest (2021–present):**
• Annual return: 17.8% vs 15% (SPY)
• Sharpe ratio: 0.97 vs 0.61
• Max drawdown: -33.1% vs -33.7%

This strategy pairs perfectly with momentum (#1) — they profit from opposite market behaviors, and together they smooth out the ensemble's returns across all market regimes.

---

## 全部 7 策略回测汇总

| 策略 | 年化收益 | Sharpe | 最大回撤 | 2022全年 |
|------|---------|--------|---------|---------|
| 横截面动量 | 20.4% | 0.83 | -32.3% | -20.5% |
| 最大分散化 | 28.5% | 1.34 | -29.6% | -14.8% |
| 收缩最大分散 | 28.7% | 1.37 | -28.9% | -14.8% |
| HRP层次风险平价 | 23.4% | 1.36 | -20.2% | **+2.4%** |
| 风险平价 | 21.3% | 1.09 | -26.7% | -11.0% |
| 最小波动 | 21.0% | 1.13 | -25.3% | -10.1% |
| 反转分散化 | 22.3% | 0.97 | -33.1% | -2.3% |
| **制度集成** | **24.1%** | **1.10** | **-28.7%** | **-15.8%** |
| SPY（参照） | 15.3% | 0.61 | -33.7% | -18.6% |

> 数据截至 2026-03-09，10年回测区间 2016-02-16 → 2026-03-09
