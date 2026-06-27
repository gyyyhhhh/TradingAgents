# CHANGELOG_LOCAL

## 2026-06-27 - Score Calibration v1 from book learning

Branch: `historical-replay-v1`

Goal:
- 继续把已发书籍里的方法落到系统中，本轮不新增分析员，聚焦历史回放后的分数校准。
- 让 Historical Replay 不只回答“过去表现如何”，还回答“当前 final_score / BUY 阈值是否值得信任”。

Applied book principles:
- `Machine Learning for Asset Managers`: 用历史样本回放做分数分层、阈值候选和样本质量诊断，避免只看单次推荐。
- `Advances in Financial Machine Learning`: 阈值建议默认不自动应用，并明确样本偏薄/测试集过拟合风险。
- `Designing Data-Intensive Applications`: 校准结果是由 performance summary 派生的可再生成数据，不改变原始推荐 snapshot。
- `AI Engineering`: 输出机器可读 JSON 和人可读 Markdown，同时保留测试覆盖。

Implemented:
- `scripts/evaluate_historical_replay.py`
  - 新增 `score_buckets` / `by_score_bucket_10pt`，按 10 分桶统计后续表现。
  - 新增 `threshold_candidates`，扫描候选买入阈值并输出样本量、胜率、20日超额收益、最大不利波动和效用。
  - 新增 `recommended_thresholds`，给出买入、观察、回避阈值建议；默认 `auto_apply=false`。
  - 新增 `sample_diagnostics`，标注 `very_thin` / `thin` / `usable` / `strong`。
  - Markdown 报告新增“阈值建议”和“阈值候选”表格。
- `docs/book_learning_application_map.md`
  - 记录 AFML、Machine Learning for Asset Managers、Active Portfolio Management、AI Engineering、DDIA 分别落到哪些模块。
- `tests/test_historical_replay.py`
  - 覆盖 10 分桶、阈值建议、样本质量警告、阈值候选输出。

Validation:
- Historical replay targeted tests: `5 passed`
- Historical replay + performance tracker tests: `6 passed`
- Full pytest: `467 passed, 1 skipped, 84 subtests passed`

Notes:
- 本轮不会自动修改荐股默认阈值；阈值校准先作为研究证据输出。
- 稳定 tag `stable-20260626-historical-replay-v1` 未移动。

## 2026-06-26 - Historical Replay & Score Calibration v1

Branch: `historical-replay-v1`

Goal:
- 在不新增分析员、不改稳定基线标签的前提下，增加历史样本回放评估。
- 将过去多个交易日期的荐股结果保存为 snapshot，再用 Performance Tracker 统一评估后续 1/5/10/20 日表现。
- 回答四个核心校准问题：高分票是否更强、BUY 是否优于 WATCH、组合风控压仓是否降低风险、AFML 闸门处理的票后续表现是否更弱。

Applied book principles:
- `Machine Learning for Asset Managers`: 把单次推荐改成多日期样本外回放，用分数分层、动作分组、AFML 闸门分组和组合压仓分组检验排序与风控是否真的有效，避免只看单次报告。
- `Designing Data-Intensive Applications`: 将历史回放设计成可复跑批处理流程，保留 recommendation snapshot、performance summary、manifest 和派生报告，保证 lineage 清晰，输出可再生成。

Implemented:
- `scripts/run_historical_replay.py`
  - 输入历史日期列表或日期文件。
  - 每个日期单独运行 recommender，保存 `runs/<date>/recommendation.json`。
  - 复用 Performance Tracker 生成 `evaluations/<date>/performance_summary.json` 和 `performance_report.md`。
  - 最终输出 `historical_replay_summary.json`、`historical_replay_report.md`、`historical_replay_manifest.json`。
- `scripts/evaluate_historical_replay.py`
  - 聚合多个 `performance_summary.json`。
  - 输出总胜率、超额收益、最大不利波动、仓位加权收益、动作分组、分数分层、置信度分层、行业分组、市场分组。
  - 新增校准价差：`BUY-WATCH`、高分-低分、AFML 闸门-未闸门、组合压仓-未压仓 MAE。
- Performance Tracker outcome 增强：
  - 新增 `afml_gate_active`、`afml_gate_reason`。
  - 新增 `portfolio_position_before`、`portfolio_position_after`、`portfolio_scaled`、`portfolio_scale`。
  - 单次 performance report 同步显示 AFML 闸门和组合压仓状态。
- Tests:
  - `tests/test_historical_replay.py`
  - 覆盖日期解析、历史汇总校准、假荐股器批量回放、输出文件生成、AFML/组合压仓分组。

Validation:
- Historical replay targeted tests: `4 passed`
- Performance tracker + historical replay tests: `13 passed`
- Full pytest: `466 passed, 1 skipped, 84 subtests passed`

Notes:
- 本轮不引入新数据源、不新增 agent、不改变真实交易能力。
- 默认 `run_historical_replay.py` 不调用原 TradingAgents 团队；如需逐票深度团队分析，显式加 `--run-tradingagents`。
- 生成的 `reports/`、`local_state/`、snapshot 和 replay 输出继续留在 git 外。

