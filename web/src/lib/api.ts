// Typed client for /admin/api. The admin token lives in memory, with a
// sessionStorage fallback (wrapped: storage can throw or be unavailable).

const STORAGE_KEY = "br.admin_token";
let memoryToken: string | null = null;

export function getToken(): string | null {
  if (memoryToken) return memoryToken;
  try {
    memoryToken = window.sessionStorage.getItem(STORAGE_KEY);
  } catch {
    /* storage unavailable */
  }
  return memoryToken;
}

export function setToken(token: string | null): void {
  memoryToken = token;
  try {
    if (token) window.sessionStorage.setItem(STORAGE_KEY, token);
    else window.sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    /* storage unavailable */
  }
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public type?: string,
  ) {
    super(message);
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`/admin/api${path}`, {
    ...init,
    headers: {
      ...(init.body ? { "Content-Type": "application/json" } : {}),
      Authorization: `Bearer ${getToken() ?? ""}`,
      ...init.headers,
    },
  });
  if (!res.ok) {
    let message = `${res.status} ${res.statusText}`;
    let type: string | undefined;
    try {
      const body = await res.json();
      message = body?.error?.message ?? message;
      type = body?.error?.type;
    } catch {
      /* non-JSON error */
    }
    throw new ApiError(res.status, message, type);
  }
  return res.json() as Promise<T>;
}

// ---------------------------------------------------------------- types

export type Route = "ember" | "escalated" | "escalated_unresolved" | "cache" | "error";

export interface Budget {
  spent_usd: number;
  reserved_usd: number;
  limit_usd: number;
  remaining_usd: number;
  fraction_used: number;
  warn_fraction: number;
  warning: boolean;
}

export interface Stats {
  window: string;
  budget: Budget;
  requests: number;
  errors: number;
  routes: Record<"ember" | "escalated" | "escalated_unresolved" | "cache", number>;
  actual_cost_usd: number;
  counterfactual_cost_usd: number;
  saved_usd: number;
  savings_pct: number | null;
  ember_handled_pct: number | null;
  escalation_rate: number | null;
  cache_hit_rate: number | null;
  p50_latency_ms: number | null;
  cost_per_1k_requests_usd: number | null;
  estimated_counterfactual_share: number | null;
  top_failure_reasons: { check: string; reason: string; count: number }[];
  spend_by_source: Record<string, number>;
}

export interface TimePoint {
  t: string;
  requests: number;
  actual_usd: number;
  counterfactual_usd: number;
  cum_actual_usd: number;
  cum_counterfactual_usd: number;
}

export interface RequestRow {
  id: string;
  created_at: string;
  mode: string;
  route: Route | null;
  source: string;
  check_name: string | null;
  check_passed: boolean | null;
  check_confidence: number | null;
  check_reason: string | null;
  actual_cost_usd: number;
  counterfactual_cost_usd: number | null;
  counterfactual_is_estimate: boolean | null;
  saved_usd: number | null;
  latency_ms: number | null;
  status_code: number | null;
  error: string | null;
  prompt_preview: string | null;
}

export interface CallRow {
  id: number;
  role: string;
  model: string;
  prompt_tokens: number;
  cached_tokens: number;
  completion_tokens: number;
  reasoning_tokens: number | null;
  cost_usd: number;
  cost_is_estimate: boolean;
  latency_ms: number | null;
  upstream_status: number | null;
  created_at: string;
}

export interface RequestDetail {
  request: RequestRow;
  calls: CallRow[];
  cost_math: string[];
}

export interface Page<T> {
  total: number;
  limit: number;
  offset: number;
  items: T[];
}

export interface PlaygroundStep {
  step: "primary" | "check" | "escalation" | "cache" | "budget_stop";
  model?: string;
  name?: string;
  passed?: boolean;
  reason?: string;
  route?: string;
  cost_usd?: number;
}

export interface PlaygroundResult {
  request_id: string;
  route: Route;
  check: { name: string; passed: boolean; confidence: number | null; reason: string } | null;
  answer: string | null;
  tool_calls: unknown;
  model: string | null;
  actual_cost_usd: number;
  counterfactual_cost_usd: number | null;
  counterfactual_is_estimate: boolean;
  saved_usd: number | null;
  latency_ms: number;
  steps: PlaygroundStep[];
}

export interface BenchmarkRun {
  id: number;
  suite: string;
  mode: "auto" | "ember_only" | "escalate_only";
  n_items: number;
  started_at: string;
  finished_at: string | null;
  status: string;
  accuracy: number | null;
  total_cost_usd: number | null;
  cost_per_correct: number | null;
  escalation_rate: number | null;
  p50_latency_ms: number | null;
  dataset_revision: string | null;
  git_sha: string | null;
  notes: string | null;
}

export interface Rates {
  input_per_mtok: number;
  cached_input_per_mtok: number | null;
  output_per_mtok: number;
}

export interface Config {
  ember_model: string;
  escalation_model: string;
  escalation_strategy: string;
  counterfactual_model: string;
  budget_limit_usd: number;
  effective_limit_usd: number;
  dev_spend_limit_usd: number;
  budget_warn_fraction: number;
  self_grade_threshold: number;
  verifier_reasoning_effort: string;
  default_max_tokens: number;
  cache_ttl_seconds: number;
  rate_limit_per_minute: number;
  app_env: string;
  demo_mode: boolean;
  pricing: {
    checked_at: string;
    source: string;
    currency: string;
    models: Record<string, Rates & { long_context: (Rates & { threshold_input_tokens: number }) | null }>;
  };
}
