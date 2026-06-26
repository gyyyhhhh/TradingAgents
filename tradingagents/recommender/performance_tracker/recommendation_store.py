from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .schemas import RecommendationSnapshot, RecommendationSymbolSnapshot
from .serialization import model_to_dict, validate_model, write_json


PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_TRACKING_DIR = PROJECT_ROOT / "local_state" / "recommendation_tracking"


def snapshots_dir(root: Path | str | None = None) -> Path:
    return Path(root or DEFAULT_TRACKING_DIR) / "snapshots"


def _safe_component(value: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in str(value))[:80] or "unknown"


def _first_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).replace(",", "")
    match = re.search(r"-?\d+(?:\.\d+)?", text)
    if not match:
        return None
    number = float(match.group(0))
    if "%" in text and abs(number) > 1:
        return number / 100.0
    return number


def _position_float(item: dict[str, Any]) -> float | None:
    for key in ("recommended_position", "position_final", "position"):
        value = _first_float(item.get(key))
        if value is not None:
            return value
    adjustments = item.get("decision_adjustments") or {}
    for nested in ("portfolio_risk_control", "backtest_gate"):
        value = _first_float((adjustments.get(nested) or {}).get("position_final"))
        if value is not None:
            return value
    return None


def _list_of_strings(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item) for item in value if str(item).strip()]
    return [str(value)] if str(value).strip() else []


def _sector_map(payload: dict[str, Any]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for item in payload.get("screened_candidates") or []:
        symbol = str(item.get("symbol") or "").strip()
        if symbol:
            mapping[symbol] = str(item.get("sector") or "unknown")
    for item in payload.get("recommendations") or []:
        symbol = str(item.get("symbol") or "").strip()
        sector = item.get("sector")
        if symbol and sector:
            mapping[symbol] = str(sector)
    return mapping


def snapshot_from_recommendation_json(
    recommendation_json: Path | str,
    *,
    run_id: str | None = None,
    model_version: str = "stable-20260626-portfolio-risk-v1",
) -> RecommendationSnapshot:
    path = Path(recommendation_json)
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if "symbols" in payload and "recommendations" not in payload:
        return validate_model(RecommendationSnapshot, payload)

    sectors = _sector_map(payload)
    recommendations = payload.get("recommendations") or []
    symbols: list[RecommendationSymbolSnapshot] = []
    for raw in recommendations:
        symbol = str(raw.get("symbol") or "").strip()
        if not symbol:
            continue
        price_basis = raw.get("price_basis") or {}
        entry_price = (
            _first_float(raw.get("entry_price"))
            or _first_float(raw.get("reference_price"))
            or _first_float(price_basis.get("reference_price"))
            or _first_float(raw.get("entry_price_range"))
        )
        item = RecommendationSymbolSnapshot(
            symbol=symbol,
            action=str(raw.get("action") or "WATCH").upper(),
            rank=int(raw["rank"]) if raw.get("rank") is not None else None,
            final_score=_first_float(raw.get("final_score")),
            confidence=_first_float(raw.get("confidence")),
            recommended_position=_position_float(raw),
            entry_price=entry_price,
            stop_loss=_first_float(raw.get("stop_loss_price")) or _first_float(raw.get("stop_loss")),
            take_profit=_first_float(raw.get("take_profit_price")) or _first_float(raw.get("take_profit")),
            sector=str(raw.get("sector") or sectors.get(symbol) or "unknown"),
            reasons=_list_of_strings(raw.get("reasons") or raw.get("core_reasons")),
            risk_flags=_list_of_strings(raw.get("risk_flags") or raw.get("main_risks")),
            source=raw,
        )
        symbols.append(item)

    inferred_run_id = run_id or path.parent.name or path.stem
    return RecommendationSnapshot(
        run_id=str(inferred_run_id),
        trade_date=str(payload.get("trade_date") or ""),
        market=str(payload.get("market") or payload.get("asset_class") or "unknown"),
        universe=str(payload.get("universe") or ""),
        model_version=str(payload.get("model_version") or model_version),
        horizon=str(payload.get("horizon") or ""),
        risk_level=str(payload.get("risk_level") or ""),
        symbols=symbols,
        metadata={
            "source_path": str(path),
            "candidate_analysis_depth": payload.get("candidate_analysis_depth"),
            "started_at": payload.get("started_at"),
            "finished_at": payload.get("finished_at"),
        },
    )


def save_snapshot(snapshot: RecommendationSnapshot, root: Path | str | None = None) -> Path:
    directory = snapshots_dir(root)
    filename = f"{_safe_component(snapshot.trade_date)}_{_safe_component(snapshot.run_id)}.json"
    return write_json(directory / filename, snapshot)


def load_snapshot(path: Path | str) -> RecommendationSnapshot:
    return validate_model(RecommendationSnapshot, json.loads(Path(path).read_text(encoding="utf-8-sig")))


def query_snapshots(
    *,
    root: Path | str | None = None,
    run_id: str | None = None,
    trade_date: str | None = None,
    market: str | None = None,
) -> list[RecommendationSnapshot]:
    directory = snapshots_dir(root)
    if not directory.exists():
        return []
    rows: list[RecommendationSnapshot] = []
    for path in sorted(directory.glob("*.json")):
        snapshot = load_snapshot(path)
        if run_id and snapshot.run_id != run_id:
            continue
        if trade_date and snapshot.trade_date != trade_date:
            continue
        if market and snapshot.market != market:
            continue
        rows.append(snapshot)
    return rows


def snapshot_to_dict(snapshot: RecommendationSnapshot) -> dict[str, Any]:
    return model_to_dict(snapshot)
