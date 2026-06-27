# 已发书籍到系统模块的应用映射

本文件记录“读书内容如何落到当前系统”，避免只做概念堆叠。所有方法默认是研究与风控增强，不构成投资建议，也不自动保证收益。

## 已纳入的书籍

- Marcos Lopez de Prado, `Advances in Financial Machine Learning`
- Marcos Lopez de Prado, `Machine Learning for Asset Managers`
- Richard Grinold and Ronald Kahn, `Active Portfolio Management`
- Chip Huyen, `AI Engineering`
- Martin Kleppmann, `Designing Data-Intensive Applications`

## 当前落地原则

### AFML

应用位置：
- `tradingagents/recommender/strategy_backtester.py`
- `tradingagents/recommender/decision_gates.py`
- `tradingagents/recommender/candidate_ranker.py`
- `tradingagents/recommender/position_sizer.py`
- `tradingagents/recommender/trade_committee.py`
- `tradingagents/recommender/portfolio_risk.py`

落地方式：
- 用 PBO proxy、Deflated Sharpe proxy、walk-forward stability 和 sample quality 作为防过拟合闸门。
- 闸门不只展示在报告里，而是进入排序、仓位、交易参数会议和组合风控。
- 当样本质量不足时，系统降分、降仓、降级为观察或回避，而不是让模型用语言补齐信心。

### Machine Learning for Asset Managers

应用位置：
- `scripts/run_historical_replay.py`
- `scripts/evaluate_historical_replay.py`
- `tradingagents/recommender/performance_tracker/`

落地方式：
- 从单次推荐评估升级为历史多日期回放。
- 输出 final_score 分层、confidence 分层、BUY/WATCH/AVOID 动作分组。
- 新增 Score Calibration v1：10 分桶、阈值候选、样本质量、阈值建议状态。
- 阈值建议默认 `auto_apply=false`，先验证、再考虑调参，避免测试集过拟合。

### Active Portfolio Management

应用位置：
- `tradingagents/recommender/portfolio_risk.py`
- `tradingagents/recommender/position_sizer.py`

落地方式：
- 用 IC proxy、breadth proxy、transfer coefficient 估计主动风险预算。
- 将模型观点当作受约束的观点，而不是确定收益预测。
- 用行业预算、单票上限、现金比例和风险贡献控制组合暴露。

### AI Engineering

应用位置：
- `tradingagents/llm_clients/structured_emulation.py`
- `tradingagents/agents/utils/structured.py`
- `scripts/run_validation_goal.ps1`
- `scripts/run_schema_mode_matrix.py`
- `scripts/compare_structured_schema_modes.py`

落地方式：
- 结构化输出失败可修复、可降级、可计数，不让单个成员失败拖垮整条链。
- compact/full schema 通过真实 API 矩阵验证，关注 action drift、fallback、timeout 和报告完整率。
- 市场/新闻预取把确定性数据先压实，再让模型做解释和判断，减少无效 token。

### Designing Data-Intensive Applications

应用位置：
- `tradingagents/recommender/performance_tracker/`
- `scripts/run_historical_replay.py`
- `scripts/evaluate_historical_replay.py`

落地方式：
- 推荐结果先保存为 snapshot，绩效评估和历史回放都是可再生成的派生数据。
- 历史回放输出 manifest，记录输入日期、价格 CSV、运行目录和每个 summary 路径。
- 通过批处理方式聚合历史样本，避免把外部实时数据源波动和模型逻辑评估混在一起。

## 本轮新增：Score Calibration v1

新增输出：
- `score_buckets`: 10 分桶表现。
- `threshold_candidates`: 每个候选买入阈值的样本量、胜率、20 日超额收益、最大不利波动和效用。
- `recommended_thresholds`: 买入阈值、观察阈值、回避阈值、样本质量和是否允许自动应用。
- `sample_diagnostics`: 样本质量提示。

设计边界：
- 阈值建议只作为研究输出，不自动改变荐股模块默认阈值。
- 样本偏薄时，建议状态为 `exploratory` 或 `insufficient_evidence`。
- 阈值效用会扣除最大不利波动惩罚，避免只追求均值收益。

## 下一步候选

- 用更多历史日期生成真实 replay 数据集，再比较校准前后动作漂移。
- 将阈值建议接入一个只读校准面板，先展示，不自动执行。
- 当历史样本达到足够规模后，再考虑把阈值作为配置建议提交给用户确认。