## 2026-06-26 - Recommendation Performance Tracker v1

Branch: `performance-tracker-v1`

Goal:
- Add a first version of recommendation outcome tracking without changing the stable portfolio-risk tag.
- Record recommendation snapshots outside git under `local_state/recommendation_tracking/snapshots/`.
- Evaluate later price performance from local/mock CSV data and generate `performance_summary.json` plus `performance_report.md`.

Implemented:
- `tradingagents/recommender/performance_tracker/`
  - `schemas.py`: Pydantic schemas for snapshots, price points, outcomes, and summary output.
  - `recommendation_store.py`: load current `recommendation.json`, normalize recommendation fields, save/query snapshots.
  - `price_loader.py`: local CSV and mapping-based mock price loaders.
  - `outcome_calculator.py`: 1/5/10/20 day returns, MAE/MFE, stop-loss/take-profit hit flags, benchmark excess returns.
  - `benchmark_calculator.py`: default benchmark mapping (`us_equity -> SPY`, `a_share -> 000300.SH`, `crypto -> BTC`).
  - `performance_reporter.py`: aggregate win rates, return averages, score/action/sector buckets, JSON and Markdown report output.
  - `tracker_pipeline.py`: end-to-end snapshot recording and evaluation pipeline.
- Scripts:
  - `scripts/record_recommendation_snapshot.py`
  - `scripts/evaluate_recommendation_performance.py`
  - `scripts/run_performance_tracker_validation.ps1`
- Tests:
  - `tests/test_performance_tracker_schemas.py`
  - `tests/test_recommendation_store.py`
  - `tests/test_outcome_calculator.py`
  - `tests/test_benchmark_calculator.py`
  - `tests/test_performance_tracker_pipeline.py`

Validation:
- Targeted performance tracker tests: `9 passed`
- Performance tracker smoke: generated `performance_summary.json` and `performance_report.md` from mock `recommendation.json` plus mock price CSV
- Full pytest: `462 passed, 1 skipped, 84 subtests passed`
- `run_validation_goal.ps1 -SkipLiveApi`: targeted validation `80 passed`, audit `complete=true`

Notes:
- No database, frontend charting, live attribution, or high-frequency execution analytics in v1.
- `reports/`, `local_state/`, `.env`, cache, and generated validation outputs remain excluded from git.
- Stable tag `stable-20260626-portfolio-risk-v1` was not moved.

## 2026-06-26 - Portfolio Risk 稳定基线验收完成

Stable baseline: `stable-20260626-portfolio-risk-v1`

Commit:
`e1e76a6 feat: add portfolio risk v1 with APM HRP Black-Litterman controls`

Scope:
- AFML decision gates
- APM active risk budget
- HRP proxy
- Black-Litterman lite
- Systematic Trading risk controls
- Portfolio risk contribution
- Validation/audit scripts

Excluded:
- webui working tree changes
- local reports
- cache/local_state
- secrets and `.env` files

本轮目标：
- 将 Active Portfolio Management、Hierarchical Risk Parity、Black-Litterman、Systematic Trading 的组合风控思想落到 Portfolio Risk 层。
- 保持原交易团队判断链路不降级，仅增强组合仓位、风险预算、相关性、风险贡献和验证审计。

已完成：
- `portfolio_risk.py` 已接入 APM 主动风险预算、HRP proxy 权重、Black-Litterman lite 融合权重、Systematic Trading 风控压缩、风险贡献拆解。
- `position_sizer.py` 已把波动、回撤、20/60 日收益、动量、相对强度、质量、成长、估值、因子、资金流、板块评分传入组合层。
- 推荐报告和 `portfolio_risk.json` 已输出 APM / HRP / Black-Litterman / Systematic Trading / risk contribution 明细。
- `run_schema_mode_matrix.py` 新增“仅超时模式重试一次”机制，避免中转站偶发慢响应误杀整组验收。
- `run_regression_suite.ps1` 严格拦截未修复结构化失败、超时、fallback、动作漂移；允许少量已成功修复的缺字段事件并显式计数。

最终验收命令：
```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_regression_suite.ps1 -TradeDate 2026-06-18 -ModeTimeoutSeconds 900
```

最终验收结果：
- targeted pytest: `80 passed`
- full pytest: `453 passed, 1 skipped, 84 subtests passed`
- LLM health preflight: `ok=true`, model `gpt-5.4-mini`, base URL `https://ai.yxkl.cloud/v1`
- real API compact/full matrix: `6/6` mode runs ok
- report completion rate: `1.0`
- timeout events: `0`
- structured failures: `0`
- structured missing field failures: `0`
- structured repair failures: `0`
- fallback used: `0`
- action drift rate: `0.0`
- final audit: `complete=true`, `blocking_evidence=[]`

验收输出：
- `reports/regression_suite_20260626_001215/regression_summary.json`
- `reports/regression_suite_20260626_001215/validation_goal/validation_goal_audit.json`
- `reports/regression_suite_20260626_001215/validation_goal/schema_mode_matrix/matrix_summary.json`

