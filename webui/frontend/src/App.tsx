import {
  Activity,
  AlertTriangle,
  BarChart3,
  BrainCircuit,
  CheckCircle2,
  ClipboardList,
  Database,
  Download,
  Eye,
  FileDown,
  FileText,
  Gauge,
  History,
  KeyRound,
  LineChart,
  Loader2,
  MonitorCheck,
  Plus,
  Play,
  RefreshCcw,
  Search,
  Settings2,
  ShieldAlert,
  Square,
  Trash2,
  TrendingUp,
  Users,
  WalletCards,
  Workflow,
  X,
  type LucideIcon,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip as ChartTooltip,
  XAxis,
  YAxis,
} from "recharts";
import { type FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  applyGlobalModelConfig,
  deleteReport as deleteReportApi,
  getConfig,
  getDoctor,
  getJob,
  getRecommendationReport,
  getReports,
  startRecommendation,
  startRun,
  stopJob,
} from "@/lib/api";
import {
  consensusStrength,
  formatBytes,
  formatDateTime,
  formatDuration,
  logLine,
  numericPercent,
  parsePosition,
  statusLabel,
  today,
} from "@/lib/utils";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  EmptyState,
  Field,
  IconButton,
  Input,
  ProgressBar,
  Select,
  Textarea,
} from "@/components/ui";
import type {
  DoctorPayload,
  EnvConfig,
  JobSnapshot,
  LlmMode,
  LlmSettings,
  LogItem,
  ModelProviderProfile,
  RecommendationReport,
  ReportItem,
  ViewId,
} from "@/types";

const NAV_ITEMS: Array<{ id: ViewId; label: string; icon: LucideIcon; eyebrow: string }> = [
  { id: "run", label: "运行分析", icon: Activity, eyebrow: "单标投研" },
  { id: "recommend", label: "智能荐股", icon: TrendingUp, eyebrow: "准确优先" },
  { id: "models", label: "模型配置", icon: BrainCircuit, eyebrow: "供应商与密钥" },
  { id: "reports", label: "报告中心", icon: FileText, eyebrow: "历史报告" },
  { id: "diagnostics", label: "系统诊断", icon: MonitorCheck, eyebrow: "数据与模型" },
  { id: "logs", label: "运行日志", icon: ClipboardList, eyebrow: "任务状态" },
];

const DATA_SOURCE_LABELS = [
  "AKShare / 东方财富",
  "新浪 / 腾讯 A 股",
  "同花顺备用源",
  "Tencent US 美股实时",
  "Tencent HK 港股实时",
  "Stooq / Nasdaq 主行情",
  "yfinance 末级兜底",
  "RSSHub 新闻源",
  "GDELT 全球新闻",
];

const DATA_SOURCE_CHAIN_LABELS: Record<string, string> = {
  stock: "美股/ETF 行情",
  a_share_stock: "A 股行情",
  crypto_stock: "加密行情",
  hk_stock: "港股行情",
  indicators: "技术指标",
  fundamentals: "美股/ETF 基本面",
  a_share_fundamentals: "A 股基本面",
  news: "全球新闻",
  a_share_news: "A 股新闻",
  insider: "内幕交易",
};

const COMMITTEE_MEMBERS = [
  "市场技术分析师",
  "资金流分析师",
  "板块/行业分析师",
  "因子研究员",
  "策略回测员",
  "交易员",
  "风险主管",
  "组合经理",
];

const CHART_COLORS = ["#2f8f83", "#c98b3c", "#b6544a", "#385a73", "#776b52"];

const MODEL_PROFILE_STORAGE_KEY = "tradingagents.modelProviderProfiles.v1";

const API_PROVIDER_OPTIONS = [
  {
    value: "openai-compatible",
    label: "OpenAI 兼容 (/v1/chat/completions)",
    defaultBaseUrl: "",
    models: ["gpt-5.4-mini", "gpt-5.4", "gpt-5.5"],
  },
  {
    value: "openai",
    label: "OpenAI Responses",
    defaultBaseUrl: "",
    models: ["gpt-5.4-mini", "gpt-5.5", "gpt-5.4"],
  },
  {
    value: "anthropic",
    label: "Anthropic Messages (/v1/messages)",
    defaultBaseUrl: "",
    models: ["claude-sonnet-4-6", "claude-haiku-4-5", "claude-opus-4-8"],
  },
  {
    value: "deepseek",
    label: "DeepSeek",
    defaultBaseUrl: "",
    models: ["deepseek-chat", "deepseek-reasoner", "deepseek-v4-pro"],
  },
  {
    value: "openrouter",
    label: "OpenRouter",
    defaultBaseUrl: "https://openrouter.ai/api/v1",
    models: ["openai/gpt-5.4-mini", "anthropic/claude-sonnet-4-6"],
  },
  {
    value: "google",
    label: "Google Gemini",
    defaultBaseUrl: "",
    models: ["gemini-3.5-flash", "gemini-2.5-pro", "gemini-2.5-flash"],
  },
  {
    value: "xai",
    label: "xAI",
    defaultBaseUrl: "",
    models: ["grok-4.3", "grok-4-fast-reasoning", "grok-build-0.1"],
  },
  {
    value: "qwen-cn",
    label: "Qwen 中国",
    defaultBaseUrl: "",
    models: ["qwen3.7-max", "qwen3.6-plus", "qwen3.6-flash"],
  },
  {
    value: "glm-cn",
    label: "智谱 GLM 中国",
    defaultBaseUrl: "",
    models: ["glm-5.1", "glm-5", "glm-5-turbo"],
  },
  {
    value: "minimax-cn",
    label: "MiniMax 中国",
    defaultBaseUrl: "",
    models: ["MiniMax-M2.7", "MiniMax-M2.7-highspeed", "MiniMax-M2.5"],
  },
  {
    value: "azure",
    label: "Azure OpenAI",
    defaultBaseUrl: "",
    models: ["your-deployment-name"],
  },
];

function providerLabel(provider: string) {
  return API_PROVIDER_OPTIONS.find((option) => option.value === provider)?.label || provider || "-";
}

function defaultModelsForProvider(provider: string) {
  return API_PROVIDER_OPTIONS.find((option) => option.value === provider)?.models || ["gpt-5.4-mini"];
}

function defaultBaseUrlForProvider(provider: string) {
  return API_PROVIDER_OPTIONS.find((option) => option.value === provider)?.defaultBaseUrl || "";
}

