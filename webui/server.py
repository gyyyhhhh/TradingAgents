from __future__ import annotations

import datetime as dt
import html
import importlib.util
import json
import mimetypes
import os
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from webui.run_cards import infer_report_metadata, load_report_metadata, summarize_metadata, write_report_metadata


PROJECT_ROOT = Path(__file__).resolve().parents[1]
STATIC_ROOT = Path(__file__).resolve().parent / "static"
JOBS_ROOT = Path(__file__).resolve().parent / ".jobs"
REPORTS_ROOT = PROJECT_ROOT / "reports"
ASSETS_ROOT = PROJECT_ROOT / "assets"
HOST = "127.0.0.1"
DEFAULT_PORT = 8799
BACKUP_PORTS = (8800, 8801, 8802, 8899, 8999)


class Job:
    def __init__(self, job_id: str, params: dict, process: subprocess.Popen):
        self.id = job_id
        self.params = params
        self.process = process
        self.logs: list[dict] = []
        self.status = "running"
        self.result: dict | None = None
        self.started_at = dt.datetime.now().isoformat(timespec="seconds")
        self.finished_at: str | None = None
        self.returncode: int | None = None
        self.lock = threading.Lock()

    def add_log(self, item: dict) -> None:
        with self.lock:
            self.logs.append(item)
            self.logs = self.logs[-500:]
            if item.get("event") == "done":
                self.result = item
                self.status = "done"
            elif item.get("event") == "error":
                self.status = "error"

    def finish(self, returncode: int) -> None:
        with self.lock:
            self.returncode = returncode
            self.finished_at = dt.datetime.now().isoformat(timespec="seconds")
            if self.status == "running":
                self.status = "done" if returncode == 0 else "error"

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "id": self.id,
                "params": _redact_params(self.params),
                "status": self.status,
                "logs": list(self.logs),
                "result": self.result,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
                "returncode": self.returncode,
            }


JOBS: dict[str, Job] = {}


def _redact_params(params: dict) -> dict:
    redacted = json.loads(json.dumps(params, ensure_ascii=False))
    llm = redacted.get("llm")
    if isinstance(llm, dict) and llm.get("api_key"):
        key = str(llm["api_key"])
        llm["api_key"] = f"****{key[-4:]}" if len(key) >= 4 else "****"
    return redacted


def _server_log(message: str) -> None:
    try:
        log_dir = Path(__file__).resolve().parent / ".jobs"
        log_dir.mkdir(exist_ok=True)
        log_path = log_dir / "server.log"
        timestamp = dt.datetime.now().isoformat(timespec="seconds")
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(f"[{timestamp}] {message}\n")
    except OSError:
        pass


def _jsonable(value):
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (dt.date, dt.datetime, Path)):
        return str(value)
    module = value.__class__.__module__ if value is not None else ""
    if module.startswith("numpy"):
        try:
            return value.item()
        except Exception:
            return str(value)
    if module.startswith("pandas"):
        try:
            if hasattr(value, "isoformat"):
                return value.isoformat()
        except Exception:
            pass
        return str(value)
    return value