## 当前稳定版本摘要

Stable baseline: `recommender-afml-schema-v1`

已验证：
- compact/full schema 真实 API 矩阵 `6/6` 成功
- timeout events = `0`
- fallback used = `0`
- structured failures = `0`
- action drift rate = `0.0`
- report completion rate = `1.0`
- AFML decision gates 已接入 ranker / position sizer / trade committee / portfolio risk

默认验证命令：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_validation_goal.ps1 -TradeDate 2026-06-18 -ModeTimeoutSeconds 240
```

稳定性回归命令：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_regression_suite.ps1 -TradeDate 2026-06-18 -ModeTimeoutSeconds 240
```

## 2026-06-24 - APM/HRP/Black-Litterman/Systematic Trading 组合风控增强

### 已实现
- `tradingagents/recommender/portfolio_risk.py`
  - 新增 Active Portfolio Management 风格主动风险预算：用 IC 代理、独立决策广度、约束传导系数估算预期信息比率，并只作为组合风险预算折扣，不把模型信号当作确定收益。
  - 新增 HRP proxy：按行业/主题近似聚类，簇间按逆组合方差分配，簇内按逆波动分配，降低同一行业和同向资产集中。
  - 新增 Black-Litterman lite：用 HRP 权重作为先验，把团队评分、因子、资金流和动量观点温和融合为目标权重。
  - 新增 Systematic Trading 风控：波动目标、单票上限、深回撤压缩、高波动压缩；模型只压缩超预算仓位，不为了理论目标盲目加仓。
  - `portfolio_risk.json` 新增 `apm`、`hrp`、`black_litterman`、`systematic_trading`、`risk_contributions`、`methodology`。
- `tradingagents/recommender/position_sizer.py`
  - 推荐结果的 `candidate_context` 新增回撤、20/60 日收益、动量、相对强度、质量、成长、估值、因子和板块分数，供组合层建模使用。
- `tradingagents/recommender/recommendation_pipeline.py`
  - 报告新增 APM 主动管理、HRP 目标权重、Black-Litterman 融合权重、系统交易波动目标和单票风险贡献说明。
- `tests/test_portfolio_risk.py`
  - 覆盖 APM/HRP/Black-Litterman/Systematic Trading 字段输出。
  - 覆盖高波动/深回撤单票被系统交易层压缩。
- `tests/test_recommendation_report_portfolio_risk.py`
  - 覆盖 Markdown 报告展示 APM、HRP、Black-Litterman 和风险贡献。
- `docs/portfolio_risk_models.md`
  - 新增组合风控模型说明，记录 APM、HRP、Black-Litterman lite 和 Systematic Trading controls 的输入、输出和边界。
- `scripts/check_llm_health.py`
  - 新增真实 API 回归前的最小 LLM 健康预检，60 秒内若网关无响应则快速失败并输出 JSON 诊断，避免 6 个 mode 全部白等超时。
- `scripts/run_validation_goal.ps1` / `scripts/run_regression_suite.ps1`
  - 默认 `ModeTimeoutSeconds` 调整为 `420`，不降低分析深度，仅给完整团队链路更多真实 API 响应时间。
  - live matrix 前新增 `llm health preflight` 阶段；预检失败时跳过 live matrix 并保留 `llm_health.log`。
- `tests/test_validation_goal_script_static.py`
  - 覆盖验证脚本必须包含 `check_llm_health.py` 和 `llm_health.log`。

### 设计原则
- 本轮不改原 TradingAgents 单票团队主链路，只增强组合经理/风险主管层。
- 组合模型默认保守：用于压缩和约束，不自动放大仓位。
- APM 参考《Active Portfolio Management》的信息比率、信息系数、广度和约束传导思想；HRP、Black-Litterman、Systematic Trading 作为组合层风险预算和权重约束，不替代团队研究结论。

### 当前验证状态
- 单元/集成测试：`449 passed, 1 skipped, 84 subtests passed`。
- targeted pytest：`77 passed`。
- 真实 API 回归在 `2026-06-24` 晚间两次失败：
  - `240s` 矩阵：`6/6` mode timeout，`timeout_events=6`。
  - `420s` 矩阵：`6/6` mode timeout，`timeout_events=6`，且 `total_tokens=0`。
  - 最小 LLM 健康预检：`60s` 内未返回，输出 `LLM health check timed out before the gateway returned a minimal response`。
- 结论：组合风控模型和审计要求已完成；真实 API 小样本验收当前被模型中转接口无响应阻塞，待接口恢复后重跑 `scripts/run_regression_suite.ps1`。

## 2026-06-24 - 验证目标完成与真实 API 稳定性修复