function createProfileId() {
  if (typeof globalThis.crypto?.randomUUID === "function") {
    return `model-${globalThis.crypto.randomUUID()}`;
  }
  return `model-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function normalizeModels(models: string[]) {
  return Array.from(new Set(models.map((model) => model.trim()).filter(Boolean)));
}

function maskApiKey(value?: string) {
  const key = String(value || "").trim();
  if (!key) return "未保存";
  if (key.length <= 8) return "****";
  return `${key.slice(0, 4)}...${key.slice(-4)}`;
}

function normalizeProfile(raw: unknown): ModelProviderProfile | null {
  if (!raw || typeof raw !== "object") return null;
  const item = raw as Partial<ModelProviderProfile>;
  const models = normalizeModels(Array.isArray(item.models) ? item.models.map(String) : []);
  const name = String(item.name || "").trim();
  const provider = String(item.provider || "").trim();
  const apiKey = String(item.api_key || "").trim();
  if (!name || !provider || !apiKey || models.length === 0) return null;
  const now = new Date().toISOString();
  const selectedModel = String(item.selected_model || models[0]).trim();
  return {
    id: String(item.id || createProfileId()),
    name,
    provider,
    base_url: String(item.base_url || "").trim(),
    api_key: apiKey,
    models,
    selected_model: models.includes(selectedModel) ? selectedModel : models[0],
    created_at: String(item.created_at || now),
    updated_at: String(item.updated_at || now),
    last_used_at: item.last_used_at ? String(item.last_used_at) : undefined,
  };
}

function loadModelProfiles() {
  try {
    const raw = window.localStorage.getItem(MODEL_PROFILE_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.map(normalizeProfile).filter(Boolean) as ModelProviderProfile[];
  } catch {
    return [];
  }
}

function saveModelProfiles(profiles: ModelProviderProfile[]) {
  window.localStorage.setItem(MODEL_PROFILE_STORAGE_KEY, JSON.stringify(profiles));
}

function sortProfiles(profiles: ModelProviderProfile[]) {
  return [...profiles].sort((a, b) => {
    const left = a.last_used_at || a.updated_at || a.created_at;
    const right = b.last_used_at || b.updated_at || b.created_at;
    return right.localeCompare(left);
  });
}

function profileFromForm(data: FormData): ModelProviderProfile | null {
  const mode = String(data.get("llm_mode") || "");
  const shouldSave = String(data.get("llm_save_history") || "") === "on";
  if (mode !== "api" || !shouldSave) return null;
  const provider = String(data.get("llm_provider") || "openai-compatible").trim();
  const model = String(data.get("llm_model") || "").trim();
  const baseUrl = String(data.get("llm_base_url") || "").trim();
  const apiKey = String(data.get("llm_api_key") || "").trim();
  if (!provider || !model || !apiKey) return null;
  const now = new Date().toISOString();
  const name =
    String(data.get("llm_profile_name") || "").trim() ||
    `${providerLabel(provider)} · ${model}`;
  return {
    id: createProfileId(),
    name,
    provider,
    base_url: baseUrl,
    api_key: apiKey,
    models: [model],
    selected_model: model,
    created_at: now,
    updated_at: now,
    last_used_at: now,
  };
}

function upsertProfile(profiles: ModelProviderProfile[], next: ModelProviderProfile) {
  const now = new Date().toISOString();
  const existingIndex = profiles.findIndex(
    (profile) =>
      profile.id === next.id ||
      (profile.provider === next.provider &&
        (profile.base_url || "") === (next.base_url || "") &&
        profile.api_key === next.api_key),
  );
  if (existingIndex === -1) return sortProfiles([next, ...profiles]);
  const existing = profiles[existingIndex];
  const merged = {
    ...existing,
    ...next,
    id: existing.id,
    created_at: existing.created_at,
    models: normalizeModels([...existing.models, ...next.models]),
    updated_at: now,
    last_used_at: next.last_used_at || now,
  };
  return sortProfiles(profiles.map((profile, index) => (index === existingIndex ? merged : profile)));
}

function getHashView(): ViewId {
  const raw = String(window.location.hash || "#run").replace("#", "");
  return NAV_ITEMS.some((item) => item.id === raw) ? (raw as ViewId) : "run";
}

function collectLlmSettings(form: HTMLFormElement): LlmSettings {
  const data = new FormData(form);
  const mode = String(data.get("llm_mode") || "env") as LlmMode;
  const llm: LlmSettings = { mode };
  if (mode === "ollama") {
    llm.provider = "ollama";
    llm.model = String(data.get("llm_model") || "qwen3:latest").trim();
    llm.base_url = String(data.get("llm_base_url") || "http://localhost:11434/v1").trim();
  }
  if (mode === "api") {
    llm.provider = String(data.get("llm_provider") || "openai-compatible").trim();
    llm.model = String(data.get("llm_model") || "").trim();
    llm.base_url = String(data.get("llm_base_url") || "").trim();
    llm.api_key = String(data.get("llm_api_key") || "").trim();
  }
  return llm;
}

function latestProgress(logs: LogItem[]) {
  return [...logs].reverse().find((item) => typeof item.percent === "number");
}

function reportKindLabel(kind?: string) {
  if (kind === "recommendation") return "荐股报告";
  if (kind === "single") return "单标报告";
  return "历史报告";
}

function formatCooldownSeconds(value?: number) {
  const seconds = Number(value || 0);
  if (!Number.isFinite(seconds) || seconds <= 0) return "0 秒";
  if (seconds < 60) return `${Math.round(seconds)} 秒`;
  const minutes = Math.floor(seconds / 60);
  const rest = Math.round(seconds % 60);
  return rest ? `${minutes} 分 ${rest} 秒` : `${minutes} 分`;
}

function cooldownName(item: { method?: string; vendor?: string; source?: string; scope?: string }) {
  const target = item.vendor || item.source || "-";
  const scope = item.method || item.scope || "source";
  return `${target} / ${scope}`;
}

function App() {
  const [activeView, setActiveViewState] = useState<ViewId>(() => getHashView());
  const [config, setConfig] = useState<EnvConfig>({});
  const [doctor, setDoctor] = useState<DoctorPayload | null>(null);
  const [reports, setReports] = useState<ReportItem[]>([]);
  const [job, setJob] = useState<JobSnapshot | null>(null);
  const [logs, setLogs] = useState<LogItem[]>([]);
  const [progress, setProgress] = useState({ value: 0, stage: "待启动" });
  const [notice, setNotice] = useState<{ tone: "error" | "info"; text: string } | null>(null);
  const [selectedReport, setSelectedReport] = useState<ReportItem | null>(null);
  const [recommendationInsight, setRecommendationInsight] = useState<RecommendationReport | null>(null);
  const [insightLoading, setInsightLoading] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<string>("");
  const [runLlmMode, setRunLlmMode] = useState<LlmMode>("env");
  const [recommendLlmMode, setRecommendLlmMode] = useState<LlmMode>("env");
  const [modelProfiles, setModelProfiles] = useState<ModelProviderProfile[]>(() => loadModelProfiles());
  const [runProfileId, setRunProfileId] = useState("manual");
  const [recommendProfileId, setRecommendProfileId] = useState("manual");
  const timerRef = useRef<number | null>(null);

  const activeMeta = NAV_ITEMS.find((item) => item.id === activeView) || NAV_ITEMS[0];
  const isRunning = job?.status === "running";

  const setView = useCallback((view: ViewId) => {
    setActiveViewState(view);
    if (window.location.hash !== `#${view}`) {
      window.history.pushState(null, "", `#${view}`);
    }
  }, []);

  const refreshDoctor = useCallback(async () => {
    const response = await getDoctor();
    setDoctor(response.doctor || null);
  }, []);

  const refreshReports = useCallback(async () => {
    const response = await getReports();
    setReports(response.reports || []);
  }, []);

  const loadInitial = useCallback(async () => {
    try {
      const [configResponse, doctorResponse] = await Promise.all([getConfig(), getDoctor()]);
      setConfig(configResponse.config || {});
      setReports(configResponse.reports || []);
      setDoctor(doctorResponse.doctor || null);
      setNotice(null);
    } catch (error) {
      setNotice({ tone: "error", text: error instanceof Error ? error.message : String(error) });
    }
  }, []);

  useEffect(() => {
    loadInitial();
    const onHash = () => setActiveViewState(getHashView());
    window.addEventListener("hashchange", onHash);
    return () => {
      window.removeEventListener("hashchange", onHash);
      if (timerRef.current) window.clearInterval(timerRef.current);
    };
  }, [loadInitial]);

  useEffect(() => {
    saveModelProfiles(modelProfiles);
  }, [modelProfiles]);

  const saveModelProfile = useCallback(
    async (profile: ModelProviderProfile) => {
      setModelProfiles((current) => upsertProfile(current, profile));
      try {
        const response = await applyGlobalModelConfig(profile);
        setConfig(response.config || {});
        await refreshDoctor();
        setNotice({ tone: "info", text: `已保存并应用为全局模型：${profile.name}` });
      } catch (error) {
        setNotice({
          tone: "error",
          text: `已保存到历史，但应用全局失败：${error instanceof Error ? error.message : String(error)}`,
        });
        throw error;
      }
    },
    [refreshDoctor],
  );

  const deleteModelProfile = useCallback(
    (profileId: string) => {
      const profile = modelProfiles.find((item) => item.id === profileId);
      setModelProfiles((current) => current.filter((item) => item.id !== profileId));
      if (runProfileId === profileId) setRunProfileId("manual");
      if (recommendProfileId === profileId) setRecommendProfileId("manual");
      setNotice({ tone: "info", text: `已删除模型供应商：${profile?.name || profileId}` });
    },
    [modelProfiles, recommendProfileId, runProfileId],
  );

  const recordLlmProfileUsage = useCallback((form: HTMLFormElement) => {
    const data = new FormData(form);
    const mode = String(data.get("llm_mode") || "");
    if (mode !== "api") return;

    const profileId = String(data.get("llm_profile_id") || "");
    const selectedModel = String(data.get("llm_model") || "").trim();
    const now = new Date().toISOString();
    if (profileId && profileId !== "manual") {
      setModelProfiles((current) =>
        sortProfiles(
          current.map((profile) =>
            profile.id === profileId
              ? {
                  ...profile,
                  selected_model: selectedModel || profile.selected_model,
                  models: normalizeModels([...(profile.models || []), selectedModel]),
                  last_used_at: now,
                  updated_at: now,
                }
              : profile,
          ),
        ),
      );
      return;
    }

    const next = profileFromForm(data);
    if (next) {
      setModelProfiles((current) => upsertProfile(current, next));
    }
  }, []);

  const pollJob = useCallback(async (jobId: string) => {
    try {
      const response = await getJob(jobId);
      const nextJob = response.job;
      setJob(nextJob);
      setLogs(nextJob.logs || []);
      const latest = latestProgress(nextJob.logs || []);
      if (latest) {
        setProgress({
          value: Number(latest.percent) || 0,
          stage: String(latest.stage || latest.event || "运行中"),
        });
      }
      if (nextJob.result?.decision && typeof nextJob.result.decision === "string") {
        setNotice({ tone: "info", text: `结论：${nextJob.result.decision}` });
      }
      if (nextJob.status !== "running") {
        if (timerRef.current) {
          window.clearInterval(timerRef.current);
          timerRef.current = null;
        }
        setReports(response.reports || []);
        setProgress((old) => ({
          value: nextJob.status === "done" ? 100 : old.value,
          stage: nextJob.status === "done" ? "完成" : "失败",
        }));
      }
    } catch (error) {
      setNotice({ tone: "error", text: error instanceof Error ? error.message : String(error) });
    }
  }, []);

  const beginPolling = useCallback(
    async (jobId: string) => {
      if (timerRef.current) window.clearInterval(timerRef.current);
      await pollJob(jobId);
      timerRef.current = window.setInterval(() => {
        pollJob(jobId);
      }, 1500);
    },
    [pollJob],
  );

  const handleRun = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const analysts = Array.from(
      form.querySelectorAll<HTMLInputElement>("input[name='analysts']:checked"),
    ).map((node) => node.value);
    const ticker = String(data.get("ticker") || "").trim();
    if (!ticker) {
      setNotice({ tone: "error", text: "请填写标的代码。" });
      return;
    }
    const llm = collectLlmSettings(form);
    recordLlmProfileUsage(form);
    const payload = {
      ticker,
      analysis_date: String(data.get("analysis_date") || today()),
      analysts,
      research_depth: Number(data.get("research_depth") || 3),
      output_language: String(data.get("output_language") || "Chinese"),
      llm,
    };
    setView("logs");
    setNotice(null);
    setLogs([]);
    setProgress({ value: 0, stage: "启动分析" });
    try {
      const response = await startRun(payload);
      setJob(response.job);
      await beginPolling(response.job.id);
    } catch (error) {
      setNotice({ tone: "error", text: error instanceof Error ? error.message : String(error) });
      setProgress({ value: 0, stage: "启动失败" });
    }
  };

  const handleRecommend = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const llm = collectLlmSettings(form);
    recordLlmProfileUsage(form);
    const payload = {
      market: String(data.get("market") || "us"),
      horizon: String(data.get("horizon") || "swing"),
      top_k: Number(data.get("top_k") || 5),
      risk_level: String(data.get("risk_level") || "balanced"),
      candidate_analysis_depth: String(data.get("candidate_analysis_depth") || "deep"),
      research_depth: Number(data.get("research_depth") || 5),
      trade_date: String(data.get("trade_date") || today()),
      universe: String(data.get("universe") || "").trim(),
      llm,
    };
    setView("logs");
    setNotice(null);
    setLogs([]);
    setProgress({ value: 0, stage: "启动荐股" });
    try {
      const response = await startRecommendation(payload);
      setJob(response.job);
      await beginPolling(response.job.id);
    } catch (error) {
      setNotice({ tone: "error", text: error instanceof Error ? error.message : String(error) });
      setProgress({ value: 0, stage: "启动失败" });
    }
  };

  const handleStop = async () => {
    if (!job?.id) return;
    try {
      const response = await stopJob(job.id);
      setJob(response.job);
      await pollJob(job.id);
    } catch (error) {
      setNotice({ tone: "error", text: error instanceof Error ? error.message : String(error) });
    }
  };

  const handleDeleteReport = async (name: string) => {
    try {
      const response = await deleteReportApi(name);
      setReports(response.reports || []);
      setDeleteTarget("");
      if (selectedReport?.name === name) {
        setSelectedReport(null);
        setRecommendationInsight(null);
      }
      setNotice({ tone: "info", text: `已删除报告：${name}` });
    } catch (error) {
      setNotice({ tone: "error", text: error instanceof Error ? error.message : String(error) });
    }
  };

  const openReportInsight = async (report: ReportItem) => {
    setSelectedReport(report);
    setRecommendationInsight(null);
    if (report.metadata?.kind !== "recommendation") return;
    setInsightLoading(true);
    try {
      const result = await getRecommendationReport(report.name);
      setRecommendationInsight(result);
    } finally {
      setInsightLoading(false);
    }
  };

  return (
    <div className="app-shell">
      <Sidebar
        activeView={activeView}
        setView={setView}
        config={config}
        doctor={doctor}
      />
      <main className="workspace" id="main-content">
        <TopBar
          meta={activeMeta}
          progress={progress}
          job={job}
          isRunning={isRunning}
          onStop={handleStop}
          onRefresh={loadInitial}
        />
        {notice ? (
          <div className={`notice notice-${notice.tone}`}>
            <span>{notice.text}</span>
            <IconButton label="关闭提示" onClick={() => setNotice(null)}>
              <X />
            </IconButton>
          </div>
        ) : null}
        {activeView === "run" ? (
          <RunPage
            config={config}
            llmMode={runLlmMode}
            setLlmMode={setRunLlmMode}
            modelProfiles={modelProfiles}
            modelProfileId={runProfileId}
            setModelProfileId={setRunProfileId}
            onSubmit={handleRun}
            isRunning={isRunning}
            job={job}
            progress={progress}
          />
        ) : null}
        {activeView === "recommend" ? (
          <RecommendPage
            config={config}
            llmMode={recommendLlmMode}
            setLlmMode={setRecommendLlmMode}
            modelProfiles={modelProfiles}
            modelProfileId={recommendProfileId}
            setModelProfileId={setRecommendProfileId}
            onSubmit={handleRecommend}
            isRunning={isRunning}
            doctor={doctor}
          />
        ) : null}
        {activeView === "models" ? (
          <ModelsPage
            config={config}
            profiles={modelProfiles}
            onSave={saveModelProfile}
            onDelete={deleteModelProfile}
          />
        ) : null}
        {activeView === "reports" ? (
          <ReportsPage
            reports={reports}
            selectedReport={selectedReport}
            insight={recommendationInsight}
            insightLoading={insightLoading}
            deleteTarget={deleteTarget}
            setDeleteTarget={setDeleteTarget}
            onRefresh={refreshReports}
            onOpenInsight={openReportInsight}
            onDelete={handleDeleteReport}
            isRunning={isRunning}
          />
        ) : null}
        {activeView === "diagnostics" ? (
          <DiagnosticsPage doctor={doctor} onRefresh={refreshDoctor} config={config} />
        ) : null}
        {activeView === "logs" ? (
          <LogsPage job={job} logs={logs} progress={progress} onStop={handleStop} />
        ) : null}
      </main>
    </div>
  );
}

