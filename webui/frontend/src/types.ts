export type ViewId = "run" | "recommend" | "models" | "reports" | "diagnostics" | "logs";

export type LlmMode = "env" | "ollama" | "api";

export interface ModelProviderProfile {
  id: string;
  name: string;
  provider: string;
  base_url?: string;
  api_key: string;
  models: string[];
  selected_model?: string;
  created_at: string;
  updated_at: string;
  last_used_at?: string;
}

export interface EnvConfig {
  provider?: string;
  quick_model?: string;
  deep_model?: string;
  endpoint?: string;
  key_suffix?: string;
  key_env?: string;
  fred_key_suffix?: string;
  rsshub_base_url?: string;
}

export interface LlmSettings {
  mode: LlmMode;
  provider?: string;
  model?: string;
  base_url?: string;
  api_key?: string;
}

export interface LogItem {
  event?: string;
  message?: string;
  time?: string;
  stage?: string;
  percent?: number;
  decision?: string;
  [key: string]: unknown;
}

export interface JobSnapshot {
  id: string;
  params?: Record<string, unknown>;
  status: "running" | "done" | "error" | string;
  logs: LogItem[];
  result?: Record<string, unknown> | null;
  started_at?: string;
  finished_at?: string | null;
  returncode?: number | null;
}

export interface ReportMetadataSummary {
  kind?: string;
  title?: string;
  model?: string;
  provider?: string;
  endpoint?: string;
  duration_seconds?: number;
  total_size_bytes?: number;
  candidate_count?: number;
  section_count?: number;
  selected_symbols?: string[];
  warnings_count?: number;
  inferred?: boolean;
  [key: string]: unknown;
}

export interface ReportItem {
  name: string;
  updated_at: string;
  markdown_url?: string;
  docx_url?: string;
  word_view_url?: string;
  metadata_url?: string;
  folder?: string;
  metadata?: ReportMetadataSummary;
}

export interface DoctorCheck {
  name: string;
  status: "ready" | "warn" | "error" | string;
  message: string;
  impact?: string;
}

export interface DataSourceCooldown {
  scope?: string;
  method?: string;
  vendor?: string;
  source?: string;
  remaining_seconds?: number;
}

export interface DataSourceStatus {
  public_timeout_seconds?: number;
  vendor_cooldown_seconds?: number;
  yfinance_cooldown_seconds?: number;
  a_share_quote_cooldown_seconds?: number;
  chains?: Record<string, string[]>;
  cache?: {
    entries?: number;
    by_method?: Record<string, number>;
    disk?: {
      enabled?: boolean;
      entries?: number;
      hits?: number;
      writes?: number;
      errors?: number;
      dir?: string;
    };
    items?: Array<{
      method?: string;
      vendor_config?: string;
      remaining_seconds?: number;
    }>;
  };
  fred?: {
    enabled?: boolean;
    entries?: number;
    dir?: string;
    min_interval_seconds?: number;
    cache_ttl_seconds?: number;
    max_retries?: number;
    error?: string;
  };
  throttle?: {
    enabled_vendors?: number;
    vendors?: Array<{
      vendor?: string;
      min_interval_seconds?: number;
      ready_in_seconds?: number;
    }>;
  };
  cooldowns?: DataSourceCooldown[];
  notes?: string[];
  error?: string;
}

export interface DoctorPayload {
  generated_at?: string;
  server?: {
    host?: string;
    port?: number;
    url?: string;
    backup_ports?: number[];
  };
  config?: EnvConfig;
  checks?: DoctorCheck[];
  data_sources?: DataSourceStatus;
  latest_reports?: ReportItem[];
  summary?: {
    ready?: number;
    warn?: number;
    error?: number;
  };
}

export interface RecommendationItem {
  rank?: number;
  symbol: string;
  action?: string;
  position?: string;
  confidence?: number;
  final_score?: number;
  time_horizon?: string;
  valid_until?: string;
  reference_price?: number | null;
  entry_price_range?: string;
  stop_loss_price?: string;
  committee_consensus?: string;
  dissenting_views?: string[];
  no_trade_reason?: string;
  core_reasons?: string[];
  main_risks?: string[];
}

export interface RecommendationReport {
  market?: string;
  horizon?: string;
  generated_at?: string;
  recommendations?: RecommendationItem[];
  warnings?: string[];
  market_context?: Record<string, unknown>;
  agent_plan?: {
    selected_agents?: string[];
    skipped_agents?: Record<string, string>;
    layers?: Record<string, string[]>;
  };
}