### 已实现
- `tradingagents/agents/analysts/news_analyst.py`
  - 新增 News Analyst 确定性预取 fast path，默认开启。
  - 先由代码调用 `get_news`、`get_global_news`、`get_macro_data`，再把证据注入 News Analyst prompt，避免 LLM 进入长时间 `tools_news` 工具节点。
  - 每个新闻/宏观预取源新增独立进程级超时，默认 `8` 秒；超时后标注该源不可用并继续，不让单个免费源拖死整条图。
  - News Analyst 默认 FRED 宏观序列缩为关键市场序列：`DGS10,T10Y2Y,VIXCLS,DCOILWTICO,DTWEXBGS`，完整 FRED 工具仍保留默认全序列。
- `tradingagents/default_config.py`
  - 新增 `news_prefetch_enabled`，环境变量 `TRADINGAGENTS_NEWS_PREFETCH_ENABLED`。
  - 新增 `news_prefetch_call_timeout_seconds`，环境变量 `TRADINGAGENTS_NEWS_PREFETCH_CALL_TIMEOUT_SECONDS`。
  - 新增 `news_prefetch_macro_series`，环境变量 `TRADINGAGENTS_NEWS_PREFETCH_MACRO_SERIES`。
- `tradingagents/recommender/trade_committee.py`
  - quick 荐股模式下，交易参数会议改为“全成员规则化意见 + 量化底线校验”，避免逐成员 LLM 调用拖慢快速荐股。
  - deep 荐股模式仍保留全成员 LLM 讨论。
  - `price_basis` 新增 `analysis_mode`，报告可追溯本次价格会议采用 quick 还是 deep。
- `scripts/run_validation_goal.ps1`
  - 修复 `Invoke-Logged` 把日志输出和 exit code 一起捕获成数组，导致三段均为 0 仍误返回 1 的问题。
  - 默认 `ModeTimeoutSeconds` 从 `180` 调整为 `240`，匹配真实 API 小样本矩阵的实测耗时。
  - targeted pytest 列表新增 `tests/test_news_prefetch.py`。
- 新增 `tests/test_news_prefetch.py`
  - 覆盖 News Analyst fast path 不绑定工具。
  - 覆盖关闭 fast path 后回到旧工具绑定路径。
  - 覆盖新闻错误/限流/超时文本会被识别为不可用。

### 验证结果
- 相关快速回归：`44 passed`
- 委员会与荐股回归：`17 passed`
- 完整目标验证命令：`powershell -ExecutionPolicy Bypass -File scripts/run_validation_goal.ps1 -TradeDate 2026-06-18 -ModeTimeoutSeconds 240`
- 输出目录：`reports/validation_goal_20260624_174210`
- targeted pytest：`72 passed`
- 真实 API compact/full 矩阵：`6/6` mode runs 成功
- 报告完整率：`1.0`
- timeout events：`0`
- structured failures：`0`
- fallback used：`0`
- action drift rate：`0.0`
- total tokens：`570064`
- average mode elapsed seconds：`185.256`
- 最终审计：`complete: true`，`blocking_evidence: []`

### 说明
- 180 秒预算下真实 API 路径仍可能误杀最后的 Portfolio Manager 阶段；240 秒已完成 3 组样本、compact/full 双模式、完整报告和最终审计。
- quick 模式现在优先保证可完成、可追溯、可验证；deep 模式保留更完整的团队 LLM 讨论。

## 2026-06-23 - AFML防过拟合闸门与结构化输出省token验证

### 备份
- 原工作区已备份到：`D:\trading agent  6.23`

### 已实现
- `strategy_backtester.py`
  - 增加 AFML-style proxy diagnostics：
    - `pbo_proxy`
    - `deflated_sharpe_proxy`
    - `walk_forward_stability`
    - `sample_quality`
    - `overfit_penalty`
  - 报告中明确标注：这些是轻量代理诊断，不等同完整 CPCV、Purged K-Fold 或真实样本外回测。

- `decision_gates.py`
  - 新增 AFML 硬闸门，把回测质量接入真实决策：
    - PBO 过高时压低 final_score、confidence 和 position。
    - Deflated Sharpe 为负时禁止高置信度 BUY，降级为观察。
    - Walk-forward 稳定性偏弱时自动压仓。
    - 样本质量过薄时限制仓位和置信度。

- `candidate_ranker.py`
  - 排序阶段应用 AFML 硬闸门，不再只是展示 backtest 诊断。

- `position_sizer.py`
  - 仓位阶段应用 AFML 硬闸门。
  - 推荐结果新增 `decision_adjustments.backtest_gate`，方便报告和调试追踪。

- `trade_committee.py`
  - 交易参数委员会最终落地前再次执行 AFML 硬闸门，防止模型把应观察标的重新改成买入。

- `structured_emulation.py`
  - OpenAI-compatible 中转接口的结构化输出从完整 JSON Schema 改为 compact schema contract。
  - 本地 Pydantic 校验保持不变。
  - 可用环境变量恢复旧模式：
    - `TRADINGAGENTS_STRUCTURED_SCHEMA_MODE=full`

- `structured.py`
  - 新增结构化输出计数器：
    - `structured_attempts`
    - `structured_successes`
    - `structured_failures`
    - `free_text_successes`
    - `free_text_failures`
    - `fallback_used`
    - `unavailable_reports`