function Sidebar({
  activeView,
  setView,
  config,
  doctor,
}: {
  activeView: ViewId;
  setView: (view: ViewId) => void;
  config: EnvConfig;
  doctor: DoctorPayload | null;
}) {
  return (
    <aside className="sidebar">
      <div className="brand">
        <img src="/assets/TauricResearch.png" alt="TauricResearch 标志" />
        <div>
          <strong>TradingAgents</strong>
          <span>本地投研控制台</span>
        </div>
      </div>
      <nav className="nav" aria-label="主导航">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          return (
            <button
              key={item.id}
              className={activeView === item.id ? "active" : ""}
              type="button"
              onClick={() => setView(item.id)}
            >
              <Icon />
              <span>{item.label}</span>
            </button>
          );
        })}
      </nav>
      <div className="sidebar-status">
        <span>当前模型</span>
        <strong>{config.quick_model || "-"}</strong>
        <small>{config.endpoint || "provider default"}</small>
      </div>
      <div className="doctor-strip">
        <Badge tone="ready">正常 {doctor?.summary?.ready || 0}</Badge>
        <Badge tone="warn">注意 {doctor?.summary?.warn || 0}</Badge>
        <Badge tone="error">异常 {doctor?.summary?.error || 0}</Badge>
      </div>
    </aside>
  );
}

