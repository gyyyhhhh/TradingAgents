from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tradingagents.agents.schemas import (  # noqa: E402
    PortfolioDecision,
    ResearchPlan,
    SentimentReport,
    TraderProposal,
)
from tradingagents.agents.utils.structured import (  # noqa: E402
    get_structured_metrics,
    reset_structured_metrics,
)
from tradingagents.llm_clients.structured_emulation import _schema_contract, _schema_json  # noqa: E402
from tradingagents.recommender.recommendation_pipeline import (  # noqa: E402
    RecommendationPipeline,
    save_recommendation_artifacts,
)


SCHEMAS = [TraderProposal, ResearchPlan, PortfolioDecision, SentimentReport]


class ProgressRecorder:
    def __init__(self, path: Path):
        self.path = path
        self.started = time.perf_counter()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def __call__(self, stage: str, message: str, percent: int) -> None:
        event = {
            "elapsed_seconds": round(time.perf_counter() - self.started, 3),
            "stage": stage,
            "message": message,
            "percent": percent,
        }
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")


class LLMTimingRecorder(BaseCallbackHandler):
    def __init__(self, path: Path):
        self.path = path
        self.started: dict[str, float] = {}
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _write(self, payload: dict[str, Any]) -> None:
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")

    def _start(self, run_id: Any, payload: dict[str, Any]) -> None:
        key = str(run_id)
        self.started[key] = time.perf_counter()
        self._write({"event": "start", "run_id": key, **payload})

    def on_chat_model_start(self, serialized: dict[str, Any], messages: list[list[Any]], *, run_id: Any, **kwargs: Any) -> None:
        char_count = sum(len(str(message)) for batch in messages for message in batch)
        self._start(
            run_id,
            {
                "kind": "chat_model",
                "model": _serialized_name(serialized),
                "message_batches": len(messages),
                "input_chars": char_count,
            },
        )

    def on_llm_start(self, serialized: dict[str, Any], prompts: list[str], *, run_id: Any, **kwargs: Any) -> None:
        self._start(
            run_id,
            {
                "kind": "llm",
                "model": _serialized_name(serialized),
                "prompt_count": len(prompts),
                "input_chars": sum(len(str(prompt)) for prompt in prompts),
            },
        )

    def on_llm_end(self, response: Any, *, run_id: Any, **kwargs: Any) -> None:
        key = str(run_id)
        elapsed = time.perf_counter() - self.started.pop(key, time.perf_counter())
        self._write(
            {
                "event": "end",
                "run_id": key,
                "elapsed_seconds": round(elapsed, 3),
                "llm_output": getattr(response, "llm_output", None),
            }
        )

    def on_llm_error(self, error: BaseException, *, run_id: Any, **kwargs: Any) -> None:
        key = str(run_id)
        elapsed = time.perf_counter() - self.started.pop(key, time.perf_counter())
        self._write(
            {
                "event": "error",
                "run_id": key,
                "elapsed_seconds": round(elapsed, 3),
                "error": str(error),
            }
        )


class GraphTimingRecorder(BaseCallbackHandler):
    def __init__(self, path: Path):
        self.path = path
        self.started: dict[str, float] = {}
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _write(self, payload: dict[str, Any]) -> None:
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")

    def on_chain_start(
        self,
        serialized: dict[str, Any],
        inputs: dict[str, Any],
        *,
        run_id: Any,
        parent_run_id: Any | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        name: str | None = None,
        **kwargs: Any,
    ) -> None:
        key = str(run_id)
        node_name = (metadata or {}).get("langgraph_node") or name or _serialized_name(serialized)
        self.started[key] = time.perf_counter()
        self._write(
            {
                "event": "start",
                "run_id": key,
                "parent_run_id": str(parent_run_id) if parent_run_id else "",
                "name": str(node_name),
                "raw_name": name or _serialized_name(serialized),
                "tags": tags or [],
                "metadata": metadata or {},
            }
        )

    def on_chain_end(self, outputs: dict[str, Any], *, run_id: Any, **kwargs: Any) -> None:
        key = str(run_id)
        elapsed = time.perf_counter() - self.started.pop(key, time.perf_counter())
        self._write({"event": "end", "run_id": key, "elapsed_seconds": round(elapsed, 3)})

    def on_chain_error(self, error: BaseException, *, run_id: Any, **kwargs: Any) -> None:
        key = str(run_id)
        elapsed = time.perf_counter() - self.started.pop(key, time.perf_counter())
        self._write(
            {
                "event": "error",
                "run_id": key,
                "elapsed_seconds": round(elapsed, 3),
                "error": str(error),
            }
        )


