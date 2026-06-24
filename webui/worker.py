from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import traceback
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _load_env(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        value = value.strip().strip('"').strip("'")
        if name and value:
            os.environ[name] = value


def emit(event: str, message: str, **extra: Any) -> None:
    payload = {
        "event": event,
        "message": message,
        "time": dt.datetime.now().strftime("%H:%M:%S"),
        **extra,
    }
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def _clean_ticker(ticker: str) -> str:
    ticker = (ticker or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9._\-^]{1,32}", ticker):
        raise ValueError("股票代码格式不正确")
    return ticker


def _clean_date(value: str) -> str:
    if not value:
        return dt.datetime.now().strftime("%Y-%m-%d")
    parsed = dt.datetime.strptime(value, "%Y-%m-%d").date()
    if parsed > dt.datetime.now().date():
        raise ValueError("分析日期不能晚于今天")
    return parsed.strftime("%Y-%m-%d")


def _section_count(final_state: dict[str, Any]) -> int:
    keys = (
        "market_report",
        "sentiment_report",
        "news_report",
        "fundamentals_report",
        "trader_investment_plan",
        "final_trade_decision",
    )
    return sum(1 for key in keys if isinstance(final_state.get(key), str) and final_state[key].strip())


def _apply_runtime_llm_settings(params: dict[str, Any]) -> None:
    settings = params.get("llm") or {}
    mode = str(settings.get("mode") or "env").strip().lower()
    if mode == "env":
        return

    provider = str(settings.get("provider") or "").strip().lower()
    model = str(settings.get("model") or "").strip()
    base_url = str(settings.get("base_url") or "").strip()
    api_key = str(settings.get("api_key") or "").strip()

    if mode == "ollama":
        provider = "ollama"
        model = model or os.environ.get("TRADINGAGENTS_QUICK_THINK_LLM") or "qwen3:latest"
        base_url = base_url or os.environ.get("OLLAMA_BASE_URL") or "http://localhost:11434/v1"
    elif mode == "api":
        provider = provider or "openai-compatible"
        if not model:
            raise ValueError("API 模式需要填写模型名")
        if not base_url and provider == "openai-compatible":
            raise ValueError("OpenAI 兼容接口需要填写接口地址")
        if not api_key and provider != "ollama":
            raise ValueError("API 模式需要填写 API Key")
    else:
        raise ValueError("未知的模型来源")

    os.environ["TRADINGAGENTS_LLM_PROVIDER"] = provider
    os.environ["TRADINGAGENTS_QUICK_THINK_LLM"] = model
    os.environ["TRADINGAGENTS_DEEP_THINK_LLM"] = model
    if base_url:
        os.environ["TRADINGAGENTS_LLM_BACKEND_URL"] = base_url
        if provider == "ollama":
            os.environ["OLLAMA_BASE_URL"] = base_url

    key_env_by_provider = {
        "openai": "OPENAI_API_KEY",
        "openai-compatible": "OPENAI_API_KEY",
        "deepseek": "DEEPSEEK_API_KEY",
        "xai": "XAI_API_KEY",
        "openrouter": "OPENROUTER_API_KEY",
        "qwen": "DASHSCOPE_API_KEY",
        "qwen-cn": "DASHSCOPE_CN_API_KEY",
        "glm": "ZHIPU_API_KEY",
        "glm-cn": "ZHIPU_CN_API_KEY",
        "minimax": "MINIMAX_API_KEY",
        "minimax-cn": "MINIMAX_CN_API_KEY",
    }
    key_env = key_env_by_provider.get(provider)
    if api_key and key_env:
        os.environ[key_env] = api_key


def run(params_path: Path) -> int:
    _load_env(PROJECT_ROOT / ".env")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    os.environ.setdefault("TRADINGAGENTS_OUTPUT_LANGUAGE", "Chinese")
    os.environ.setdefault("TRADINGAGENTS_AUTO_TRANSLATE_TO_CHINESE", "1")

    params = json.loads(params_path.read_text(encoding="utf-8"))
    try:
        params_path.unlink()
    except OSError:
        pass
    _apply_runtime_llm_settings(params)

    sys.path.insert(0, str(PROJECT_ROOT))

    from cli.main import save_report_to_disk, save_runtime_report_sections
    from cli.utils import detect_asset_type, filter_analysts_for_asset_type
    from cli.models import AnalystType
    from tradingagents.default_config import DEFAULT_CONFIG
    from tradingagents.graph.analyst_execution import build_analyst_execution_plan
    from tradingagents.graph.trading_graph import TradingAgentsGraph
    from tradingagents.localization import maybe_translate_final_state_to_chinese
    from webui.run_cards import write_report_metadata

    started_at = dt.datetime.now()
    ticker = _clean_ticker(params.get("ticker", "SPY"))
    analysis_date = _clean_date(params.get("analysis_date", ""))
    depth = int(params.get("research_depth") or 1)
    depth = max(1, min(depth, 5))
    output_language = params.get("output_language") or "Chinese"
    checkpoint = bool(params.get("checkpoint"))

    requested = params.get("analysts") or ["market", "news", "fundamentals"]
    selected = []
    for name in requested:
        try:
            selected.append(AnalystType(str(name)))
        except ValueError:
            continue
    if not selected:
        selected = [AnalystType.MARKET, AnalystType.NEWS]

    asset_type = detect_asset_type(ticker)
    selected = filter_analysts_for_asset_type(selected, asset_type)
    selected_keys = [item.value for item in selected]

    config = DEFAULT_CONFIG.copy()
    config["max_debate_rounds"] = depth
    config["max_risk_discuss_rounds"] = depth
    config["checkpoint_enabled"] = checkpoint
    config["output_language"] = output_language
    config["llm_provider"] = str(config.get("llm_provider", "openai")).lower()

    provider = config.get("llm_provider")
    quick_model = config.get("quick_think_llm")
    endpoint = config.get("backend_url") or "供应商默认地址"

    emit("start", f"开始分析 {ticker}", ticker=ticker, analysis_date=analysis_date)
    emit("config", f"模型 {quick_model} | 接口 {endpoint} | 供应商 {provider}")
    emit("progress", "准备多智能体工作流", stage="准备", percent=5)

    plan = build_analyst_execution_plan(
        selected_keys,
        concurrency_limit=config["analyst_concurrency_limit"],
    )
    graph = TradingAgentsGraph(selected_keys, config=config, debug=True)

    emit("progress", "解析标的和市场数据", stage="数据", percent=10)
    instrument_context = graph.resolve_instrument_context(ticker, asset_type.value)
    init_state = graph.propagator.create_initial_state(
        ticker,
        analysis_date,
        asset_type=asset_type.value,
        instrument_context=instrument_context,
    )
    args = graph.propagator.get_graph_args()

    trace: list[dict[str, Any]] = []
    final_state: dict[str, Any] = {}
    analyst_total = max(1, len(selected_keys))
    seen_reports: set[str] = set()
    report_map = {
        "market_report": "市场分析",
        "sentiment_report": "情绪分析",
        "news_report": "新闻分析",
        "fundamentals_report": "基本面分析",
    }

    for chunk in graph.graph.stream(init_state, **args):
        trace.append(chunk)
        final_state.update(chunk)

        for key, label in report_map.items():
            if key in chunk and key not in seen_reports:
                seen_reports.add(key)
                percent = 10 + int(35 * len(seen_reports) / analyst_total)
                emit("progress", f"{label}完成", stage=label, percent=min(percent, 45))

        if chunk.get("investment_debate_state"):
            emit("progress", "研究团队正在汇总多空观点", stage="研究", percent=58)
        if chunk.get("trader_investment_plan"):
            emit("progress", "交易计划已生成", stage="交易", percent=72)
        if chunk.get("risk_debate_state"):
            emit("progress", "风险团队正在评估方案", stage="风控", percent=84)

    if not final_state:
        raise RuntimeError("分析没有返回结果")

    emit("progress", "整理中文报告", stage="翻译", percent=90)
    final_state = maybe_translate_final_state_to_chinese(final_state, config)

    runtime_dir = Path(config["results_dir"]) / ticker / analysis_date / "reports"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    save_runtime_report_sections(final_state, runtime_dir)

    timestamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    save_dir = PROJECT_ROOT / "reports" / f"{ticker}_{timestamp}"
    report_file = save_report_to_disk(final_state, ticker, save_dir)
    docx_file = save_dir / "complete_report.docx"
    finished_at = dt.datetime.now()

    decision = ""
    try:
        decision = graph.process_signal(final_state.get("final_trade_decision", ""))
    except Exception:
        decision = ""

    write_report_metadata(
        save_dir,
        {
            "kind": "single",
            "title": f"{ticker} 分析报告",
            "ticker": ticker,
            "asset_type": asset_type.value,
            "analysis_date": analysis_date,
            "analysts": selected_keys,
            "research_depth": depth,
            "output_language": output_language,
            "provider": provider,
            "model": quick_model,
            "endpoint": endpoint,
            "started_at": started_at.isoformat(timespec="seconds"),
            "finished_at": finished_at.isoformat(timespec="seconds"),
            "duration_seconds": round((finished_at - started_at).total_seconds(), 2),
            "section_count": _section_count(final_state),
            "decision": decision,
            "data_sources": ["TradingAgents dataflows"],
        },
    )

    emit(
        "done",
        f"{ticker} 分析完成，已生成 {_section_count(final_state)} 个报告段落",
        percent=100,
        report_dir=str(save_dir),
        markdown=str(report_file),
        docx=str(docx_file),
        decision=decision,
    )
    return 0


def main() -> int:
    try:
        if len(sys.argv) != 2:
            raise ValueError("缺少任务参数文件")
        return run(Path(sys.argv[1]))
    except Exception as exc:
        emit("error", str(exc), traceback=traceback.format_exc())
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