function TopBar({
  meta,
  progress,
  job,
  isRunning,
  onStop,
  onRefresh,
}: {
  meta: { label: string; eyebrow: string };
  progress: { value: number; stage: string };
  job: JobSnapshot | null;
  isRunning: boolean;
  onStop: () => void;
  onRefresh: () => void;
}) {
  return (
    <header className="topbar">
      <div className="page-title">
        <p>{meta.eyebrow}</p>
        <h1>{meta.label}</h1>
      </div>
      <div className="job-ribbon">
        <div className="job-ribbon-main">
          <span>{progress.stage}</span>
          <strong>{Math.round(progress.value)}%</strong>
        </div>
        <ProgressBar value={progress.value} />
        <small>{job?.id || "暂无运行任务"}</small>
      </div>
      <div className="top-actions">
        <IconButton label="刷新配置和报告" onClick={onRefresh}>
          <RefreshCcw />
        </IconButton>
        <Button variant="danger" type="button" onClick={onStop} disabled={!isRunning}>
          <Square data-icon="inline-start" />
          停止
        </Button>
      </div>
    </header>
  );
}

function RunPage({
  config,
  llmMode,
  setLlmMode,
  modelProfiles,
  modelProfileId,
  setModelProfileId,
  onSubmit,
  isRunning,
  job,
  progress,
}: {
  config: EnvConfig;
  llmMode: LlmMode;
  setLlmMode: (mode: LlmMode) => void;
  modelProfiles: ModelProviderProfile[];
  modelProfileId: string;
  setModelProfileId: (profileId: string) => void;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void;
  isRunning: boolean;
  job: JobSnapshot | null;
  progress: { value: number; stage: string };
}) {
  return (
    <section className="view-grid run-layout">
      <Card>
        <CardHeader title="单标投研" eyebrow="TradingAgentsGraph" />
        <form className="form-grid" onSubmit={onSubmit}>
          <Field label="标的代码">
            <Input name="ticker" defaultValue="QQQ" maxLength={32} autoComplete="off" />
          </Field>
          <Field label="分析日期">
            <Input name="analysis_date" type="date" defaultValue={today()} />
          </Field>
          <div className="field span-2">
            <span>分析师</span>
            <div className="check-grid">
              <label>
                <input type="checkbox" name="analysts" value="market" defaultChecked />
                市场技术
              </label>
              <label>
                <input type="checkbox" name="analysts" value="news" defaultChecked />
                新闻事件
              </label>
              <label>
                <input type="checkbox" name="analysts" value="fundamentals" defaultChecked />
                基本面
              </label>
              <label>
                <input type="checkbox" name="analysts" value="social" />
                情绪资金
              </label>
            </div>
          </div>
          <Field label="研究深度">
            <Select name="research_depth" defaultValue="3">
              <option value="1">快速</option>
              <option value="3">标准</option>
              <option value="5">深入</option>
            </Select>
          </Field>
          <Field label="输出语言">
            <Select name="output_language" defaultValue="Chinese">
              <option value="Chinese">中文</option>
              <option value="English">英文</option>
            </Select>
          </Field>
          <LlmFields
            config={config}
            mode={llmMode}
            setMode={setLlmMode}
            profiles={modelProfiles}
            profileId={modelProfileId}
            setProfileId={setModelProfileId}
            apiKeyPlaceholder="仅用于本次分析，不写入 .env"
          />
          <div className="form-actions span-2">
            <Button type="submit" disabled={isRunning}>
              {isRunning ? <Loader2 className="spin" data-icon="inline-start" /> : <Play data-icon="inline-start" />}
              开始分析
            </Button>
          </div>
        </form>
      </Card>
      <Card tone="terminal">
        <CardHeader title="任务状态" eyebrow="progress" />
        <div className="status-stack">
          <div className="status-number">
            <strong>{Math.round(progress.value)}%</strong>
            <span>{progress.stage}</span>
          </div>
          <ProgressBar value={progress.value} />
          <div className="status-meta">
            <Badge tone={job?.status === "error" ? "error" : isRunning ? "warn" : "ready"}>
              {statusLabel(job?.status || "ready")}
            </Badge>
            <span>{job?.id || "等待任务"}</span>
          </div>
        </div>
      </Card>
    </section>
  );
}