def _json(handler: BaseHTTPRequestHandler, payload: dict, status: int = 200) -> None:
    body = json.dumps(_jsonable(payload), ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _read_body(handler: BaseHTTPRequestHandler) -> dict:
    length = int(handler.headers.get("Content-Length") or 0)
    if length <= 0:
        return {}
    raw = handler.rfile.read(length)
    return json.loads(raw.decode("utf-8"))


def _api_key_env_for_provider(provider: str) -> str | None:
    try:
        from tradingagents.llm_clients.api_key_env import PROVIDER_API_KEY_ENV

        return PROVIDER_API_KEY_ENV.get(provider.lower())
    except Exception:
        fallback = {
            "openai": "OPENAI_API_KEY",
            "openai-compatible": "OPENAI_API_KEY",
            "anthropic": "ANTHROPIC_API_KEY",
            "google": "GOOGLE_API_KEY",
            "azure": "AZURE_OPENAI_API_KEY",
            "xai": "XAI_API_KEY",
            "deepseek": "DEEPSEEK_API_KEY",
            "qwen": "DASHSCOPE_API_KEY",
            "qwen-cn": "DASHSCOPE_CN_API_KEY",
            "glm": "ZHIPU_API_KEY",
            "glm-cn": "ZHIPU_CN_API_KEY",
            "minimax": "MINIMAX_API_KEY",
            "minimax-cn": "MINIMAX_CN_API_KEY",
            "openrouter": "OPENROUTER_API_KEY",
            "ollama": None,
        }
        return fallback.get(provider.lower())


def _clean_env_value(name: str, value: str) -> str:
    text = str(value or "").strip()
    if "\n" in text or "\r" in text:
        raise ValueError(f"{name} 不能包含换行")
    return text


def _write_env_updates(updates: dict[str, str | None]) -> None:
    env_path = PROJECT_ROOT / ".env"
    lines = env_path.read_text(encoding="utf-8-sig").splitlines() if env_path.exists() else []
    seen: set[str] = set()
    output: list[str] = []

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            output.append(line)
            continue
        key, _old_value = line.split("=", 1)
        key = key.strip()
        if key not in updates:
            output.append(line)
            continue
        seen.add(key)
        value = updates[key]
        if value is None or value == "":
            continue
        output.append(f"{key}={value}")

    for key, value in updates.items():
        if key in seen or value is None or value == "":
            continue
        output.append(f"{key}={value}")

    env_path.write_text("\n".join(output).rstrip() + "\n", encoding="utf-8")

    for key, value in updates.items():
        if value is None or value == "":
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def _apply_global_model_config(payload: dict) -> dict:
    provider = _clean_env_value("provider", payload.get("provider") or "").lower()
    model = _clean_env_value("model", payload.get("model") or "")
    base_url = _clean_env_value("base_url", payload.get("base_url") or "")
    api_key = _clean_env_value("api_key", payload.get("api_key") or "")
    if not provider:
        raise ValueError("缺少模型供应商")
    if not model:
        raise ValueError("缺少模型名")
    if provider == "openai-compatible" and not base_url:
        raise ValueError("OpenAI 兼容接口需要 Base URL")

    key_env = _api_key_env_for_provider(provider)
    if key_env and not api_key:
        raise ValueError("缺少 API Key")

    updates: dict[str, str | None] = {
        "TRADINGAGENTS_LLM_PROVIDER": provider,
        "TRADINGAGENTS_QUICK_THINK_LLM": model,
        "TRADINGAGENTS_DEEP_THINK_LLM": model,
        "TRADINGAGENTS_LLM_BACKEND_URL": base_url or None,
    }
    if provider == "ollama":
        updates["OLLAMA_BASE_URL"] = base_url or "http://localhost:11434/v1"
    if key_env and api_key:
        updates[key_env] = api_key

    _write_env_updates(updates)
    return _load_env_preview()


def _safe_path(root: Path, raw: str) -> Path | None:
    rel = unquote(raw).lstrip("/").replace("/", os.sep)
    target = (root / rel).resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError:
        return None
    return target


def _serve_file(handler: BaseHTTPRequestHandler, path: Path) -> None:
    if not path.exists() or not path.is_file():
        handler.send_error(HTTPStatus.NOT_FOUND)
        return
    content_type = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    data = path.read_bytes()
    handler.send_response(HTTPStatus.OK)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


def _load_env_preview() -> dict:
    env_path = PROJECT_ROOT / ".env"
    values: dict[str, str] = {}
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8-sig").splitlines():
            if "=" not in line or line.strip().startswith("#"):
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    provider = values.get("TRADINGAGENTS_LLM_PROVIDER", "") or os.environ.get("TRADINGAGENTS_LLM_PROVIDER", "")
    key_env = _api_key_env_for_provider(provider or "openai") or "OPENAI_API_KEY"
    api_key = os.environ.get(key_env) or values.get(key_env) or ""
    fred_key = (
        os.environ.get("FRED_API_KEY")
        or os.environ.get("TRADINGAGENTS_FRED_API_KEY")
        or values.get("FRED_API_KEY")
        or values.get("TRADINGAGENTS_FRED_API_KEY")
        or ""
    )
    return {
        "provider": provider,
        "quick_model": values.get("TRADINGAGENTS_QUICK_THINK_LLM", ""),
        "deep_model": values.get("TRADINGAGENTS_DEEP_THINK_LLM", ""),
        "endpoint": values.get("TRADINGAGENTS_LLM_BACKEND_URL", ""),
        "key_suffix": api_key[-4:] if len(api_key) >= 4 else "",
        "key_env": key_env or "",
        "fred_key_suffix": fred_key[-4:] if len(fred_key) >= 4 else "",
        "rsshub_base_url": values.get("RSSHUB_BASE_URL", ""),
    }


def _doctor_check(name: str, status: str, message: str, impact: str = "") -> dict:
    return {"name": name, "status": status, "message": message, "impact": impact}


def _package_status(package: str, label: str | None = None, impact: str = "") -> dict:
    label = label or package
    if importlib.util.find_spec(package) is None:
        return _doctor_check(label, "error", "未安装", impact)
    return _doctor_check(label, "ready", "已安装", "")


def _optional_package_status(package: str, label: str, impact: str = "") -> dict:
    if importlib.util.find_spec(package) is None:
        return _doctor_check(label, "warn", "可选增强包未安装", impact)
    return _doctor_check(label, "ready", "已安装", "")


def _rsshub_status() -> dict:
    env_values = _load_env_preview()
    base_url = (os.environ.get("RSSHUB_BASE_URL") or env_values.get("rsshub_base_url") or "").strip()
    if not base_url or base_url == "https://rsshub.example.com":
        return _doctor_check("RSSHub 事件源", "warn", "未配置 RSSHUB_BASE_URL", "可选新闻/事件源；未配置时自动跳过")
    return _doctor_check("RSSHub 事件源", "ready", base_url, "已作为新闻备用源接入")


def _check_ollama(base_url: str) -> dict:
    url = base_url.strip() or "http://localhost:11434/v1"
    health_url = url.rstrip("/")
    if health_url.endswith("/v1"):
        health_url = health_url[:-3]
    try:
        with urllib.request.urlopen(health_url + "/api/tags", timeout=3) as response:
            if response.status == 200:
                return _doctor_check("本地 Ollama", "ready", f"可连接：{health_url}")
    except Exception as exc:
        return _doctor_check("本地 Ollama", "warn", f"未连接：{exc}", "选择本地 Ollama 模型时会失败")
    return _doctor_check("本地 Ollama", "warn", f"状态未知：{health_url}", "选择本地 Ollama 模型时可能失败")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


def _data_sources_payload() -> dict:
    try:
        from tradingagents.dataflows.a_share import (
            get_a_share_ohlcv_source_cooldown_snapshot,
            get_quote_source_cooldown_snapshot,
        )
        from tradingagents.dataflows.fred import get_fred_cache_snapshot
        from tradingagents.dataflows.interface import (
            get_data_source_chains,
            get_vendor_cache_snapshot,
            get_vendor_cooldown_snapshot,
            get_vendor_throttle_snapshot,
        )
        from tradingagents.dataflows.market_data_validator import get_live_quote_cooldown_snapshot
        from tradingagents.dataflows.stockstats_utils import (
            get_ohlcv_source_cooldown_snapshot,
            get_yfinance_cooldown_snapshot,
        )
        from tradingagents.dataflows.utils import public_data_timeout

        cooldowns = list(get_vendor_cooldown_snapshot())
        yfinance_cooldown = get_yfinance_cooldown_snapshot()
        if yfinance_cooldown:
            cooldowns.append(yfinance_cooldown)
        cooldowns.extend(get_ohlcv_source_cooldown_snapshot())
        cooldowns.extend(get_a_share_ohlcv_source_cooldown_snapshot())
        cooldowns.extend(get_quote_source_cooldown_snapshot())
        cooldowns.extend(get_live_quote_cooldown_snapshot())
        return {
            "public_timeout_seconds": public_data_timeout(),
            "vendor_cooldown_seconds": _env_int("TRADINGAGENTS_VENDOR_COOLDOWN_SECONDS", 600),
            "yfinance_cooldown_seconds": _env_int("TRADINGAGENTS_YFINANCE_COOLDOWN_SECONDS", 900),
            "a_share_quote_cooldown_seconds": _env_int("TRADINGAGENTS_A_SHARE_QUOTE_COOLDOWN_SECONDS", 180),
            "live_quote_cooldown_seconds": _env_int("TRADINGAGENTS_LIVE_QUOTE_COOLDOWN_SECONDS", 300),
            "chains": get_data_source_chains(),
            "cache": get_vendor_cache_snapshot(),
            "fred": get_fred_cache_snapshot(),
            "throttle": get_vendor_throttle_snapshot(),
            "cooldowns": cooldowns,
            "notes": [
                "市场验证快照会在近当前分析日期附加免费公共报价：A 股 Sina/Tencent，港股 Tencent -> Sina，美股 Tencent -> Sina -> Nasdaq，加密 OKX -> Binance。",
                "当前默认优先使用免费、低限流或无需 key 的公共源。",
                "相同数据请求会短时间复用内存/磁盘成功缓存，跨任务可复用；错误和空数据不会写入缓存。",
                "公共源按 vendor 自动轻量节流，降低批量荐股时触发限流的概率。",
                "美股/港股当前行情优先 Tencent 公共源；yfinance/Alpha Vantage 只作为末级兜底。",
                "公共源没有官方 SLA；缺失数据会明确标注，不允许模型编造。",
                "FRED 已作为宏观指标源接入，用于利率、通胀、就业、GDP、美元和油价等 release-lagged 数据。",
            ],
        }
    except Exception as exc:
        return {
            "error": str(exc),
            "chains": {},
            "cache": {"entries": 0, "by_method": {}, "items": []},
            "fred": {"entries": 0, "enabled": True},
            "throttle": {"enabled_vendors": 0, "vendors": []},
            "cooldowns": [],
            "notes": ["数据源状态读取失败，详情见 error 字段。"],
        }


def _doctor_payload(server_port: int | None = None) -> dict:
    config = _load_env_preview()
    provider = config.get("provider") or ""
    model = config.get("quick_model") or config.get("deep_model") or ""
    endpoint = config.get("endpoint") or ""
    data_sources = _data_sources_payload()
    checks: list[dict] = []

    checks.append(
        _doctor_check(
            "LLM 配置",
            "ready" if provider and model else "error",
            f"供应商={provider or '-'}，模型={model or '-'}",
            "" if provider and model else "请先配置模型来源和模型名",
        )
    )
    checks.append(
        _doctor_check(
            "API Key",
            "ready" if config.get("key_suffix") or provider == "ollama" else "warn",
            f"密钥 ****{config.get('key_suffix')}" if config.get("key_suffix") else "未检测到密钥",
            "API 模式下需要有效 key；Ollama 模式不需要",
        )
    )
    checks.append(
        _doctor_check(
            "接口地址",
            "ready" if endpoint or provider == "ollama" else "warn",
            endpoint or "provider default",
            "OpenAI 兼容中转站通常需要 /v1 地址",
        )
    )
    checks.append(_check_ollama(os.environ.get("OLLAMA_BASE_URL") or endpoint or "http://localhost:11434/v1"))
    checks.append(_package_status("akshare", "AKShare A 股数据", "A 股免费数据源不可用"))
    checks.append(_doctor_check("腾讯公共行情", "ready", "已接入，无需 API Key", "A 股历史 K 线备用源"))
    checks.append(_optional_package_status("baostock", "BaoStock A 股 TCP 数据", "可选备用源；未安装时自动跳过"))
    checks.append(_optional_package_status("mootdx", "mootdx/通达信 TCP 数据", "可选备用源；未安装时自动跳过"))
    checks.append(_doctor_check("OKX 公共数据", "ready", "已接入，无需 API Key", "加密 K 线、资金费率和持仓量备用源，不包含交易功能"))
    checks.append(_doctor_check("Binance 公共行情", "ready", "已接入，无需 API Key", "加密 K 线备用源；合约指标可能受地区限制，不包含交易功能"))
    checks.append(
        _doctor_check(
            "FRED 宏观数据",
            "ready" if config.get("fred_key_suffix") else "warn",
            f"密钥 ****{config.get('fred_key_suffix')}" if config.get("fred_key_suffix") else "未检测到 FRED_API_KEY",
            "用于宏观/经济周期分析；FRED 数据有发布滞后，报告会显示 observation date",
        )
    )
    checks.append(_rsshub_status())
    checks.append(_package_status("yfinance", "Yahoo/YFinance 数据", "美股/ETF 数据补充不可用"))
    checks.append(_package_status("stockstats", "技术指标库", "技术指标计算不可用"))
    checks.append(_package_status("docx", "Word 报告/预览", "Word 输出和在线预览不可用"))
    active_cooldowns = len(data_sources.get("cooldowns") or [])
    checks.append(
        _doctor_check(
            "低限流数据路由",
            "error" if data_sources.get("error") else "warn" if active_cooldowns else "ready",
            f"公共源超时 {data_sources.get('public_timeout_seconds', '-')} 秒；活跃冷却 {active_cooldowns} 个",
            data_sources.get("error")
            or "Tencent US/HK/Nasdaq/Stooq/SEC/RSSHub/GDELT/OKX/Binance 优先，yfinance 与 Alpha Vantage 末级兜底",
        )
    )

    try:
        REPORTS_ROOT.mkdir(exist_ok=True)
        writable = os.access(REPORTS_ROOT, os.W_OK)
        checks.append(
            _doctor_check(
                "报告目录",
                "ready" if writable else "error",
                str(REPORTS_ROOT),
                "" if writable else "无法保存或删除报告",
            )
        )
    except Exception as exc:
        checks.append(_doctor_check("报告目录", "error", str(exc), "无法保存或删除报告"))

    latest_reports = _list_reports(limit=5)
    return {
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "server": {
            "host": HOST,
            "port": server_port,
            "url": f"http://{HOST}:{server_port}" if server_port else "",
            "backup_ports": [DEFAULT_PORT, *BACKUP_PORTS],
        },
        "config": config,
        "checks": checks,
        "data_sources": data_sources,
        "latest_reports": latest_reports,
        "summary": {
            "ready": sum(1 for item in checks if item["status"] == "ready"),
            "warn": sum(1 for item in checks if item["status"] == "warn"),
            "error": sum(1 for item in checks if item["status"] == "error"),
        },
    }


def _list_reports(limit: int = 24) -> list[dict]:
    REPORTS_ROOT.mkdir(exist_ok=True)
    items = []
    for path in REPORTS_ROOT.iterdir():
        if not path.is_dir():
            continue
        stat = path.stat()
        md = path / "complete_report.md"
        docx = path / "complete_report.docx"
        metadata = load_report_metadata(path) or infer_report_metadata(path)
        summary = summarize_metadata(metadata)
        items.append(
            {
                "name": path.name,
                "updated_at": dt.datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
                "markdown_url": f"/reports/{path.name}/{md.name}" if md.exists() else "",
                "docx_url": f"/reports/{path.name}/{docx.name}" if docx.exists() else "",
                "word_view_url": f"/word-view/{path.name}" if docx.exists() else "",
                "metadata_url": f"/api/reports/{path.name}/metadata",
                "folder": str(path),
                "metadata": summary,
            }
        )
    items.sort(key=lambda item: item["updated_at"], reverse=True)
    return items[:limit]


def _resolve_report_dir(name: str) -> Path:
    safe_name = unquote(str(name or "")).strip().strip("/\\")
    if not safe_name or safe_name in {".", ".."}:
        raise ValueError("报告名称无效")
    if any(sep in safe_name for sep in ("/", "\\")):
        raise ValueError("报告名称不能包含路径分隔符")

    root = REPORTS_ROOT.resolve()
    target = (REPORTS_ROOT / safe_name).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError("报告路径越界") from exc
    if not target.exists() or not target.is_dir():
        raise FileNotFoundError("报告不存在")
    return target


def _delete_report(name: str) -> Path:
    target = _resolve_report_dir(name)
    shutil.rmtree(target)
    return target


def _docx_to_html(docx_path: Path, report_name: str, download_name: str = "complete_report.docx") -> bytes:
    from docx import Document

    document = Document(str(docx_path))
    parts = [
        "<!doctype html>",
        '<html lang="zh-CN">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{html.escape(report_name)} - Word 预览</title>",
        "<style>",
        "body{margin:0;background:#eef2f6;color:#17202a;font-family:'Microsoft YaHei UI','Segoe UI',Arial,sans-serif;line-height:1.7}",
        ".toolbar{position:sticky;top:0;background:#13212e;color:#fff;padding:12px 20px;display:flex;gap:12px;align-items:center;justify-content:space-between}",
        ".toolbar a{color:#fff;background:#1d4ed8;text-decoration:none;border-radius:6px;padding:7px 10px;font-size:14px}",
        ".page{max-width:980px;margin:24px auto;background:#fff;border:1px solid #d7dde5;border-radius:8px;padding:34px;box-shadow:0 18px 45px rgba(23,32,42,.10)}",
        "h1,h2,h3{line-height:1.35;margin:1.1em 0 .55em}p{margin:.65em 0;white-space:pre-wrap}table{border-collapse:collapse;width:100%;margin:16px 0;display:block;overflow:auto}",
        "td,th{border:1px solid #cfd7e1;padding:8px 10px;vertical-align:top}th{background:#f2f6fa}.muted{color:#687483}",
        "</style>",
        "</head>",
        "<body>",
        '<div class="toolbar">',
        f"<strong>{html.escape(report_name)} · Word 在线预览</strong>",
        f'<a href="/reports/{html.escape(report_name)}/{html.escape(download_name)}">下载 Word</a>',
        "</div>",
        '<main class="page">',
    ]

    for paragraph in document.paragraphs:
        text = html.escape(paragraph.text or "")
        if not text.strip():
            continue
        style_name = (paragraph.style.name if paragraph.style else "").lower()
        if "heading 1" in style_name:
            parts.append(f"<h1>{text}</h1>")
        elif "heading 2" in style_name:
            parts.append(f"<h2>{text}</h2>")
        elif "heading 3" in style_name:
            parts.append(f"<h3>{text}</h3>")
        else:
            parts.append(f"<p>{text}</p>")

    for table in document.tables:
        parts.append("<table>")
        for row_index, row in enumerate(table.rows):
            tag = "th" if row_index == 0 else "td"
            cells = "".join(f"<{tag}>{html.escape(cell.text)}</{tag}>" for cell in row.cells)
            parts.append(f"<tr>{cells}</tr>")
        parts.append("</table>")

    if len(parts) <= 17:
        parts.append('<p class="muted">这个 Word 文档没有可预览的文本内容。</p>')
    parts.extend(["</main>", "</body>", "</html>"])
    return "\n".join(parts).encode("utf-8")


def _serve_word_preview(handler: BaseHTTPRequestHandler, report_name: str) -> None:
    safe_name = unquote(report_name).strip().strip("/\\")
    if not safe_name or any(sep in safe_name for sep in ("/", "\\")):
        handler.send_error(HTTPStatus.BAD_REQUEST)
        return
    docx_path = _safe_path(REPORTS_ROOT, f"{safe_name}/complete_report.docx")
    if not docx_path or not docx_path.exists() or not docx_path.is_file():
        handler.send_error(HTTPStatus.NOT_FOUND)
        return
    try:
        body = _docx_to_html(docx_path, safe_name, docx_path.name)
    except Exception as exc:
        _json(handler, {"error": f"Word 预览失败: {exc}"}, 500)
        return
    handler.send_response(HTTPStatus.OK)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _reader(job: Job) -> None:
    assert job.process.stdout is not None
    for line in job.process.stdout:
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            item = {
                "event": "log",
                "message": line,
                "time": dt.datetime.now().strftime("%H:%M:%S"),
            }
        job.add_log(item)
    job.finish(job.process.wait())


def _start_job(params: dict, module: str = "webui.worker") -> Job:
    JOBS_ROOT.mkdir(parents=True, exist_ok=True)
    job_id = dt.datetime.now().strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:8]
    params_path = JOBS_ROOT / f"{job_id}.json"
    params_path.write_text(json.dumps(params, ensure_ascii=False, indent=2), encoding="utf-8")

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    command = [sys.executable, "-m", module, str(params_path)]
    process = subprocess.Popen(
        command,
        cwd=str(PROJECT_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    job = Job(job_id, params, process)
    JOBS[job_id] = job
    threading.Thread(target=_reader, args=(job,), daemon=True).start()
    return job


class Handler(BaseHTTPRequestHandler):
    server_version = "TradingAgentsWeb/1.0"

    def log_message(self, fmt: str, *args) -> None:
        return

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/":
            _serve_file(self, STATIC_ROOT / "index.html")
            return
        if path.startswith("/static/"):
            target = _safe_path(STATIC_ROOT, path.removeprefix("/static/"))
            _serve_file(self, target) if target else self.send_error(HTTPStatus.FORBIDDEN)
            return
        if path.startswith("/assets/"):
            target = _safe_path(ASSETS_ROOT, path.removeprefix("/assets/"))
            _serve_file(self, target) if target else self.send_error(HTTPStatus.FORBIDDEN)
            return
        if path.startswith("/reports/"):
            target = _safe_path(REPORTS_ROOT, path.removeprefix("/reports/"))
            _serve_file(self, target) if target else self.send_error(HTTPStatus.FORBIDDEN)
            return
        if path.startswith("/word-view/"):
            _serve_word_preview(self, path.removeprefix("/word-view/"))
            return

        if path == "/api/config":
            _json(self, {"config": _load_env_preview(), "reports": _list_reports()})
            return
        if path == "/api/reports":
            _json(self, {"reports": _list_reports()})
            return
        if path.startswith("/api/reports/") and path.endswith("/metadata"):
            report_name = path.removeprefix("/api/reports/").removesuffix("/metadata")
            try:
                report_dir = _resolve_report_dir(report_name)
            except FileNotFoundError as exc:
                _json(self, {"error": str(exc)}, 404)
                return
            except ValueError as exc:
                _json(self, {"error": str(exc)}, 400)
                return
            metadata = load_report_metadata(report_dir) or infer_report_metadata(report_dir)
            _json(self, {"metadata": metadata})
            return
        if path == "/api/doctor":
            _json(self, {"doctor": _doctor_payload(getattr(self.server, "server_port", None))})
            return
        if path.startswith("/api/jobs/"):
            job_id = path.rsplit("/", 1)[-1]
            job = JOBS.get(job_id)
            if not job:
                _json(self, {"error": "任务不存在"}, 404)
                return
            _json(self, {"job": job.snapshot(), "reports": _list_reports()})
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/model-config/apply":
            try:
                params = _read_body(self)
                config = _apply_global_model_config(params)
            except ValueError as exc:
                _json(self, {"error": str(exc)}, 400)
                return
            except Exception as exc:
                _json(self, {"error": f"应用模型配置失败: {exc}"}, 500)
                return
            _json(self, {"config": config})
            return

        if path in ("/api/run", "/api/recommend"):
            if any(job.status == "running" for job in JOBS.values()):
                _json(self, {"error": "已有任务正在运行"}, 409)
                return
            try:
                params = _read_body(self)
            except Exception as exc:
                _json(self, {"error": f"请求内容不是有效 JSON: {exc}"}, 400)
                return
            try:
                module = "webui.recommendation_worker" if path == "/api/recommend" else "webui.worker"
                job = _start_job(params, module=module)
            except Exception as exc:
                _json(self, {"error": f"启动任务失败: {exc}"}, 500)
                return
            _json(self, {"job": job.snapshot()}, 201)
            return

        if path.startswith("/api/jobs/") and path.endswith("/stop"):
            job_id = path.split("/")[-2]
            job = JOBS.get(job_id)
            if not job:
                _json(self, {"error": "任务不存在"}, 404)
                return
            if job.status == "running":
                job.process.terminate()
                job.add_log(
                    {
                        "event": "error",
                        "message": "任务已停止",
                        "time": dt.datetime.now().strftime("%H:%M:%S"),
                    }
                )
            _json(self, {"job": job.snapshot()})
            return

        if path.startswith("/api/reports/") and path.endswith("/delete"):
            if any(job.status == "running" for job in JOBS.values()):
                _json(self, {"error": "任务运行中，暂不能删除报告"}, 409)
                return
            report_name = path.removeprefix("/api/reports/").removesuffix("/delete")
            try:
                deleted = _delete_report(report_name)
            except FileNotFoundError as exc:
                _json(self, {"error": str(exc)}, 404)
                return
            except ValueError as exc:
                _json(self, {"error": str(exc)}, 400)
                return
            except OSError as exc:
                _json(self, {"error": f"删除失败: {exc}"}, 500)
                return
            _json(self, {"deleted": deleted.name, "reports": _list_reports()})
            return

        self.send_error(HTTPStatus.NOT_FOUND)


def serve(port: int = DEFAULT_PORT) -> None:
    _server_log(f"starting on http://{HOST}:{port}")
    server = ThreadingHTTPServer((HOST, port), Handler)
    _server_log(f"listening on http://{HOST}:{port}")
    try:
        print(f"TradingAgents Web UI: http://{HOST}:{port}", flush=True)
    except Exception:
        pass
    server.serve_forever()


def _parse_ports() -> list[int]:
    raw = os.environ.get("TRADINGAGENTS_WEB_PORTS", "")
    ports: list[int] = []
    if raw:
        for item in raw.replace(";", ",").split(","):
            item = item.strip()
            if not item:
                continue
            try:
                ports.append(int(item))
            except ValueError:
                continue
    else:
        ports.append(int(os.environ.get("TRADINGAGENTS_WEB_PORT", str(DEFAULT_PORT))))
        ports.extend(BACKUP_PORTS)
    return list(dict.fromkeys(ports))


def main() -> int:
    last_error: OSError | None = None
    for port in _parse_ports():
        try:
            serve(port)
            return 0
        except OSError as exc:
            last_error = exc
            _server_log(f"port {port} unavailable: {exc!r}")
            continue
    if last_error is not None:
        raise last_error
    raise RuntimeError("No web UI ports configured")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        _server_log(f"fatal: {exc!r}")
        raise
