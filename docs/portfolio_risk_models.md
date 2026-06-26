# Portfolio Risk Models

本文件记录荐股组合层的风控模型。目标不是保证盈利，而是把团队研究结论转成更可验证、更保守、更可审计的组合仓位。

## 设计边界

- 不改原 TradingAgents 单票团队主链路。
- 不让组合模型替代分析师结论，只在组合经理/风险主管层做预算、约束和压缩。
- 默认只压缩超预算仓位，不因为模型目标权重更高而自动加仓。
- 缺少真实协方差或持仓历史时，使用透明的代理模型，并在报告中展示来源和限制。

## Active Portfolio Management

落地位置：`tradingagents/recommender/portfolio_risk.py`

采用主动管理的核心思想：主动风险预算应该取决于预测技能、独立机会数量和组合约束能否把观点传导到仓位。

当前代理指标：

- `ic_proxy`：由 PBO、Deflated Sharpe、Walk-forward 稳定性、样本质量估计。
- `breadth_proxy`：由候选数、有效试验数和行业分散度估计。
- `transfer_coefficient`：由行业集中度、AFML gate 和强制观察/回避约束估计。
- `expected_information_ratio`：`ic_proxy * sqrt(breadth_proxy) * transfer_coefficient`。
- `active_risk_budget`：只作为原风险预算的折扣，不自动放大总仓位。

## Hierarchical Risk Parity

当前没有完整历史协方差矩阵，因此使用 HRP proxy：

- 先按行业/主题近似聚类。
- 簇间按逆组合方差分配预算。
- 簇内按逆波动分配。
- 同行业、同方向动量使用更高相关性代理。

输出字段：

- `hrp.target_weights`
- `hrp.cluster_budgets`
- `hrp.proxy_correlation_matrix`

## Black-Litterman Lite

使用 HRP 目标权重作为先验，不从市场市值权重推导均衡收益。

观点来源：

- 团队最终评分
- 置信度
- 因子分
- 资金流分
- 20/60 日动量

融合规则：

- 置信度越高，观点权重越大。
- AFML gate 越强，观点偏离先验越小。
- 最终只用于设置仓位上限或压缩，不主动提高仓位。

输出字段：

- `black_litterman.prior_weights`
- `black_litterman.views`
- `black_litterman.view_blend`
- `black_litterman.target_weights`

## Systematic Trading Controls

系统交易层负责把“可交易性”和“回撤保护”落实到硬约束：

- 总组合波动目标：保守 `12%`、均衡 `16%`、激进 `22%`。
- 单票上限：保守 `8%`、均衡 `10%`、激进 `14%`。
- 高波动标的自动降单票上限。
- 深回撤标的自动降单票上限。
- 组合估计波动超过目标时，按比例压缩。

输出字段：

- `systematic_trading.volatility_target`
- `systematic_trading.max_single_position`
- `systematic_trading.single_name_caps`
- `systematic_trading.estimated_portfolio_volatility_after_targeting`
- `risk_contributions`

## 报告解释

最终报告会显示：

- APM 主动管理指标
- HRP 目标权重
- Black-Litterman 融合权重
- 系统交易风控参数
- 每只标的风险贡献
- 每只标的组合风控调整明细