- `scripts/compare_structured_schema_modes.py`
  - 新增 compact/full schema 对比脚本。
  - 可记录：
    - 字段契约字符节省
    - structured-output 失败次数
    - fallback 次数
    - 推荐动作漂移
    - 报告输出路径
  - 支持只跑单个模式：
    - `--modes compact`
    - `--modes full`
    - `--modes both`
  - 新增每个 schema 模式独立子进程执行：
    - `--mode-timeout-seconds`
    - 超时后自动终止子进程，避免残留后台 Python 继续消耗 API。
  - 新增验证日志：
    - `progress.jsonl`：外层 pipeline 阶段进度。
    - `llm_events.jsonl`：每次 LLM 调用 start/end/error、耗时和 token usage。
    - `llm_event_summary`：聚合 LLM 调用次数、总 token、最长耗时、未完成调用数。

### 验证结果
- 单元/集成相关测试：
  - `tests/test_structured_agents.py`
  - `tests/test_recommender_pipeline.py`
  - `tests/test_trade_committee.py`
  - 结果：`46 passed`

- 全量测试：
  - 结果：`418 passed, 1 skipped`
  - 跳过项：缺少真实 DeepSeek API key 的 live API 测试。

- compact/full 干运行：
  - 命令使用 `--skip-core-team`
  - 输出：`reports/schema_mode_compare_dryrun2/comparison.json`
  - 结果：成功
  - 四个核心 schema 合计：
    - full schema：8792 chars
    - compact contract：3876 chars
    - 每轮结构化提示约节省：4916 chars

- 真实 API 迷你验证：
  - 尝试运行 `NVDA,MSFT,TSLA`，`top_k=1`，`quick`，compact/full 对比。
  - 双模式前台运行 10 分钟超时。
  - 单独 compact 前台运行 7 分钟超时。
  - 已改造脚本为子进程模式后，compact 90 秒探针可以自动终止并落盘：
    - 输出：`reports/schema_mode_compare_timeout_probe_trace/comparison.json`
    - 阶段进度显示：外层筛选/行业/因子/回测约 0.1 秒完成，卡点进入 `NVDA 原交易团队分析`。
    - LLM事件聚合：
      - calls_started：5
      - calls_completed：4
      - open_calls：1
      - total_tokens：26771
      - prompt_tokens：23482
      - completion_tokens：3289
      - longest_completed_seconds：43.556
  - 结论：脚本可用，已能定位长耗时发生在原交易团队图执行中的后续 LLM 调用；完整真实 API 小样本矩阵仍未完成。

### 已知限制
- `pbo_proxy`、`deflated_sharpe_proxy` 和 `walk_forward_stability` 仍是候选池层面的轻量代理诊断。
- 它们用于压低过拟合风险下的推荐强度，但不等同完整 CPCV / Purged K-Fold / OOS 回测。
- 完整真实 API 小样本矩阵尚未完成：
  - 美股：NVDA / MSFT / TSLA
  - ETF：SPY / QQQ / SOXL
  - 成长 / 防御 / 周期代表

### 下一步
- 将真实 API compact/full 对比改成后台任务或分批任务，避免前台超时。
- 增加每个 Agent 的耗时统计，定位真实 API 超时卡在哪个成员。
- 继续把 AFML/AI Engineering 的治理思想接入 Risk Manager 和 Portfolio Manager。

## 2026-06-23 - 真实API矩阵验证脚本增强

### 已实现
- 新增 `scripts/run_schema_mode_matrix.py`
  - 默认小样本矩阵：
    - `us_growth`: NVDA / MSFT / TSLA
    - `etf_beta`: SPY / QQQ / SOXL
    - `style_mix`: AMZN / PG / CAT
  - 每组可跑 compact/full，也可以单独跑 compact 或 full。
  - 汇总字段包括：
    - structured failure rate
    - Pydantic validation failure rate
    - missing-field failure rate
    - fallback rate
    - timeout mode rate
    - report completion rate
    - total token / prompt token / completion token
    - full-minus-compact token delta
    - action drift count

- `structured.py`
  - 结构化输出 metrics 现在可以边跑边写入 `structured_metrics.jsonl`。
  - 即使真实 API 子进程被超时终止，也能保留已经发生的 structured attempts / failures / missing fields。

### 验证
- 相关测试：`48 passed`
- 矩阵干运行：
  - 输出：`reports/schema_mode_matrix_dryrun_rates/matrix_summary.json`
  - 结果：3组 x 2模式全部通过，`report_completion_rate=1.0`
- compact-only 干运行：
  - 输出：`reports/schema_mode_matrix_dryrun_compact_only/matrix_summary.json`
  - 修复了只跑 compact 时 full 被误计为失败的问题。
- 真实 API compact 60秒探针：
  - 输出：`reports/schema_mode_matrix_probe_compact_metrics/matrix_summary.json`
  - mode timed out：1
  - llm_calls_started：4
  - llm_calls_completed：3
  - llm_open_calls：1
  - total_tokens：14165
  - prompt_tokens：13766
  - completion_tokens：399
  - report_completion_rate：0.0
  - 结论：当前真实 API quick 单票仍会在原交易团队阶段超时，但现在可以稳定留下耗时和 token 证据。

