export type Health = {
  status: string;
  database: string;
  kafka_configured: boolean;
  worker: string;
  simulation_only: boolean;
  authentication_required: boolean;
};

export type DashboardSummary = {
  trades_total: number;
  settled: number;
  failed: number;
  pending: number;
  open_exceptions: number;
  risk_distribution: Record<string, number>;
  status_distribution: Record<string, number>;
  exception_distribution: Record<string, number>;
  notional_by_currency: Record<string, number>;
  trade_count_by_currency: Record<string, number>;
  high_risk_predictions: number;
  simulation_only: boolean;
};

export type MonitoringSummary = {
  database: string;
  worker: string;
  worker_last_heartbeat: string | null;
  worker_processed_events: number;
  worker_has_error: boolean;
  kafka_configured: boolean;
  outbox: {
    pending: number;
    published: number;
    dead_letter: number;
    publish_errors_recorded: number;
  };
  prediction_artifacts: Record<string, boolean>;
  simulation_only: boolean;
};

export type CounterpartySummary = {
  id: string;
  name: string;
  region: string;
  trade_count: number;
  settled_count: number;
  failed_count: number;
  open_exceptions: number;
  settlement_rate: number | null;
  simulation_only: boolean;
};

export type CounterpartyRelationship = {
  id: string;
  name: string;
  region: string;
  shared_instruments: string[];
  shared_currencies: string[];
};

export type Trade = {
  id: string;
  counterparty_id: string;
  counterparty_name: string;
  instrument_type: string;
  quantity: string;
  trade_value: string;
  currency: string;
  side: string;
  executed_at: string;
  expected_settlement_date: string;
  cash_available: string;
  securities_available: string;
  status: string;
  scenario: string;
};

export type TradePage = {
  items: Trade[];
  total: number;
  limit: number;
  offset: number;
};

export type SettlementEvent = {
  event_id: string;
  event_type: string;
  sequence_number: number;
  occurred_at: string;
  payload: Record<string, unknown>;
};

export type ExceptionRecord = {
  id: string;
  trade_id: string;
  category: string;
  description: string;
  evidence: Record<string, unknown>;
  status: string;
  created_at: string;
};

export type Investigation = {
  action: string;
  note: string | null;
  actor: string;
  created_at: string;
};

export type ExceptionDetail = ExceptionRecord & { investigations: Investigation[] };

export type RiskPrediction = {
  id: string;
  trade_id: string;
  prediction_stage: string;
  probability: number;
  risk_category: string;
  model_version: string;
  explanation: {
    synthetic_only?: boolean;
    threshold?: number;
    shap_factors?: { feature: string; contribution: number }[];
  };
  predicted_at: string;
  synthetic_only?: boolean;
};

export type SimulationRequest = {
  count: number;
  seed: number;
  as_of_date?: string;
  scenarios?: string[];
};

export type SimulationResponse = {
  simulation_id: string;
  seed: number;
  requested_count: number;
  trades_created: number;
  events_queued: number;
  status: string;
};

export type SimulationProgress = {
  simulation_id: string;
  seed: number;
  status: string;
  trades_created: number;
  events: Record<string, number>;
  events_persisted: number;
  events_expected: number;
};

const baseUrl = (import.meta.env.VITE_API_BASE_URL ?? "/api/v1").replace(/\/$/, "");

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export function getAccessToken(): string {
  return sessionStorage.getItem("settlesense-access-token") ?? "";
}

export function saveAccessToken(token: string): void {
  if (token) sessionStorage.setItem("settlesense-access-token", token);
  else sessionStorage.removeItem("settlesense-access-token");
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getAccessToken();
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  if (init.body) headers.set("Content-Type", "application/json");
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let response: Response;
  try {
    response = await fetch(`${baseUrl}${path}`, { ...init, headers });
  } catch {
    throw new ApiError(0, "Can’t reach the SettleSense API. Check that the backend is running.");
  }
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string };
    throw new ApiError(response.status, body.detail ?? `Request failed (${response.status})`);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}