function RecommendPage({
  config,
  llmMode,
  setLlmMode,
  modelProfiles,
  modelProfileId,
  setModelProfileId,
  onSubmit,
  isRunning,
  doctor,
}: {
  config: EnvConfig;
  llmMode: LlmMode;
  setLlmMode: (mode: LlmMode) => void;
  modelProfiles: ModelProviderProfile[];
  modelProfileId: string;
  setModelProfileId: (profileId: string) => void;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void;
  isRunning: boolean;
  doctor: DoctorPayload | null;
}) {
  return (
    <section className="recommend-layout">
      <div className="recommend-main">
        <Card>
          <CardHeader title="智能荐股" eyebrow="动态路由 + 分层投研团队" />
          <form className="form-grid" onSubmit={onSubmit}>
            <Field label="市场">
              <Select name="market" defaultValue="us">
                <option value="us">美股</option>
                <option value="cn">A 股</option>
                <option value="hk">港股</option>
                <option value="etf">ETF / 指数</option>
                <option value="crypto">加密资产</option>
              </Select>
            </Field>
            <Field label="荐股日期">
              <Input name="trade_date" type="date" defaultValue={today()} />
            </Field>
            <Field label="分析周期">
              <Select name="horizon" defaultValue="swing">
                <option value="intraday">日内 / 超短</option>
                <option value="swing">短线 / 波段</option>
                <option value="medium">中线</option>
                <option value="long">长线</option>
              </Select>
            </Field>
            <Field label="推荐数量">
              <Select name="top_k" defaultValue="5">
                <option value="3">3 只</option>
                <option value="5">5 只</option>
                <option value="8">8 只</option>
                <option value="10">10 只</option>
              </Select>
            </Field>
            <Field label="风险偏好">
              <Select name="risk_level" defaultValue="balanced">
                <option value="conservative">稳健</option>
                <option value="balanced">均衡</option>
                <option value="aggressive">积极</option>
              </Select>
            </Field>
            <Field label="逐票分析">
              <Select name="candidate_analysis_depth" defaultValue="deep">
                <option value="deep">深入：完整交易团队</option>
                <option value="quick">快速：核心团队</option>
              </Select>
            </Field>
            <Field label="辩论深度">
              <Select name="research_depth" defaultValue="5">
                <option value="1">快速</option>
                <option value="3">标准</option>
                <option value="5">深入</option>
              </Select>
            </Field>
            <Field label="股票池" hint="留空使用默认核心池；也可输入 NVDA, MSFT, 600519.SS">
              <Textarea name="universe" rows={4} />
            </Field>
            <LlmFields
              config={config}
              mode={llmMode}
              setMode={setLlmMode}
              profiles={modelProfiles}
              profileId={modelProfileId}
              setProfileId={setModelProfileId}
              apiKeyPlaceholder="仅用于本次荐股，不写入 .env"
            />
            <div className="form-actions span-2">
              <Button type="submit" disabled={isRunning}>
                {isRunning ? <Loader2 className="spin" data-icon="inline-start" /> : <Search data-icon="inline-start" />}
                生成荐股报告
              </Button>
            </div>
          </form>
        </Card>
      </div>
      <aside className="recommend-side">
        <Card tone="dense">
          <CardHeader title="准确优先链路" eyebrow="pipeline" />
          <ol className="process-list">
            <li>大盘环境深度研判</li>
            <li>量化初筛与候选排序</li>
            <li>逐票完整团队尽调</li>
            <li>交易参数会议</li>
            <li>组合风控配置</li>
          </ol>
        </Card>
        <Card tone="dense">
          <CardHeader title="交易参数会议" eyebrow="committee" />
          <div className="chip-cloud">
            {COMMITTEE_MEMBERS.map((member) => (
              <Badge key={member} tone="accent">
                {member}
              </Badge>
            ))}
          </div>
        </Card>
        <Card tone="dense">
          <CardHeader title="数据源状态" eyebrow="free data" />
          <div className="source-list">
            {DATA_SOURCE_LABELS.map((source) => (
              <div key={source}>
                <Database />
                <span>{source}</span>
              </div>
            ))}
          </div>
          <div className="mini-summary">
            <Badge tone="ready">正常 {doctor?.summary?.ready || 0}</Badge>
            <Badge tone="warn">注意 {doctor?.summary?.warn || 0}</Badge>
            <Badge tone="error">异常 {doctor?.summary?.error || 0}</Badge>
          </div>
        </Card>
      </aside>
    </section>
  );
}

function LlmFields({
  config,
  mode,
  setMode,
  profiles,
  profileId,
  setProfileId,
  apiKeyPlaceholder,
}: {
  config: EnvConfig;
  mode: LlmMode;
  setMode: (mode: LlmMode) => void;
  profiles: ModelProviderProfile[];
  profileId: string;
  setProfileId: (profileId: string) => void;
  apiKeyPlaceholder: string;
}) {
  const selectedProfile = profiles.find((profile) => profile.id === profileId) || null;
  const [profileModelById, setProfileModelById] = useState<Record<string, string>>({});
  const selectedProfileModel = selectedProfile
    ? profileModelById[selectedProfile.id] ||
      selectedProfile.selected_model ||
      selectedProfile.models[0] ||
      ""
    : "";

  return (
    <fieldset className="llm-panel span-2">
      <legend>模型来源</legend>
      <div className="form-grid compact-grid">
        <Field label="来源">
          <Select
            name="llm_mode"
            value={mode}
            onChange={(event) => setMode(event.target.value as LlmMode)}
          >
            <option value="env">使用当前配置</option>
            <option value="ollama">本地 Ollama</option>
            <option value="api">其他 API Key</option>
          </Select>
        </Field>
        {mode === "api" ? (
          <Field label="历史配置" hint="可在“模型配置”里新增或编辑供应商。">
            <Select
              name="llm_profile_id"
              value={selectedProfile ? selectedProfile.id : "manual"}
              onChange={(event) => setProfileId(event.target.value)}
            >
              <option value="manual">新建 / 临时 API Key</option>
              {profiles.map((profile) => (
                <option key={profile.id} value={profile.id}>
                  {profile.name} · {providerLabel(profile.provider)}
                </option>
              ))}
            </Select>
          </Field>
        ) : null}
        {mode === "api" && selectedProfile ? (
          <>
            <Field label="模型">
              <Select
                name="llm_model"
                value={selectedProfileModel}
                onChange={(event) =>
                  setProfileModelById((current) => ({
                    ...current,
                    [selectedProfile.id]: event.target.value,
                  }))
                }
              >
                {selectedProfile.models.map((model) => (
                  <option key={model} value={model}>
                    {model}
                  </option>
                ))}
              </Select>
            </Field>
            <div className="saved-profile-summary span-2">
              <div>
                <KeyRound />
                <span>{maskApiKey(selectedProfile.api_key)}</span>
              </div>
              <div>
                <Settings2 />
                <span>{providerLabel(selectedProfile.provider)}</span>
              </div>
              <div>
                <Database />
                <span>{selectedProfile.base_url || "供应商默认地址"}</span>
              </div>
            </div>
            <input type="hidden" name="llm_provider" value={selectedProfile.provider} />
            <input type="hidden" name="llm_base_url" value={selectedProfile.base_url || ""} />
            <input type="hidden" name="llm_api_key" value={selectedProfile.api_key} />
          </>
        ) : null}
        {mode === "api" && !selectedProfile ? (
          <Field label="API 格式">
            <Select name="llm_provider" defaultValue="openai-compatible">
              <option value="openai-compatible">OpenAI 兼容 / 中转站</option>
              <option value="openai">OpenAI</option>
              <option value="anthropic">Anthropic Messages</option>
              <option value="google">Google Gemini</option>
              <option value="azure">Azure OpenAI</option>
              <option value="deepseek">DeepSeek</option>
              <option value="openrouter">OpenRouter</option>
              <option value="xai">xAI</option>
              <option value="qwen">Qwen 国际</option>
              <option value="qwen-cn">Qwen 中国</option>
              <option value="glm">GLM 国际</option>
              <option value="glm-cn">GLM 中国</option>
              <option value="minimax">MiniMax 国际</option>
              <option value="minimax-cn">MiniMax 中国</option>
            </Select>
          </Field>
        ) : null}
        {mode !== "env" ? (
          <>
            {mode !== "api" || !selectedProfile ? (
              <>
                <Field label="模型名">
                  <Input
                    name="llm_model"
                    defaultValue={mode === "ollama" ? "qwen3:latest" : config.quick_model || ""}
                    placeholder="gpt-5.4-mini"
                  />
                </Field>
                <Field label="接口地址">
                  <Input
                    name="llm_base_url"
                    defaultValue={mode === "ollama" ? "http://localhost:11434/v1" : config.endpoint || ""}
                    placeholder="https://ai.yxkl.cloud/v1"
                  />
                </Field>
              </>
            ) : null}
          </>
        ) : null}
        {mode === "api" && !selectedProfile ? (
          <Field label="API Key">
            <Input name="llm_api_key" type="password" autoComplete="off" placeholder={apiKeyPlaceholder} />
          </Field>
        ) : null}
        {mode === "api" && !selectedProfile ? (
          <>
            <Field label="历史名称">
              <Input name="llm_profile_name" placeholder="例如 BigModel / gpt-5.4-mini" />
            </Field>
            <label className="inline-check">
              <input type="checkbox" name="llm_save_history" />
              <span>保存这次 API Key 到历史配置</span>
            </label>
          </>
        ) : null}
      </div>
      {mode === "env" ? (
        <p className="help-line">
          当前：{config.quick_model || "-"} / {config.endpoint || "provider default"}
        </p>
      ) : null}
    </fieldset>
  );
}

type ModelProfileDraft = {
  id?: string;
  name: string;
  provider: string;
  base_url: string;
  api_key: string;
  models: string[];
  selected_model: string;
};

