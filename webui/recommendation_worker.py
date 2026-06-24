from __future__ import annotations

import datetime as dt
import json
import os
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


def _apply_runtime_llm_settings(params: dict[str, Any]) -> None:
    from webui.worker import _apply_runtime_llm_settings as apply_settings

    apply_settings(params)


def _clean_date(value: str) -> str:
    if not value:
        return dt.datetime.now().strftime("%Y-%m-%d")
    parsed = dt.datetime.strptime(value, "%Y-%m-%d").date()
    if parsed > dt.datetime.now().date():
        raise ValueError("荐股日期不能晚于今天")
    return parsed.strftime("%Y-%m-%d")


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

    from tradingagents.default_config import DEFAULT_CONFIG
    from tradingagents.recommender.recommendation_pipeline import (
        RecommendationPipeline,
        save_recommendation_artifacts,
    )
    from webui.run_cards import write_report_metadata

    started_at = dt.datetime.now()
    market = str(params.get("market") or "us").lower()
    horizon = str(params.get("horizon") or "swing").lower()
    top_k = max(1, min(int(params.get("top_k") or params.get("max_picks") or 5), 10))
    risk_level = str(params.get("risk_level") or "balanced").lower()
    analysis_depth = str(params.get("candidate_analysis_depth") or "quick").lower()
    research_depth = max(1, min(int(params.get("research_depth") or 3), 5))
    trade_date = _clean_date(str(params.get("trade_date") or params.get("analysis_date") or ""))
    universe = str(params.get("universe") or "").strip()

    config = DEFAULT_CONFIG.copy()
    config["checkpoint_enabled"] = False
    config["output_language"] = "Chinese"
    config["max_debate_rounds"] = research_depth
    config["max_risk_discuss_rounds"] = research_depth
    config["llm_provider"] = str(config.get("llm_provider", "openai")).lower()

    save_dir = PROJECT_ROOT / "reports" / f"recommendation_{market}_{horizon}_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"

    emit("start", "开始动态路由荐股", market=market, horizon=horizon, top_k=top_k)
    emit(
        "config",
        f"模型 {config.get('quick_think_llm')} | 接口 {config.get('backend_url') or '供应商默认地址'} | 供应商 {config.get('llm_provider')}",
    )

    def progress(stage: str, message: str, percent: int) -> None:
        emit("progress", message, stage=stage, percent=percent)

    pipeline = RecommendationPipeline(config=config, progress=progress, run_tradingagents=True)
    result = pipeline.recommend(
        market=market,
        universe=universe,
        trade_date=trade_date,
        horizon=horizon,
        top_k=top_k,
        risk_level=risk_level,
        candidate_analysis_depth=analysis_depth,
        research_depth=research_depth,
        save_dir=save_dir,
    )

    emit("progress", "保存荐股原文、Word 和 JSON 报告", stage="保存", percent=94)
    markdown_path, docx_path, json_path = save_recommendation_artifacts(result, save_dir)
    finished_at = dt.datetime.now()
    recommendations = result.get("recommendations") or []
    write_report_metadata(
        save_dir,
        {
            "kind": "recommendation",
            "title": f"{str(result.get('market') or market).upper()} 动态路由荐股",
            "market": result.get("market"),
            "horizon": result.get("horizon"),
            "risk_level": risk_level,
            "candidate_analysis_depth": analysis_depth,
            "candidate_count": len(recommendations),
            "selected_symbols": [item.get("symbol") for item in recommendations],
            "provider": config.get("llm_provider"),
            "model": config.get("quick_think_llm"),
            "endpoint": config.get("backend_url") or "供应商默认地址",
            "started_at": started_at.isoformat(timespec="seconds"),
            "finished_at": finished_at.isoformat(timespec="seconds"),
            "duration_seconds": round((finished_at - started_at).total_seconds(), 2),
            "warnings_count": len(result.get("warnings") or []),
            "data_sources": ["RecommendationPipeline", "TradingAgentsGraph", "free_ohlcv"],
            "json_report": str(json_path),
        },
    )
    top = recommendations[0] if recommendations else {}
    decision = f"第一名 {top.get('symbol', '-')} {top.get('action', '')} 仓位 {top.get('position', '-')}"
    emit(
        "done",
        "动态路由荐股报告已生成",
        percent=100,
        report_dir=str(save_dir),
        markdown=str(markdown_path),
        docx=str(docx_path),
        json=str(json_path),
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