## 2026-06-23 - 节点级耗时追踪与9标的真实限时矩阵

### 已实现
- `TradingAgentsGraph`
  - 图执行现在会把 callbacks 传入 LangGraph invocation。
  - 这让验证脚本可以追踪节点级耗时，而不只是 LLM 调用耗时。

- `scripts/compare_structured_schema_modes.py`
  - 新增 `node_events.jsonl`。
  - 新增 `node_event_summary`：
    - `nodes_started`
    - `nodes_completed`
    - `node_open_nodes`
    - `slowest_nodes`
    - `errors`

- `scripts/run_schema_mode_matrix.py`
  - 汇总节点级指标：
    - `nodes_started`
    - `nodes_completed`
    - `node_open_nodes`
    - `node_open_names`
    - `slowest_nodes`

### 真实API限时矩阵
- 命令：
  - 3组样本全部运行。
  - 每组 compact/full。
  - 每个模式 `--mode-timeout-seconds 60`。
- 输出：
  - `reports/schema_mode_matrix_live_9x60s/matrix_summary.json`

### 真实矩阵结果
- groups：3
- mode_runs：6
- ok_mode_runs：0
- timeout_mode_runs：6
- report_completion_rate：0.0
- llm_calls_started：22
- llm_calls_completed：16
- llm_open_calls：6
- total_tokens：74468
- prompt_tokens：72315
- completion_tokens：2153
- structured_failures：0
- structured_pydantic_failures：0
- structured_missing_field_failures：0
- fallback_used：0
- action_drift_count：0
- full-minus-compact token delta：4026

### 关键结论
- 60秒限时下，所有真实API模式都没能生成完整报告。
- 卡点主要发生在原交易团队的 `Market Analyst` / `tools_market` 阶段。
- 这说明 compact schema 的收益还没有充分进入 Research Manager / Trader / Portfolio Manager 结构化输出阶段。
- 下一步优化重点应先放在 Market Analyst 工具调用阶段：
  - 缓存和复用 market tool 结果。
  - 减少重复 Market Analyst 工具轮询。
  - 或给 quick 验证模式增加更明确的市场数据预取路径，避免模型先花长时间决定要不要调用基础行情工具。

## 2026-06-24 - Market Analyst 确定性预取快路径

### 已实现
- `tradingagents/agents/analysts/market_analyst.py`
  - 新增确定性市场数据预取路径，用本地工具先拉取：
    - 已校验行情快照
    - 180日 OHLCV
    - `close_10_ema`
    - `close_50_sma`
    - `close_200_sma`
    - `rsi`
    - `macd`
    - `atr`
    - `boll_ub`
    - `boll_lb`
  - 当预取成功项不少于 3 个时，Market Analyst 直接基于已验证数据生成报告，跳过“先让模型决定是否调工具”的慢循环。
  - 当预取不足时自动回退到原来的 tool-calling 路径，避免数据不足时牺牲分析完整性。
  - 预取成功计数会排除 `no data`、`error`、`failed`、`rate limited`、`暂无数据` 等失败文本，避免错误信息误触发快路径。
  - 预取结果会做 token 友好的压缩：保留来源/说明头部和最新尾部行，省掉时间序列中间行，减少 prompt 膨胀。
  - 压缩函数严格遵守字符预算，避免长行情块重新撑大 prompt。
  - 预取快路径下提示词会明确显示“市场数据已预取、无需工具”，避免模型在没有绑定工具时仍尝试规划工具调用。
- `tradingagents/default_config.py`
  - 新增配置项 `market_prefetch_enabled`，默认开启。
  - 新增环境变量 `TRADINGAGENTS_MARKET_PREFETCH_ENABLED`，可设为 `false` 回到旧版 Market Analyst 工具调用方式。
- `tests/test_market_prefetch.py`
  - 覆盖预取成功时不绑定工具。
  - 覆盖预取不足时回退旧工具链。
  - 覆盖行情压缩逻辑会保留最新数据行。
  - 覆盖行情压缩输出不会超过字符预算。
  - 覆盖预取成功判定会拒绝限流/失败/暂无数据文本。

### 设计目的
- 针对 `reports/schema_mode_matrix_live_9x60s/matrix_summary.json` 里定位到的真实 API 卡点：
  - `Market Analyst`
  - `tools_market`
- 目标是在不减少分析成员、不降低市场判断证据质量的前提下，减少重复工具轮询和无效 LLM token。
- 这属于 AI Engineering 里的“先把确定性上下文压实，再让模型推理”的治理方式：让模型少做数据路由，多做解释和判断。

### 验证状态
- 已完成静态代码核对。
- 当前 Codex 工具层启动外部可执行程序时出现 sandbox runner 内部错误：
  - `missing field permission_profile_cwd`
- 因此本轮尚未能重新执行：
  - `pytest tests/test_market_prefetch.py`
  - 真实 API compact/full 小样本复测