function ModelsPage({
  config,
  profiles,
  onSave,
  onDelete,
}: {
  config: EnvConfig;
  profiles: ModelProviderProfile[];
  onSave: (profile: ModelProviderProfile) => Promise<void>;
  onDelete: (profileId: string) => void;
}) {
  const makeDraft = useCallback(
    (profile?: ModelProviderProfile): ModelProfileDraft => {
      if (profile) {
        const selectedModel = profile.selected_model || profile.models[0] || "";
        return {
          id: profile.id,
          name: profile.name,
          provider: profile.provider,
          base_url: profile.base_url || "",
          api_key: profile.api_key,
          models: profile.models.length ? profile.models : [selectedModel],
          selected_model: selectedModel,
        };
      }
      const provider = "openai-compatible";
      const model = config.quick_model || defaultModelsForProvider(provider)[0];
      return {
        name: "",
        provider,
        base_url: config.endpoint || defaultBaseUrlForProvider(provider),
        api_key: "",
        models: [model],
        selected_model: model,
      };
    },
    [config.endpoint, config.quick_model],
  );
  const [draft, setDraft] = useState<ModelProfileDraft>(() => makeDraft());
  const [message, setMessage] = useState("");
  const sortedProfiles = useMemo(() => sortProfiles(profiles), [profiles]);

  const resetDraft = () => {
    setDraft(makeDraft());
    setMessage("");
  };

  const updateDraft = (patch: Partial<ModelProfileDraft>) => {
    setDraft((current) => ({ ...current, ...patch }));
  };

  const updateModel = (index: number, value: string) => {
    setDraft((current) => {
      const models = [...current.models];
      models[index] = value;
      return {
        ...current,
        models,
        selected_model: current.selected_model || value,
      };
    });
  };

  const addModel = () => {
    setDraft((current) => ({ ...current, models: [...current.models, ""] }));
  };

  const removeModel = (index: number) => {
    setDraft((current) => {
      const models = current.models.filter((_, itemIndex) => itemIndex !== index);
      const nextModels = models.length ? models : [""];
      return {
        ...current,
        models: nextModels,
        selected_model: nextModels.includes(current.selected_model) ? current.selected_model : nextModels[0],
      };
    });
  };

  const changeProvider = (provider: string) => {
    const defaults = defaultModelsForProvider(provider);
    const baseUrl = defaultBaseUrlForProvider(provider);
    setDraft((current) => ({
      ...current,
      provider,
      base_url: current.id ? current.base_url : baseUrl,
      models: current.id ? current.models : defaults,
      selected_model: current.id ? current.selected_model : defaults[0],
    }));
  };

  const submitProfile = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const models = normalizeModels(draft.models);
    const selectedModel = draft.selected_model && models.includes(draft.selected_model) ? draft.selected_model : models[0];
    if (!draft.name.trim()) {
      setMessage("请填写供应商名称。");
      return;
    }
    if (!draft.api_key.trim()) {
      setMessage("请填写 API Key。");
      return;
    }
    if (!models.length || !selectedModel) {
      setMessage("至少添加一个模型名。");
      return;
    }
    if (draft.provider === "openai-compatible" && !draft.base_url.trim()) {
      setMessage("OpenAI 兼容接口需要填写 Base URL。");
      return;
    }
    const now = new Date().toISOString();
    const profile = {
      id: draft.id || createProfileId(),
      name: draft.name.trim(),
      provider: draft.provider,
      base_url: draft.base_url.trim(),
      api_key: draft.api_key.trim(),
      models,
      selected_model: selectedModel,
      created_at: profiles.find((profile) => profile.id === draft.id)?.created_at || now,
      updated_at: now,
    };
    setMessage("正在保存并应用到全局配置...");
    try {
      await onSave(profile);
      setMessage("已保存并应用为全局默认模型。");
    } catch (error) {
      setMessage(`已保存到历史，但应用全局失败：${error instanceof Error ? error.message : String(error)}`);
    }
  };

  return (
    <section className="models-layout">
      <Card className="model-list-panel">
        <CardHeader
          title="模型供应商"
          eyebrow="API key history"
          action={
            <Button type="button" variant="secondary" onClick={resetDraft}>
              <Plus data-icon="inline-start" />
              新建
            </Button>
          }
        />
        {sortedProfiles.length ? (
          <div className="profile-list">
            {sortedProfiles.map((profile) => (
              <button
                key={profile.id}
                className={draft.id === profile.id ? "profile-item active" : "profile-item"}
                type="button"
                onClick={() => {
                  setDraft(makeDraft(profile));
                  setMessage("");
                }}
              >
                <span className="provider-dot" aria-hidden="true" />
                <span>
                  <strong>{profile.name}</strong>
                  <small>{profile.models.length} 个模型 · {maskApiKey(profile.api_key)}</small>
                </span>
              </button>
            ))}
          </div>
        ) : (
          <EmptyState title="还没有保存的供应商" detail="在右侧添加一个 API 供应商后，就能在分析表单里直接选择它。" />
        )}
      </Card>

      <Card>
        <CardHeader
          title={draft.id ? "编辑模型供应商" : "添加模型供应商"}
          eyebrow="custom provider"
          action={
            draft.id ? (
              <Button
                type="button"
                variant="danger"
                onClick={() => {
                  if (draft.id) onDelete(draft.id);
                  resetDraft();
                }}
              >
                <Trash2 data-icon="inline-start" />
                删除
              </Button>
            ) : null
          }
        />
        <form className="form-grid model-form" onSubmit={submitProfile}>
          <Field label="名称">
            <Input
              value={draft.name}
              onChange={(event) => updateDraft({ name: event.target.value })}
              placeholder="如：智谱 GLM"
              autoComplete="off"
            />
          </Field>
          <Field label="API 格式">
            <Select value={draft.provider} onChange={(event) => changeProvider(event.target.value)}>
              {API_PROVIDER_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Base URL" hint="官方默认接口可以留空；中转站通常填写 https://.../v1">
            <Input
              value={draft.base_url}
              onChange={(event) => updateDraft({ base_url: event.target.value })}
              placeholder="https://api.example.com/v1"
              autoComplete="off"
            />
          </Field>
          <Field label="API Key" hint="保存在当前浏览器本地，不写入 .env。">
            <Input
              value={draft.api_key}
              onChange={(event) => updateDraft({ api_key: event.target.value })}
              type="password"
              placeholder="输入 API Key"
              autoComplete="off"
            />
          </Field>
          <div className="field span-2">
            <span>模型列表</span>
            <div className="model-list-editor">
              {draft.models.map((model, index) => (
                <div className="model-row" key={`model-${index}`}>
                  <Input
                    value={model}
                    onChange={(event) => updateModel(index, event.target.value)}
                    placeholder="gpt-5.4-mini"
                    autoComplete="off"
                    aria-label={`模型 ${index + 1}`}
                  />
                  <label className="model-default">
                    <input
                      type="radio"
                      name="default_model"
                      checked={draft.selected_model === model && Boolean(model.trim())}
                      onChange={() => updateDraft({ selected_model: model })}
                      disabled={!model.trim()}
                    />
                    默认
                  </label>
                  <IconButton label="删除模型" type="button" onClick={() => removeModel(index)}>
                    <Trash2 />
                  </IconButton>
                </div>
              ))}
            </div>
            <Button type="button" variant="secondary" onClick={addModel}>
              <Plus data-icon="inline-start" />
              添加模型
            </Button>
          </div>
          {message ? <p className="model-message span-2">{message}</p> : null}
          <div className="form-actions span-2">
            <Button type="submit">
              <CheckCircle2 data-icon="inline-start" />
              保存供应商
            </Button>
          </div>
        </form>
      </Card>
    </section>
  );
}