def _serialized_name(serialized: dict[str, Any] | None) -> str:
    if not serialized:
        return "unknown"
    for key in ("name", "id", "repr"):
        value = serialized.get(key)
        if value:
            return str(value)
    return str(serialized)[:160]


def _summarize_llm_events(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {
            "calls_started": 0,
            "calls_completed": 0,
            "calls_errored": 0,
            "open_calls": 0,
            "total_tokens": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
        }
    started: set[str] = set()
    ended: set[str] = set()
    errored: set[str] = set()
    durations: list[float] = []
    total_tokens = 0
    prompt_tokens = 0
    completion_tokens = 0
    timeout_errors = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        run_id = str(event.get("run_id") or "")
        kind = event.get("event")
        if kind == "start":
            started.add(run_id)
        elif kind == "end":
            ended.add(run_id)
            if isinstance(event.get("elapsed_seconds"), (int, float)):
                durations.append(float(event["elapsed_seconds"]))
            usage = ((event.get("llm_output") or {}).get("token_usage") or {})
            total_tokens += int(usage.get("total_tokens") or 0)
            prompt_tokens += int(usage.get("prompt_tokens") or 0)
            completion_tokens += int(usage.get("completion_tokens") or 0)
        elif kind == "error":
            errored.add(run_id)
            if any(marker in str(event.get("error") or "").lower() for marker in ("504", "timeout", "timed out")):
                timeout_errors += 1
    open_calls = sorted(started - ended - errored)
    return {
        "calls_started": len(started),
        "calls_completed": len(ended),
        "calls_errored": len(errored),
        "open_calls": len(open_calls),
        "open_run_ids": open_calls[:10],
        "total_tokens": total_tokens,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "timeout_errors": timeout_errors,
        "average_completed_seconds": round(sum(durations) / len(durations), 3) if durations else 0.0,
        "longest_completed_seconds": round(max(durations), 3) if durations else 0.0,
    }


def _summarize_structured_metrics(path: Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    if not path.exists():
        return counts
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line).get("event")
        except json.JSONDecodeError:
            continue
        if event:
            counts[str(event)] = counts.get(str(event), 0) + 1
    return counts


def _summarize_node_events(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"nodes_started": 0, "nodes_completed": 0, "nodes_errored": 0, "open_nodes": 0}
    starts: dict[str, str] = {}
    completed: set[str] = set()
    errored: set[str] = set()
    durations_by_name: dict[str, list[float]] = {}
    errors: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        run_id = str(event.get("run_id") or "")
        name = str(event.get("name") or "unknown")
        kind = event.get("event")
        if kind == "start":
            starts[run_id] = name
        elif kind == "end":
            completed.add(run_id)
            duration = float(event.get("elapsed_seconds") or 0)
            durations_by_name.setdefault(starts.get(run_id, name), []).append(duration)
        elif kind == "error":
            errored.add(run_id)
            duration = float(event.get("elapsed_seconds") or 0)
            node_name = starts.get(run_id, name)
            durations_by_name.setdefault(node_name, []).append(duration)
            errors.append({"run_id": run_id, "name": node_name, "error": event.get("error", "")})
    open_nodes = {run_id: name for run_id, name in starts.items() if run_id not in completed and run_id not in errored}
    slowest = sorted(
        (
            {
                "name": name,
                "calls": len(values),
                "total_seconds": round(sum(values), 3),
                "max_seconds": round(max(values), 3),
            }
            for name, values in durations_by_name.items()
        ),
        key=lambda item: item["max_seconds"],
        reverse=True,
    )
    return {
        "nodes_started": len(starts),
        "nodes_completed": len(completed),
        "nodes_errored": len(errored),
        "open_nodes": len(open_nodes),
        "open_node_names": list(open_nodes.values())[:10],
        "slowest_nodes": slowest[:10],
        "errors": errors[:10],
    }


def _schema_budget() -> dict[str, Any]:
    rows = []
    total_full = 0
    total_compact = 0
    old_mode = os.environ.get("TRADINGAGENTS_STRUCTURED_SCHEMA_MODE")
    try:
        os.environ["TRADINGAGENTS_STRUCTURED_SCHEMA_MODE"] = "compact"
        for schema in SCHEMAS:
            full = len(_schema_json(schema))
            compact = len(_schema_contract(schema))
            total_full += full
            total_compact += compact
            rows.append(
                {
                    "schema": schema.__name__,
                    "full_chars": full,
                    "compact_chars": compact,
                    "saved_chars": full - compact,
                    "saved_ratio": round((full - compact) / full, 4) if full else 0.0,
                }
            )
    finally:
        if old_mode is None:
            os.environ.pop("TRADINGAGENTS_STRUCTURED_SCHEMA_MODE", None)
        else:
            os.environ["TRADINGAGENTS_STRUCTURED_SCHEMA_MODE"] = old_mode
    return {
        "schemas": rows,
        "total_full_chars": total_full,
        "total_compact_chars": total_compact,
        "total_saved_chars_per_structured_prompt": total_full - total_compact,
    }


def _run_one_mode(args: argparse.Namespace, mode: str, output_dir: Path) -> dict[str, Any]:
    if mode == "full":
        os.environ["TRADINGAGENTS_STRUCTURED_SCHEMA_MODE"] = "full"
    else:
        os.environ["TRADINGAGENTS_STRUCTURED_SCHEMA_MODE"] = "compact"

    reset_structured_metrics()
    started = time.perf_counter()
    mode_dir = output_dir / mode
    mode_dir.mkdir(parents=True, exist_ok=True)
    progress_log = mode_dir / "progress.jsonl"
    llm_events_log = mode_dir / "llm_events.jsonl"
    node_events_log = mode_dir / "node_events.jsonl"
    structured_metrics_log = mode_dir / "structured_metrics.jsonl"
    old_metrics_file = os.environ.get("TRADINGAGENTS_STRUCTURED_METRICS_FILE")
    os.environ["TRADINGAGENTS_STRUCTURED_METRICS_FILE"] = str(structured_metrics_log)
    try:
        callbacks = [] if args.skip_core_team else [
            LLMTimingRecorder(llm_events_log),
            GraphTimingRecorder(node_events_log),
        ]
        pipeline = RecommendationPipeline(
            run_tradingagents=not args.skip_core_team,
            progress=ProgressRecorder(progress_log),
            llm_callbacks=callbacks,
        )
        result = pipeline.recommend(
            market=args.market,
            universe=args.universe,
            trade_date=args.trade_date,
            horizon=args.horizon,
            top_k=args.top_k,
            risk_level=args.risk_level,
            candidate_analysis_depth=args.candidate_analysis_depth,
            research_depth=args.research_depth,
            save_dir=mode_dir,
        )
        markdown_path, docx_path, json_path = save_recommendation_artifacts(result, mode_dir)
        portfolio_risk_path = mode_dir / "portfolio_risk.json"
        recommendations = result.get("recommendations") or []
        return {
            "mode": mode,
            "ok": True,
            "elapsed_seconds": round(time.perf_counter() - started, 3),
            "metrics": get_structured_metrics() or _summarize_structured_metrics(structured_metrics_log),
            "llm_event_summary": _summarize_llm_events(llm_events_log),
            "node_event_summary": _summarize_node_events(node_events_log),
            "recommendation_count": len(recommendations),
            "actions": {item.get("symbol"): item.get("action") for item in recommendations},
            "confidence": {item.get("symbol"): item.get("confidence") for item in recommendations},
            "positions": {item.get("symbol"): item.get("position") for item in recommendations},
            "warnings_count": len(result.get("warnings") or []),
            "progress_log": str(progress_log),
            "llm_events_log": str(llm_events_log),
            "node_events_log": str(node_events_log),
            "structured_metrics_log": str(structured_metrics_log),
            "markdown": str(markdown_path),
            "docx": str(docx_path),
            "json": str(json_path),
            "portfolio_risk_json": str(portfolio_risk_path),
        }
    except Exception as exc:
        return {
            "mode": mode,
            "ok": False,
            "elapsed_seconds": round(time.perf_counter() - started, 3),
            "metrics": get_structured_metrics() or _summarize_structured_metrics(structured_metrics_log),
            "llm_event_summary": _summarize_llm_events(llm_events_log),
            "node_event_summary": _summarize_node_events(node_events_log),
            "progress_log": str(progress_log),
            "llm_events_log": str(llm_events_log),
            "node_events_log": str(node_events_log),
            "structured_metrics_log": str(structured_metrics_log),
            "error": str(exc),
        }
    finally:
        if old_metrics_file is None:
            os.environ.pop("TRADINGAGENTS_STRUCTURED_METRICS_FILE", None)
        else:
            os.environ["TRADINGAGENTS_STRUCTURED_METRICS_FILE"] = old_metrics_file


def _child_run_mode(args_dict: dict[str, Any], mode: str, output_dir: str, queue: Any) -> None:
    try:
        result = _run_one_mode(argparse.Namespace(**args_dict), mode, Path(output_dir))
    except BaseException as exc:
        result = {"mode": mode, "ok": False, "error": f"child process failed: {exc}"}
    queue.put(result)


def _run_one_mode_with_timeout(args: argparse.Namespace, mode: str, output_dir: Path) -> dict[str, Any]:
    timeout = float(getattr(args, "mode_timeout_seconds", 0.0) or 0.0)
    if timeout <= 0:
        return _run_one_mode(args, mode, output_dir)

    ctx = mp.get_context("spawn")
    queue = ctx.Queue()
    args_dict = vars(args).copy()
    process = ctx.Process(target=_child_run_mode, args=(args_dict, mode, str(output_dir), queue))
    started = time.perf_counter()
    process.start()
    process.join(timeout)
    if process.is_alive():
        process.terminate()
        process.join(10)
        mode_dir = output_dir / mode
        mode_dir.mkdir(parents=True, exist_ok=True)
        metrics_from_file = _summarize_structured_metrics(mode_dir / "structured_metrics.jsonl")
        return {
            "mode": mode,
            "ok": False,
            "elapsed_seconds": round(time.perf_counter() - started, 3),
            "metrics": metrics_from_file,
            "llm_event_summary": _summarize_llm_events(mode_dir / "llm_events.jsonl"),
            "node_event_summary": _summarize_node_events(mode_dir / "node_events.jsonl"),
            "progress_log": str(mode_dir / "progress.jsonl"),
            "llm_events_log": str(mode_dir / "llm_events.jsonl"),
            "node_events_log": str(mode_dir / "node_events.jsonl"),
            "structured_metrics_log": str(mode_dir / "structured_metrics.jsonl"),
            "error": f"mode timed out after {timeout:.0f}s and was terminated",
            "timeout": True,
        }
    if not queue.empty():
        return queue.get()
    return {
        "mode": mode,
        "ok": False,
        "elapsed_seconds": round(time.perf_counter() - started, 3),
        "metrics": {},
        "error": f"mode process exited with code {process.exitcode} without returning a result",
    }


def _compare(compact: dict[str, Any], full: dict[str, Any]) -> dict[str, Any]:
    compact_actions = compact.get("actions") or {}
    full_actions = full.get("actions") or {}
    common = sorted(set(compact_actions) & set(full_actions))
    action_drift = [
        {
            "symbol": symbol,
            "compact": compact_actions.get(symbol),
            "full": full_actions.get(symbol),
        }
        for symbol in common
        if compact_actions.get(symbol) != full_actions.get(symbol)
    ]
    common_count = len(common)
    return {
        "common_symbols": common,
        "action_common_count": common_count,
        "action_drift_count": len(action_drift),
        "action_drift_rate": round(len(action_drift) / common_count, 4) if common_count else 0.0,
        "action_drift": action_drift,
        "compact_fallbacks": (compact.get("metrics") or {}).get("fallback_used", 0),
        "full_fallbacks": (full.get("metrics") or {}).get("fallback_used", 0),
        "compact_structured_failures": (compact.get("metrics") or {}).get("structured_failures", 0),
        "full_structured_failures": (full.get("metrics") or {}).get("structured_failures", 0),
        "compact_structured_repairs": (compact.get("metrics") or {}).get("structured_repair_attempts", 0),
        "full_structured_repairs": (full.get("metrics") or {}).get("structured_repair_attempts", 0),
        "compact_missing_field_repairs": (compact.get("metrics") or {}).get("structured_missing_field_repairs", 0),
        "full_missing_field_repairs": (full.get("metrics") or {}).get("structured_missing_field_repairs", 0),
        "compact_structured_emulation_attempts": (compact.get("metrics") or {}).get("structured_emulation_attempts", 0),
        "full_structured_emulation_attempts": (full.get("metrics") or {}).get("structured_emulation_attempts", 0),
        "compact_structured_emulation_failures": (compact.get("metrics") or {}).get("structured_emulation_failures", 0),
        "full_structured_emulation_failures": (full.get("metrics") or {}).get("structured_emulation_failures", 0),
        "compact_missing_field_issue_count": (
            (compact.get("metrics") or {}).get("structured_missing_field_failures", 0)
            + (compact.get("metrics") or {}).get("structured_missing_field_repairs", 0)
        ),
        "full_missing_field_issue_count": (
            (full.get("metrics") or {}).get("structured_missing_field_failures", 0)
            + (full.get("metrics") or {}).get("structured_missing_field_repairs", 0)
        ),
        "compact_timeout_events": (
            (compact.get("metrics") or {}).get("structured_timeout_failures", 0)
            + ((compact.get("llm_event_summary") or {}).get("timeout_errors", 0))
            + (1 if compact.get("timeout") else 0)
        ),
        "full_timeout_events": (
            (full.get("metrics") or {}).get("structured_timeout_failures", 0)
            + ((full.get("llm_event_summary") or {}).get("timeout_errors", 0))
            + (1 if full.get("timeout") else 0)
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare compact vs full structured-output schema modes.")
    parser.add_argument("--market", default="us")
    parser.add_argument("--universe", default="NVDA,MSFT,TSLA")
    parser.add_argument("--trade-date", default=date.today().isoformat())
    parser.add_argument("--horizon", default="swing")
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--risk-level", default="balanced")
    parser.add_argument("--candidate-analysis-depth", default="quick", choices=["quick", "deep"])
    parser.add_argument("--research-depth", type=int, default=1)
    parser.add_argument(
        "--skip-core-team",
        action="store_true",
        help="Run the outer recommendation pipeline only. Use this for dry runs without real LLM calls.",
    )
    parser.add_argument(
        "--modes",
        default="both",
        choices=["both", "compact", "full"],
        help="Run both schema modes or only one mode. Single-mode runs are useful for long live API tests.",
    )
    parser.add_argument(
        "--output-dir",
        default=str(PROJECT_ROOT / "reports" / f"schema_mode_compare_{int(time.time())}"),
    )
    parser.add_argument(
        "--mode-timeout-seconds",
        type=float,
        default=0.0,
        help="Terminate each schema-mode subprocess after this many seconds. 0 disables subprocess timeout.",
    )
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    old_mode = os.environ.get("TRADINGAGENTS_STRUCTURED_SCHEMA_MODE")
    compact: dict[str, Any] | None = None
    full: dict[str, Any] | None = None
    try:
        if args.modes in {"both", "compact"}:
            compact = _run_one_mode_with_timeout(args, "compact", output_dir)
            (output_dir / "compact_summary.json").write_text(
                json.dumps(compact, ensure_ascii=False, indent=2, default=str),
                encoding="utf-8",
            )
        if args.modes in {"both", "full"}:
            full = _run_one_mode_with_timeout(args, "full", output_dir)
            (output_dir / "full_summary.json").write_text(
                json.dumps(full, ensure_ascii=False, indent=2, default=str),
                encoding="utf-8",
            )
    finally:
        if old_mode is None:
            os.environ.pop("TRADINGAGENTS_STRUCTURED_SCHEMA_MODE", None)
        else:
            os.environ["TRADINGAGENTS_STRUCTURED_SCHEMA_MODE"] = old_mode

    payload = {
        "input": {
            "market": args.market,
            "universe": args.universe,
            "trade_date": args.trade_date,
            "horizon": args.horizon,
            "top_k": args.top_k,
            "risk_level": args.risk_level,
            "candidate_analysis_depth": args.candidate_analysis_depth,
            "research_depth": args.research_depth,
            "skip_core_team": args.skip_core_team,
        },
        "schema_budget": _schema_budget(),
        "compact": compact,
        "full": full,
        "comparison": _compare(compact, full) if compact and full else {},
    }
    comparison_path = output_dir / "comparison.json"
    comparison_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    ok = all(item.get("ok") for item in (compact, full) if item is not None)
    print(json.dumps({"comparison": str(comparison_path), "ok": ok, "modes": args.modes}, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