- 该项不能视为完整验证通过，后续需要在执行器恢复后补跑测试和真实 API 探针。

## 2026-06-24 - Portfolio Manager 组合风控硬约束

### 已实现
- `tradingagents/recommender/candidate_ranker.py`
  - 最终排序分改为显式组件与扣分项：
    - `factor_score`
    - `sector_score`
    - `tradingagents_score`
    - `capital_flow_score`
    - `backtest_score`
    - `risk_score`
    - `liquidity_score`
    - `liquidity_penalty`
    - `concentration_penalty`
  - ranked row 新增 `score_components` 和 `score_penalties`，便于审计“为什么推荐/为什么降分”。
- `tradingagents/recommender/position_sizer.py`
  - 每只推荐的 `decision_adjustments` 新增评分构成和扣分项。
  - 每只推荐的 `decision_adjustments.candidate_context` 新增行业、来源、波动率、流动性、资金流等组合风控需要的上下文。
- 报告输出
  - 每只股票详情新增“评分构成”和“扣分项”。
  - 每只股票详情新增“组合风控调整”，展示组合预算、行业预算、压缩比例、单票调整前后仓位和最终仓位 `position_final`。
- 新增 `tradingagents/recommender/portfolio_risk.py`
  - 在单票仓位和交易参数会议之后，增加组合经理层面的总风险预算。
  - 风险预算由三类因子共同决定：
    - 用户风险偏好：`conservative` / `balanced` / `aggressive`
    - 市场状态：`risk_off` / `neutral` / `risk_on`
    - AFML 回测质量闸门：PBO代理、Deflated Sharpe代理、Walk-forward稳定性、样本质量
  - 如果推荐组合总仓位超过预算，按比例压缩所有非回避标的仓位。
  - 新增行业集中度预算：
    - `conservative`: 单行业上限 20%
    - `balanced`: 单行业上限 30%
    - `aggressive`: 单行业上限 40%
  - 如果同一行业暴露超过预算，组合经理会对该行业内标的二次压缩。
  - 缺少行业数据的 `unknown` 标的也纳入行业集中度预算，避免“数据缺失”绕过风控。
  - 如果标的已被交易参数会议或 AFML 闸门降级为“回避”，组合层强制仓位为 `0.0%`。
- `RecommendationPipeline`
  - 新增阶段日志：`组合风控`。
  - `result` 新增 `portfolio_risk`。
  - 输出目录新增 `portfolio_risk.json`。
  - Markdown/Word 报告新增“组合风控”章节，展示：
    - 风险预算
    - 调整前总仓位
    - 调整后总仓位
    - 现金比例
    - 行业预算
    - 行业暴露
    - AFML组合硬闸门
    - 组合经理压仓说明
- 新增 `tests/test_portfolio_risk.py`
  - 覆盖组合总仓位超预算时按比例压缩。
  - 覆盖单行业仓位超预算时按行业集中度压缩。
  - 覆盖 `unknown` 行业集中度超预算时也会压缩。
  - 覆盖 AFML 闸门进入每只推荐的 `decision_adjustments.portfolio_risk_control`。
  - 覆盖“回避”动作在组合层强制归零仓位。
- 新增 `tests/test_candidate_ranker_scoring.py`
  - 覆盖资金流、集中度扣分和 AFML 闸门会进入 ranked row。
- 新增 `tests/test_recommendation_report_portfolio_risk.py`
  - 覆盖 Markdown/Word 报告源 Markdown 会展示组合风控、行业预算、行业暴露和单票组合风控调整。

### 意义
- AFML 诊断现在不再只是报告展示字段，而是贯穿：
  - Candidate Ranker：压低最终排序分。
  - Position Sizer：压低单票仓位、置信度，并可把买入降级观察/回避。
  - Trade Parameter Committee：会议后再次执行 AFML 禁买/回避约束。
  - Portfolio Manager：压缩组合总风险暴露并输出现金比例。

### 验证状态
- 已完成静态代码核对。
- 由于当前 Codex shell 启动外部可执行程序仍被 `missing field permission_profile_cwd` 拦截，pytest 和真实 API 复测待执行器恢复后补跑。

## 2026-06-24 - Compact Schema 严格字段契约

### 已实现
- `tradingagents/llm_clients/structured_emulation.py`
  - prompt-level structured emulation 在 Pydantic 校验前新增严格 key 检查。
  - 模型输出少字段或多字段时，会先触发一次 repair prompt，而不是让 Pydantic 默认值悄悄吞掉缺失字段。
  - compact contract 明确说明：可选字段也必须出现，`optional` 只表示值可为 `null`，不表示 key 可以省略。
  - repair 过程新增 metrics：
    - `structured_repair_attempts`
    - `structured_repair_successes`
    - `structured_repair_failures`
    - `structured_emulation_attempts`
    - `structured_emulation_successes`
    - `structured_emulation_failures`
    - `structured_missing_field_repairs`
    - `structured_extra_field_repairs`
    - `structured_key_mismatch_repairs`
    - `structured_json_parse_repairs`
    - `structured_pydantic_repairs`
    - `structured_other_repairs`
  - 新增环境变量：
    - `TRADINGAGENTS_STRUCTURED_STRICT_KEYS=false`
    - 用于必要时关闭严格 key 检查。