function ReportsPage({
  reports,
  selectedReport,
  insight,
  insightLoading,
  deleteTarget,
  setDeleteTarget,
  onRefresh,
  onOpenInsight,
  onDelete,
  isRunning,
}: {
  reports: ReportItem[];
  selectedReport: ReportItem | null;
  insight: RecommendationReport | null;
  insightLoading: boolean;
  deleteTarget: string;
  setDeleteTarget: (name: string) => void;
  onRefresh: () => void;
  onOpenInsight: (report: ReportItem) => void;
  onDelete: (name: string) => void;
  isRunning: boolean;
}) {
  const kindData = useMemo(() => {
    const counts = new Map<string, number>();
    for (const report of reports) {
      const label = reportKindLabel(report.metadata?.kind);
      counts.set(label, (counts.get(label) || 0) + 1);
    }
    return Array.from(counts, ([name, value]) => ({ name, value }));
  }, [reports]);

  return (
    <section className="reports-layout">
      <Card className="reports-list-card">
        <CardHeader
          title="历史报告"
          eyebrow="reports"
          action={
            <Button variant="secondary" type="button" onClick={onRefresh}>
              <RefreshCcw data-icon="inline-start" />
              刷新
            </Button>
          }
        />
        {reports.length === 0 ? (
          <EmptyState title="暂无报告" detail="完成一次分析后会出现在这里。" />
        ) : (
          <div className="report-list">
            {reports.map((report) => (
              <article
                key={report.name}
                className={selectedReport?.name === report.name ? "report-item active" : "report-item"}
              >
                <button type="button" onClick={() => onOpenInsight(report)}>
                  <strong>{report.metadata?.title || report.name}</strong>
                  <span>{formatDateTime(report.updated_at)}</span>
                  <div className="report-tags">
                    <Badge tone={report.metadata?.kind === "recommendation" ? "accent" : "neutral"}>
                      {reportKindLabel(report.metadata?.kind)}
                    </Badge>
                    {report.metadata?.model ? <Badge>{String(report.metadata.model)}</Badge> : null}
                    {report.metadata?.duration_seconds ? (
                      <Badge>{formatDuration(Number(report.metadata.duration_seconds))}</Badge>
                    ) : null}
                    {report.metadata?.total_size_bytes ? (
                      <Badge>{formatBytes(Number(report.metadata.total_size_bytes))}</Badge>
                    ) : null}
                  </div>
                </button>
                <div className="report-actions">
                  {report.markdown_url ? (
                    <a href={report.markdown_url} target="_blank" rel="noreferrer">
                      <FileText />
                      Markdown
                    </a>
                  ) : null}
                  {report.docx_url ? (
                    <a href={report.docx_url} target="_blank" rel="noreferrer">
                      <Download />
                      Word
                    </a>
                  ) : null}
                  {report.word_view_url ? (
                    <a href={report.word_view_url} target="_blank" rel="noreferrer">
                      <Eye />
                      在线打开
                    </a>
                  ) : null}
                  <button
                    type="button"
                    className="danger-link"
                    onClick={() => setDeleteTarget(report.name)}
                    disabled={isRunning}
                  >
                    <Trash2 />
                    删除
                  </button>
                </div>
                {deleteTarget === report.name ? (
                  <div className="delete-confirm">
                    <span>确认删除这个报告目录？</span>
                    <Button variant="danger" type="button" onClick={() => onDelete(report.name)}>
                      删除
                    </Button>
                    <Button variant="quiet" type="button" onClick={() => setDeleteTarget("")}>
                      取消
                    </Button>
                  </div>
                ) : null}
              </article>
            ))}
          </div>
        )}
      </Card>
      <div className="report-insight-column">
        <Card>
          <CardHeader title="报告分布" eyebrow="overview" />
          <div className="chart-box short">
            {kindData.length ? (
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie
                    data={kindData}
                    dataKey="value"
                    nameKey="name"
                    innerRadius={42}
                    outerRadius={78}
                    isAnimationActive={false}
                  >
                    {kindData.map((item, index) => (
                      <Cell key={item.name} fill={CHART_COLORS[index % CHART_COLORS.length]} />
                    ))}
                  </Pie>
                  <ChartTooltip />
                </PieChart>
              </ResponsiveContainer>
            ) : (
              <EmptyState title="暂无数据" />
            )}
          </div>
          {kindData.length ? (
            <div className="chart-legend">
              {kindData.map((item, index) => (
                <span key={item.name}>
                  <i style={{ background: CHART_COLORS[index % CHART_COLORS.length] }} />
                  {item.name} {item.value}
                </span>
              ))}
            </div>
          ) : null}
        </Card>
        <ReportInsightCard report={selectedReport} insight={insight} loading={insightLoading} />
      </div>
    </section>
  );
}

function ReportInsightCard({
  report,
  insight,
  loading,
}: {
  report: ReportItem | null;
  insight: RecommendationReport | null;
  loading: boolean;
}) {
  const recommendations = insight?.recommendations || [];
  const scoreData = recommendations.map((item) => ({
    symbol: item.symbol,
    score: Math.round(Number(item.final_score || 0)),
    confidence: numericPercent(item.confidence),
    position: parsePosition(item.position),
  }));
  const consensusData = recommendations.reduce<Array<{ name: string; value: number }>>((acc, item) => {
    const name = consensusStrength(item.committee_consensus);
    const found = acc.find((entry) => entry.name === name);
    if (found) found.value += 1;
    else acc.push({ name, value: 1 });
    return acc;
  }, []);

  return (
    <Card>
      <CardHeader title="荐股洞察" eyebrow={report?.name || "selection"} />
      {loading ? (
        <div className="loading-row">
          <Loader2 className="spin" />
          <span>读取荐股明细</span>
        </div>
      ) : !report ? (
        <EmptyState title="选择一份荐股报告" detail="右侧会显示候选评分、仓位和团队共识。" />
      ) : report.metadata?.kind !== "recommendation" ? (
        <EmptyState title="这是一份单标报告" detail="单标报告可直接打开 Markdown 或 Word 查看。" />
      ) : !insight ? (
        <EmptyState title="未读取到 recommendation.json" detail="旧报告可能没有结构化荐股明细。" />
      ) : (
        <div className="insight-stack">
          <div className="chart-box">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={scoreData}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="symbol" />
                <YAxis />
                <ChartTooltip />
                <Bar
                  dataKey="score"
                  name="评分"
                  fill="#2f8f83"
                  radius={[4, 4, 0, 0]}
                  isAnimationActive={false}
                />
                <Bar
                  dataKey="confidence"
                  name="信心"
                  fill="#c98b3c"
                  radius={[4, 4, 0, 0]}
                  isAnimationActive={false}
                />
              </BarChart>
            </ResponsiveContainer>
          </div>
          <div className="chart-box short">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={scoreData}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="symbol" />
                <YAxis />
                <ChartTooltip />
                <Bar
                  dataKey="position"
                  name="仓位 %"
                  fill="#385a73"
                  radius={[4, 4, 0, 0]}
                  isAnimationActive={false}
                />
              </BarChart>
            </ResponsiveContainer>
          </div>
          <div className="consensus-row">
            {consensusData.map((item, index) => (
              <Badge key={item.name} tone={index === 0 ? "accent" : "neutral"}>
                团队共识{item.name}：{item.value}
              </Badge>
            ))}
          </div>
          <div className="recommendation-table">
            {recommendations.map((item) => (
              <article key={item.symbol}>
                <strong>
                  {item.rank ? `${item.rank}. ` : ""}
                  {item.symbol}
                </strong>
                <span>{item.action || "-"}</span>
                <span>{item.position || "-"}</span>
                <small>
                  有效至 {item.valid_until || "-"} / 入场 {item.entry_price_range || "-"} / 止损{" "}
                  {item.stop_loss_price || "-"}
                </small>
              </article>
            ))}
          </div>
        </div>
      )}
    </Card>
  );
}