- `scripts/compare_structured_schema_modes.py`
  - compact/full 对比新增 repair 次数、missing-field repair 次数和 prompt-emulation attempts/failures。
  - compact/full 对比新增：
    - `action_common_count`
    - `action_drift_rate`
    - `missing_field_issue_count`
    - `timeout_events`
  - 单模式结果新增 `portfolio_risk_json` 路径。
- `scripts/run_schema_mode_matrix.py`
  - 矩阵汇总新增 repair attempts/success/failure、prompt-emulation attempts/success/failure 与 repair rate。
  - repair rate 优先以 `structured_emulation_attempts` 为分母，避免交易参数委员会直接调用 structured emulation 时分母失真。
  - 矩阵汇总新增：
    - `structured_missing_field_issue_rate`
    - `structured_emulation_failure_rate`
    - `timeout_events`
    - `action_drift_rate`
  - 报告完整度检查现在同时要求 `complete_report.md`、`complete_report.docx`、`recommendation.json` 和 `portfolio_risk.json` 存在。
- 新增 `tests/test_structured_emulation_strict_keys.py`
  - 覆盖第一次少给可选字段时触发 repair，第二次补齐后通过，并记录 repair metrics。
  - 覆盖模型多给 extra key 时触发 repair，修正后通过，并记录 extra-field repair metrics。
- 新增 `tests/test_schema_mode_matrix_summary.py`
  - 覆盖矩阵汇总会输出字段缺失问题率、repair rate、emulation failure rate、timeout 事件和动作漂移率。
  - 覆盖报告完整度检查会要求 `portfolio_risk.json` 存在。
- `tradingagents/recommender/trade_committee.py`
  - 交易参数委员会直接调用 structured runnable 时，现在会记录统一结构化指标：
    - `structured_attempts`
    - `structured_successes`
    - `structured_failures`
    - `structured_timeout_failures`
    - `structured_pydantic_failures`
    - `structured_missing_field_failures`
  - structured runnable 返回 dict 时，必须成功转换成 `CommitteeOpinion` / `CommitteeDecision` 后才记录 `structured_successes`；转换失败会记录 failure，不再污染成功率。
- 新增 `tests/test_trade_committee_metrics.py`
  - 覆盖交易参数委员会 structured success/failure metrics。
  - 覆盖 structured dict 转换失败不会被误记为 success。

## 2026-06-24 - 验证目标完成度审计

### 已实现
- 新增 `scripts/run_validation_goal.ps1`
  - 一键运行目标验证链路：
    - targeted pytest
    - compact/full 真实 API 小样本矩阵
    - `scripts/audit_validation_goal.py`
  - 默认输出到 `reports/validation_goal_<timestamp>`。
  - 产物包括：
    - `pytest_validation.log`
    - `schema_mode_matrix/matrix_summary.json`
    - `validation_goal_audit.json`
    - `validation_goal_audit.md`
    - `validation_goal_summary.json`
  - 示例：
    - `powershell -ExecutionPolicy Bypass -File scripts/run_validation_goal.ps1 -TradeDate 2026-06-18 -ModeTimeoutSeconds 180`
  - 如果只想复用已有矩阵并跳过真实 API：
    - `powershell -ExecutionPolicy Bypass -File scripts/run_validation_goal.ps1 -SkipLiveApi`
- 新增 `scripts/audit_validation_goal.py`
  - 读取源码、`CHANGELOG_LOCAL.md` 和 matrix summary。
  - 按原始目标逐项判断：
    - compact/full schema 质量验证是否完整。
    - AFML 硬闸门是否进入 Ranker / Position Sizer / Trade Committee / Portfolio Risk。
    - 真实 API 小样本是否完整覆盖 3 组样本并生成完整报告。
    - changelog 是否记录备份路径、AFML、compact schema、环境变量和限制。
  - 输出 JSON，也可输出 Markdown。
  - 若任何目标未 complete，脚本返回非零退出码，避免误把 partial 当 complete。
- 新增 `tests/test_audit_validation_goal.py`
  - 覆盖 timeout 矩阵不能被误判完成。
  - 覆盖完整指标矩阵可让 compact schema 质量验证和真实 API 小样本验证完成。
- 新增 `tests/test_validation_goal_script_static.py`
  - 覆盖 `scripts/run_validation_goal.ps1` 包含 pytest、schema matrix 和最终审计步骤。

### 意义
- 该脚本是最终完成审计的机械检查入口。
- 当前真实 API 小样本仍未完整完成，因此该脚本预计会返回未完成；这符合目标要求，避免过早调用 goal complete。

### 意义
- 这让 compact schema 的“省 token”不以字段完整性为代价。
- 后续 compact/full 对比里的字段缺失率更有意义：少字段会成为可见失败/repair，而不是被默认值掩盖。