function DiagnosticsPage({
  doctor,
  onRefresh,
  config,
}: {
  doctor: DoctorPayload | null;
  onRefresh: () => void;
  config: EnvConfig;
}) {
  const checks = doctor?.checks || [];
  const dataSources = doctor?.data_sources;
  const chains = Object.entries(dataSources?.chains || {});
  const cooldowns = dataSources?.cooldowns || [];
  return (
    <section className="diagnostics-layout">
      <Card>
        <CardHeader
          title="系统诊断"
          eyebrow="doctor"
          action={
            <Button variant="secondary" type="button" onClick={onRefresh}>
              <RefreshCcw data-icon="inline-start" />
              刷新
            </Button>
          }
        />
        <div className="diagnostic-summary">
          <Metric icon={CheckCircle2} label="正常" value={doctor?.summary?.ready || 0} tone="ready" />
          <Metric icon={AlertTriangle} label="注意" value={doctor?.summary?.warn || 0} tone="warn" />
          <Metric icon={ShieldAlert} label="异常" value={doctor?.summary?.error || 0} tone="error" />
          <Metric icon={Gauge} label="端口" value={doctor?.server?.port || "-"} />
        </div>
        <div className="config-grid">
          <div>
            <span>供应商</span>
            <strong>{config.provider || "-"}</strong>
          </div>
          <div>
            <span>快速模型</span>
            <strong>{config.quick_model || "-"}</strong>
          </div>
          <div>
            <span>深度模型</span>
            <strong>{config.deep_model || "-"}</strong>
          </div>
          <div>
            <span>接口</span>
            <strong>{config.endpoint || "provider default"}</strong>
          </div>
        </div>
      </Card>
      <Card>
        <CardHeader title="数据源路由" eyebrow="free data" />
        <div className="diagnostic-summary">
          <Metric
            icon={Database}
            label="公共源超时"
            value={dataSources?.public_timeout_seconds ? `${dataSources.public_timeout_seconds}s` : "-"}
            tone="accent"
          />
          <Metric
            icon={Gauge}
            label="通用冷却"
            value={formatCooldownSeconds(dataSources?.vendor_cooldown_seconds)}
            tone="warn"
          />
          <Metric
            icon={History}
            label="yfinance 冷却"
            value={formatCooldownSeconds(dataSources?.yfinance_cooldown_seconds)}
            tone="warn"
          />
          <Metric
            icon={ClipboardList}
            label="成功缓存"
            value={dataSources?.cache?.entries || 0}
            tone={(dataSources?.cache?.entries || 0) > 0 ? "accent" : "ready"}
          />
        </div>
        <div className="data-source-panel">
          <div className="source-chain-list">
            {chains.length === 0 ? (
              <EmptyState title="暂无数据源链路" detail={dataSources?.error || "诊断接口暂未返回数据源状态。"} />
            ) : (
              chains.map(([key, vendors]) => (
                <article className="source-chain" key={key}>
                  <div className="source-chain-title">
                    <strong>{DATA_SOURCE_CHAIN_LABELS[key] || key}</strong>
                    <Badge tone="accent">{vendors.length} 个源</Badge>
                  </div>
                  <div className="source-chain-row">
                    {vendors.map((vendor, index) => (
                      <span key={`${key}-${vendor}`}>
                        {index > 0 ? <i aria-hidden="true">→</i> : null}
                        <b>{vendor}</b>
                      </span>
                    ))}
                  </div>
                </article>
              ))
            )}
          </div>
          <div className="cooldown-panel">
            <strong>当前冷却</strong>
            <div className="cooldown-clear">
              <AlertTriangle />
              <span>活跃冷却源：{cooldowns.length}</span>
            </div>
            <div className="cooldown-clear">
              <Gauge />
              <span>启用节流源：{dataSources?.throttle?.enabled_vendors || 0}</span>
            </div>
            <div className="cooldown-clear">
              <Database />
              <span>
                磁盘缓存：{dataSources?.cache?.disk?.enabled === false ? "关闭" : `${dataSources?.cache?.disk?.entries || 0} 条`}
              </span>
            </div>
            {cooldowns.length === 0 ? (
              <div className="cooldown-clear">
                <CheckCircle2 />
                <span>当前无冷却源，所有主链路可正常尝试。</span>
              </div>
            ) : (
              <div className="cooldown-list">
                {cooldowns.map((item, index) => (
                  <div key={`${cooldownName(item)}-${index}`}>
                    <AlertTriangle />
                    <span>{cooldownName(item)}</span>
                    <Badge tone="warn">{formatCooldownSeconds(item.remaining_seconds)}</Badge>
                  </div>
                ))}
              </div>
            )}
            {dataSources?.notes?.length ? (
              <ul className="source-notes">
                {dataSources.notes.map((note) => (
                  <li key={note}>{note}</li>
                ))}
              </ul>
            ) : null}
          </div>
        </div>
      </Card>
      <div className="diagnostic-grid">
        {checks.length === 0 ? (
          <EmptyState title="暂无诊断结果" />
        ) : (
          checks.map((check) => (
            <article className={`diagnostic-card ${check.status}`} key={`${check.name}-${check.message}`}>
              <div>
                <strong>{check.name}</strong>
                <Badge tone={check.status === "ready" ? "ready" : check.status === "warn" ? "warn" : "error"}>
                  {statusLabel(check.status)}
                </Badge>
              </div>
              <p>{check.message}</p>
              {check.impact ? <small>{check.impact}</small> : null}
            </article>
          ))
        )}
      </div>
    </section>
  );
}

function LogsPage({
  job,
  logs,
  progress,
  onStop,
}: {
  job: JobSnapshot | null;
  logs: LogItem[];
  progress: { value: number; stage: string };
  onStop: () => void;
}) {
  const timeline = logs.filter((item) =>
    ["start", "config", "progress", "done", "error"].includes(String(item.event || "")),
  );
  return (
    <section className="logs-layout">
      <Card>
        <CardHeader
          title="任务状态"
          eyebrow={job?.id || "job"}
          action={
            <Button variant="danger" type="button" onClick={onStop} disabled={job?.status !== "running"}>
              <Square data-icon="inline-start" />
              停止
            </Button>
          }
        />
        <div className="log-metrics">
          <Metric icon={Workflow} label="阶段" value={progress.stage} />
          <Metric icon={BarChart3} label="进度" value={`${Math.round(progress.value)}%`} tone="accent" />
          <Metric icon={History} label="状态" value={statusLabel(job?.status || "idle")} />
          <Metric icon={FileDown} label="输出" value={job?.result ? "已生成" : "-"} />
        </div>
        <ProgressBar value={progress.value} />
      </Card>
      <div className="log-grid">
        <Card>
          <CardHeader title="阶段时间线" eyebrow="timeline" />
          <div className="timeline">
            {timeline.length === 0 ? (
              <EmptyState title="暂无阶段日志" />
            ) : (
              timeline.slice(-18).map((item, index) => (
                <div key={`${item.time}-${index}`} className="timeline-item">
                  <time>{item.time || "--:--:--"}</time>
                  <span>{item.message || ""}</span>
                </div>
              ))
            )}
          </div>
        </Card>
        <Card tone="terminal">
          <CardHeader title="原始日志" eyebrow="stdout" />
          <LogConsole logs={logs} />
        </Card>
      </div>
    </section>
  );
}

function LogConsole({ logs }: { logs: LogItem[] }) {
  const ref = useRef<HTMLPreElement | null>(null);
  const text = useMemo(() => logs.map(logLine).join("\n"), [logs]);
  useEffect(() => {
    if (ref.current) ref.current.scrollTop = ref.current.scrollHeight;
  }, [text]);
  return (
    <pre ref={ref} className="log-console">
      {text || "等待任务输出..."}
    </pre>
  );
}

function Metric({
  icon: Icon,
  label,
  value,
  tone = "neutral",
}: {
  icon: LucideIcon;
  label: string;
  value: string | number;
  tone?: "neutral" | "ready" | "warn" | "error" | "accent";
}) {
  return (
    <div className={`metric metric-${tone}`}>
      <Icon />
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

export default App;
