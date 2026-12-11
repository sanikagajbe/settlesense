import {
  Activity,
  ArrowDownLeft,
  ArrowUpRight,
  Bell,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  Clock3,
  Command,
  Database,
  FileClock,
  Filter,
  Gauge,
  HelpCircle,
  LayoutDashboard,
  LockKeyhole,
  LogOut,
  Menu,
  MoreHorizontal,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  X,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { api, ApiError, getAccessToken, saveAccessToken } from "./api";
import type {
  ExceptionDetail,
  ExceptionRecord,
  Health,
  RiskPrediction,
  SettlementEvent,
  SimulationProgress,
  SimulationResponse,
  Trade,
} from "./api";

type View = "overview" | "trades" | "exceptions";
type Toast = { tone: "success" | "error"; message: string };

const navItems: { id: View; label: string; icon: typeof LayoutDashboard }[] = [
  { id: "overview", label: "Overview", icon: LayoutDashboard },
  { id: "trades", label: "Trade book", icon: Activity },
  { id: "exceptions", label: "Exceptions", icon: CircleAlert },
];

const statusColors: Record<string, string> = {
  settled: "#2d8a71",
  created: "#7d93a9",
  confirmed: "#5283b5",
  instructions_received: "#8c73bd",
  exception_open: "#d98c39",
  failed: "#c65b58",
  delayed: "#ce7843",
};

const formatMoney = (value: string | number, currency = "USD") =>
  new Intl.NumberFormat("en-US", {
    style: "currency",
    currency,
    maximumFractionDigits: 0,
  }).format(Number(value));

const formatDate = (value: string, options?: Intl.DateTimeFormatOptions) =>
  new Intl.DateTimeFormat("en-US", options ?? { month: "short", day: "numeric", year: "numeric" }).format(
    /^\d{4}-\d{2}-\d{2}$/.test(value) ? new Date(`${value}T12:00:00`) : new Date(value),
  );

const titleCase = (value: string) =>
  value.replaceAll("_", " ").replaceAll(".", " · ").replace(/\b\w/g, (letter) => letter.toUpperCase());

function App() {
  const [view, setView] = useState<View>("overview");
  const [health, setHealth] = useState<Health | null>(null);
  const [authorized, setAuthorized] = useState(false);
  const [authLoading, setAuthLoading] = useState(true);
  const [authError, setAuthError] = useState("");
  const [tokenInput, setTokenInput] = useState("");
  const [trades, setTrades] = useState<Trade[]>([]);
  const [exceptions, setExceptions] = useState<ExceptionRecord[]>([]);
  const [dataLoading, setDataLoading] = useState(false);
  const [dataError, setDataError] = useState("");
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [showSimulation, setShowSimulation] = useState(false);
  const [simulationBusy, setSimulationBusy] = useState(false);
  const [simulationRun, setSimulationRun] = useState<SimulationProgress | null>(() => {
    const saved = localStorage.getItem("settlesense-last-simulation");
    return saved ? (JSON.parse(saved) as SimulationProgress) : null;
  });
  const [toast, setToast] = useState<Toast | null>(null);
  const [selectedTrade, setSelectedTrade] = useState<Trade | null>(null);
  const [tradeEvents, setTradeEvents] = useState<SettlementEvent[]>([]);
  const [riskPredictions, setRiskPredictions] = useState<RiskPrediction[]>([]);
  const [tradeDetailLoading, setTradeDetailLoading] = useState(false);
  const [riskBusy, setRiskBusy] = useState(false);
  const [selectedException, setSelectedException] = useState<ExceptionDetail | null>(null);
  const [exceptionNote, setExceptionNote] = useState("");
  const [exceptionBusy, setExceptionBusy] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  const showToast = useCallback((message: string, tone: Toast["tone"] = "success") => {
    setToast({ message, tone });
    window.setTimeout(() => setToast(null), 3800);
  }, []);

  const loadHealth = useCallback(async () => {
    const value = await api<Health>("/health");
    setHealth(value);
    return value;
  }, []);

  const loadData = useCallback(async (quiet = false) => {
    if (!quiet) setDataLoading(true);
    setDataError("");
    try {
      const [tradeRows, exceptionRows] = await Promise.all([
        api<Trade[]>("/trades?limit=200"),
        api<ExceptionRecord[]>("/exceptions?limit=200"),
      ]);
      setTrades(tradeRows);
      setExceptions(exceptionRows);
      setLastUpdated(new Date());
    } catch (error) {
      const message = error instanceof Error ? error.message : "Could not load workspace data";
      setDataError(message);
      if (error instanceof ApiError && error.status === 401) {
        saveAccessToken("");
        setAuthorized(false);
        setAuthError("Your access key has expired. Please sign in again.");
        void loadHealth().catch(() => undefined);
      }
    } finally {
      if (!quiet) setDataLoading(false);
    }
  }, [loadHealth]);

  useEffect(() => {
    let active = true;
    void (async () => {
      setAuthLoading(true);
      try {
        const currentHealth = await loadHealth();
        if (!active) return;
        if (!currentHealth.authentication_required) {
          setAuthorized(true);
          return;
        }
        if (getAccessToken()) {
          try {
            await api<Trade[]>("/trades?limit=1");
            if (active) setAuthorized(true);
          } catch {
            saveAccessToken("");
            if (active) setAuthError("Enter the access key configured for this backend.");
          }
        } else setAuthError("Enter the access key configured for this backend.");
      } catch (error) {
        if (active) setAuthError(error instanceof Error ? error.message : "Could not reach the API");
      } finally {
        if (active) setAuthLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [loadHealth]);

  useEffect(() => {
    if (!authorized) return;
    void loadData();
    const timer = window.setInterval(() => void loadData(true), 10_000);
    return () => window.clearInterval(timer);
  }, [authorized, loadData]);

  const openTrade = async (trade: Trade) => {
    setSelectedTrade(trade);
    setTradeDetailLoading(true);
    setTradeEvents([]);
    setRiskPredictions([]);
    try {
      const [events, predictions] = await Promise.all([
        api<SettlementEvent[]>(`/trades/${trade.id}/events`),
        api<RiskPrediction[]>(`/trades/${trade.id}/risk-predictions`),
      ]);
      setTradeEvents(events);
      setRiskPredictions(predictions);
    } catch (error) {
      showToast(error instanceof Error ? error.message : "Could not load trade details", "error");
    } finally {
      setTradeDetailLoading(false);
    }
  };

  const openException = async (exception: ExceptionRecord) => {
    setSelectedException(null);
    setExceptionNote("");
    try {
      const detail = await api<ExceptionDetail>(`/exceptions/${exception.id}`);
      setSelectedException(detail);
    } catch (error) {
      showToast(error instanceof Error ? error.message : "Could not load exception", "error");
    }
  };

  const submitSimulation = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const count = Number(form.get("count"));
    const seed = Number(form.get("seed"));
    const asOfDate = String(form.get("as_of_date") || "");
    setSimulationBusy(true);
    try {
      const created = await api<SimulationResponse>("/simulations", {
        method: "POST",
        body: JSON.stringify({ count, seed, ...(asOfDate ? { as_of_date: asOfDate } : {}) }),
      });
      setShowSimulation(false);
      showToast(`Simulation created · ${created.trades_created} synthetic trades`);
      const initial: SimulationProgress = {
        simulation_id: created.simulation_id,
        seed: created.seed,
        status: created.status,
        trades_created: created.trades_created,
        events: {},
        events_persisted: 0,
        events_expected: created.events_queued,
      };
      setSimulationRun(initial);
      localStorage.setItem("settlesense-last-simulation", JSON.stringify(initial));
      void pollSimulation(created.simulation_id);
    } catch (error) {
      showToast(error instanceof Error ? error.message : "Could not start simulation", "error");
    } finally {
      setSimulationBusy(false);
    }
  };

  const pollSimulation = async (id: string) => {
    for (let attempt = 0; attempt < 20; attempt += 1) {
      await new Promise((resolve) => window.setTimeout(resolve, 1800));
      try {
        const progress = await api<SimulationProgress>(`/simulations/${id}`);
        setSimulationRun(progress);
        localStorage.setItem("settlesense-last-simulation", JSON.stringify(progress));
        await loadData(true);
        if (["completed", "attention"].includes(progress.status)) return;
      } catch {
        return;
      }
    }
  };

  const createRiskPrediction = async (stage: string) => {
    if (!selectedTrade) return;
    setRiskBusy(true);
    try {
      const prediction = await api<RiskPrediction>(
        `/trades/${selectedTrade.id}/risk-predictions?stage=${stage}`,
        { method: "POST" },
      );
      setRiskPredictions((current) => [prediction, ...current]);
      showToast("Risk prediction saved with its explanation");
    } catch (error) {
      showToast(error instanceof Error ? error.message : "Risk model unavailable", "error");
    } finally {
      setRiskBusy(false);
    }
  };

  const updateException = async (action: "reviewed" | "resolved" | "reopened") => {
    if (!selectedException) return;
    setExceptionBusy(true);
    try {
      await api(`/exceptions/${selectedException.id}/investigations`, {
        method: "POST",
        body: JSON.stringify({ action, note: exceptionNote || null, actor: "analyst" }),
      });
      const detail = await api<ExceptionDetail>(`/exceptions/${selectedException.id}`);
      setSelectedException(detail);
      setExceptions((current) =>
        current.map((row) => (row.id === detail.id ? { ...row, status: detail.status } : row)),
      );
      setExceptionNote("");
      showToast(`Exception marked ${detail.status}`);
    } catch (error) {
      showToast(error instanceof Error ? error.message : "Could not update exception", "error");
    } finally {
      setExceptionBusy(false);
    }
  };

  const signIn = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    saveAccessToken(tokenInput.trim());
    setAuthError("");
    try {
      await api<Trade[]>("/trades?limit=1");
      setAuthorized(true);
      setTokenInput("");
    } catch (error) {
      saveAccessToken("");
      setAuthError(error instanceof Error ? error.message : "Access key was not accepted");
    }
  };

  const signOut = () => {
    saveAccessToken("");
    setAuthorized(false);
    setTrades([]);
    setExceptions([]);
    setAuthError("");
  };

  const filteredTrades = useMemo(() => {
    const query = search.toLowerCase().trim();
    return trades.filter((trade) => {
      const matchesStatus = statusFilter === "all" || trade.status === statusFilter;
      const matchesQuery =
        !query ||
        [trade.counterparty_name, trade.instrument_type, trade.id, trade.currency]
          .join(" ")
          .toLowerCase()
          .includes(query);
      return matchesStatus && matchesQuery;
    });
  }, [search, statusFilter, trades]);

  const openExceptions = exceptions.filter((item) => item.status === "open").length;
  const settledTrades = trades.filter((trade) => trade.status === "settled").length;
  const usdTrades = trades.filter((trade) => trade.currency === "USD");
  const totalValue = usdTrades.reduce((sum, trade) => sum + Number(trade.trade_value), 0);
  const statusData = useMemo(() => {
    const counts = new Map<string, number>();
    trades.forEach((trade) => counts.set(trade.status, (counts.get(trade.status) ?? 0) + 1));
    return [...counts.entries()].map(([name, value]) => ({ name: titleCase(name), value, key: name }));
  }, [trades]);
  const categoryData = useMemo(() => {
    const counts = new Map<string, number>();
    exceptions.forEach((item) => counts.set(item.category, (counts.get(item.category) ?? 0) + 1));
    return [...counts.entries()].map(([name, value]) => ({ name: titleCase(name), value }));
  }, [exceptions]);

  if (authLoading) return <Splash message="Connecting to your workspace" />;
  if (authError && !authorized && health?.authentication_required) {
    return (
      <main className="auth-shell">
        <section className="auth-card">
          <Brand compact />
          <div className="auth-icon"><LockKeyhole size={22} /></div>
          <p className="eyebrow">Private analyst workspace</p>
          <h1>Welcome back.</h1>
          <p className="auth-copy">Enter the access key configured for this SettleSense backend.</p>
          <form onSubmit={signIn} className="auth-form">
            <label htmlFor="access-token">Access key</label>
            <input
              id="access-token"
              type="password"
              autoComplete="current-password"
              value={tokenInput}
              onChange={(event) => setTokenInput(event.target.value)}
              placeholder="Enter access key"
              required
              autoFocus
            />
            {authError && <p className="form-error">{authError}</p>}
            <button className="button button-primary button-wide" type="submit">Unlock workspace <ChevronRight size={16} /></button>
          </form>
          <p className="auth-footnote"><ShieldCheck size={14} /> Access keys stay in this browser session.</p>
        </section>
        <div className="auth-watermark">SIMULATION ONLY · NO REAL TRADES OR PAYMENTS</div>
      </main>
    );
  }
  if (!authorized) {
    return (
      <Splash
        message={authError || "The API is unavailable. Start the backend, then retry."}
        action={<button className="button button-secondary" onClick={() => window.location.reload()}><RefreshCw size={15} /> Retry connection</button>}
      />
    );
  }

  return (
    <div className="app-shell">
      <aside className={`sidebar ${mobileNavOpen ? "sidebar-open" : ""}`}>
        <div className="sidebar-top">
          <Brand />
          <button className="icon-button mobile-close" aria-label="Close navigation" onClick={() => setMobileNavOpen(false)}><X size={19} /></button>
        </div>
        <div className="workspace-switcher">
          <span className="workspace-mark">S</span>
          <span className="workspace-name"><strong>SettleSense</strong><small>Operations workspace</small></span>
          <ChevronDown size={15} className="muted-icon" />
        </div>
        <div className="nav-caption">WORKSPACE</div>
        <nav className="primary-nav" aria-label="Main navigation">
          {navItems.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              className={`nav-link ${view === id ? "nav-link-active" : ""}`}
              onClick={() => { setView(id); setMobileNavOpen(false); }}
            >
              <Icon size={18} strokeWidth={1.8} />
              <span>{label}</span>
              {id === "exceptions" && openExceptions > 0 && <span className="nav-count">{openExceptions}</span>}
            </button>
          ))}
        </nav>
        <div className="nav-caption tools-caption">TOOLS</div>
        <button className="nav-link nav-link-muted" onClick={() => setShowSimulation(true)}>
          <Sparkles size={18} strokeWidth={1.8} /><span>Simulation lab</span><span className="beta-label">NEW</span>
        </button>
        <div className="sidebar-spacer" />
        <div className="sidebar-health">
          <div className="health-title"><span className="health-dot" /> System status <span className="health-live">LIVE</span></div>
          <div className="health-row"><Database size={14} /> Database <span className="health-value">{health?.database ?? "—"}</span></div>
          <div className="health-row"><Activity size={14} /> Worker <span className={`health-value ${health?.worker === "healthy" ? "health-good" : ""}`}>{health?.worker ?? "—"}</span></div>
          {health?.authentication_required && <div className="health-row"><LockKeyhole size={14} /> Access protection <span className="health-value health-good">on</span></div>}
        </div>
        <button className="profile-button" onClick={signOut} disabled={!health?.authentication_required} title={health?.authentication_required ? "Sign out" : "Access key protection is disabled for local development"}>
          <span className="avatar">SA</span>
          <span className="profile-copy"><strong>Settlement analyst</strong><small>Local workspace</small></span>
          {health?.authentication_required ? <LogOut size={16} className="profile-out" /> : <MoreHorizontal size={18} className="profile-out" />}
        </button>
      </aside>

      <main className="main-area">
        <header className="topbar">
          <button className="icon-button mobile-menu" aria-label="Open navigation" onClick={() => setMobileNavOpen(true)}><Menu size={20} /></button>
          <div className="breadcrumb"><span>Workspace</span><ChevronRight size={14} /><strong>{view === "overview" ? "Overview" : view === "trades" ? "Trade book" : "Exceptions"}</strong></div>
          <div className="topbar-actions">
            <span className="topbar-date"><Clock3 size={14} /> {new Intl.DateTimeFormat("en-US", { weekday: "short", month: "short", day: "numeric" }).format(new Date())}</span>
            <button className="icon-button topbar-refresh" aria-label="Refresh data" onClick={() => void loadData()} disabled={dataLoading}><RefreshCw size={16} className={dataLoading ? "spin" : ""} /></button>
            <button className="icon-button notification-button" aria-label={`${openExceptions} open exceptions`} onClick={() => setView("exceptions")}><Bell size={17} />{openExceptions > 0 && <span className="notification-dot" />}</button>
            <span className="topbar-avatar">SA</span>
          </div>
        </header>

        <div className="page-content">
          <div className="sim-banner"><span><ShieldCheck size={15} /> SIMULATION ENVIRONMENT</span><i /> Synthetic records only. No real trades or payments are processed.</div>
          {dataError && <div className="inline-alert"><CircleAlert size={16} /> {dataError}<button onClick={() => void loadData()}><RefreshCw size={14} /> Retry</button></div>}

          {view === "overview" && (
            <Overview
              trades={trades}
              exceptions={exceptions}
              totalValue={totalValue}
              usdTradeCount={usdTrades.length}
              settledTrades={settledTrades}
              openExceptions={openExceptions}
              statusData={statusData}
              categoryData={categoryData}
              simulationRun={simulationRun}
              lastUpdated={lastUpdated}
              onCreate={() => setShowSimulation(true)}
              onTrade={openTrade}
              onException={openException}
              onViewTrades={() => setView("trades")}
              onViewExceptions={() => setView("exceptions")}
            />
          )}
          {view === "trades" && (
            <TradeBook
              trades={filteredTrades}
              total={trades.length}
              search={search}
              setSearch={setSearch}
              statusFilter={statusFilter}
              setStatusFilter={setStatusFilter}
              onTrade={openTrade}
              onCreate={() => setShowSimulation(true)}
            />
          )}
          {view === "exceptions" && (
            <ExceptionQueue
              exceptions={exceptions}
              onOpen={openException}
              onTrade={(tradeId) => {
                const trade = trades.find((item) => item.id === tradeId);
                if (trade) void openTrade(trade);
              }}
            />
          )}
          <footer className="page-footer"><span>SettleSense <b>·</b> Synthetic decision-support demonstration</span><span>{lastUpdated ? `Last synced ${lastUpdated.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}` : "Waiting for data"}</span></footer>
        </div>
      </main>

      {showSimulation && <SimulationModal onClose={() => setShowSimulation(false)} onSubmit={submitSimulation} busy={simulationBusy} />}
      {selectedTrade && (
        <TradeDrawer
          trade={selectedTrade}
          events={tradeEvents}
          predictions={riskPredictions}
          loading={tradeDetailLoading}
          riskBusy={riskBusy}
          onPredict={createRiskPrediction}
          onClose={() => setSelectedTrade(null)}
        />
      )}
      {selectedException && (
        <ExceptionDrawer
          exception={selectedException}
          note={exceptionNote}
          setNote={setExceptionNote}
          busy={exceptionBusy}
          onAction={updateException}
          onTrade={() => {
            const trade = trades.find((item) => item.id === selectedException.trade_id);
            if (trade) void openTrade(trade);
          }}
          onClose={() => setSelectedException(null)}
        />
      )}
      {toast && <div className={`toast toast-${toast.tone}`} role="status">{toast.tone === "success" ? <Check size={17} /> : <CircleAlert size={17} />}{toast.message}<button aria-label="Dismiss" onClick={() => setToast(null)}><X size={15} /></button></div>}
      {mobileNavOpen && <button className="mobile-scrim" aria-label="Close navigation" onClick={() => setMobileNavOpen(false)} />}
    </div>
  );
}

function Brand({ compact = false }: { compact?: boolean }) {
  return <div className={`brand ${compact ? "brand-compact" : ""}`}><span className="brand-symbol"><span /><span /><span /></span><span>settle<span className="brand-light">sense</span></span></div>;
}

function Splash({ message, action }: { message: string; action?: ReactNode }) {
  return <main className="splash"><Brand compact /><div className="splash-spinner" /><p>{message}</p>{action}</main>;
}

function Overview(props: {
  trades: Trade[];
  exceptions: ExceptionRecord[];
  totalValue: number;
  usdTradeCount: number;
  settledTrades: number;
  openExceptions: number;
  statusData: { name: string; value: number; key: string }[];
  categoryData: { name: string; value: number }[];
  simulationRun: SimulationProgress | null;
  lastUpdated: Date | null;
  onCreate: () => void;
  onTrade: (trade: Trade) => void;
  onException: (exception: ExceptionRecord) => void;
  onViewTrades: () => void;
  onViewExceptions: () => void;
}) {
  const { trades, exceptions, totalValue, usdTradeCount, settledTrades, openExceptions, statusData, categoryData } = props;
  const openRate = trades.length ? Math.round((openExceptions / trades.length) * 100) : 0;
  return (
    <>
      <div className="page-heading">
        <div><p className="eyebrow">OPERATIONS CENTER <span className="heading-period">/ TODAY</span></p><h1>Good day, Sanika <span className="heading-wave">✳</span></h1><p className="heading-subtitle">Here’s what’s happening across your settlement workflow.</p></div>
        <button className="button button-primary" onClick={props.onCreate}><Plus size={17} /> Run a simulation</button>
      </div>

      <section className="metric-grid" aria-label="Settlement summary">
        <MetricCard label="Trades monitored" value={trades.length.toLocaleString()} detail={`${settledTrades} settled`} icon={Activity} iconTone="teal" trend="Live book" />
        <MetricCard label="Open exceptions" value={openExceptions.toString()} detail={openExceptions ? `${openRate}% of current book` : "All clear for now"} icon={CircleAlert} iconTone="amber" trend={openExceptions ? "Needs review" : "Healthy"} />
        <MetricCard label="USD trade notional" value={formatMoney(totalValue)} detail={`${usdTradeCount} USD-denominated trades`} icon={Gauge} iconTone="blue" trend="Synthetic USD" />
        <MetricCard label="Settlement rate" value={`${trades.length ? Math.round((settledTrades / trades.length) * 100) : 0}%`} detail="Settled / loaded trades" icon={ShieldCheck} iconTone="green" trend="Current sample" />
      </section>

      <div className="dashboard-grid">
        <section className="panel chart-panel">
          <div className="panel-header"><div><h2>Settlement activity</h2><p>Current trade lifecycle distribution</p></div><button className="subtle-button" onClick={props.onViewTrades}>View trade book <ArrowUpRight size={14} /></button></div>
          {statusData.length ? (
            <div className="chart-wrap"><ResponsiveContainer width="100%" height="100%"><BarChart data={statusData} margin={{ top: 12, right: 8, left: -22, bottom: 0 }} barSize={34}>
              <CartesianGrid stroke="#edf0ed" vertical={false} />
              <XAxis dataKey="name" axisLine={false} tickLine={false} tick={{ fill: "#87918f", fontSize: 11 }} dy={10} />
              <YAxis allowDecimals={false} axisLine={false} tickLine={false} tick={{ fill: "#9aa4a0", fontSize: 11 }} />
              <Tooltip cursor={{ fill: "#f5f7f4" }} contentStyle={{ border: "1px solid #e8ece8", borderRadius: 10, boxShadow: "0 8px 24px #1b302015" }} />
              <Bar dataKey="value" name="Trades" radius={[6, 6, 0, 0]}>{statusData.map((row) => <Cell key={row.key} fill={statusColors[row.key] ?? "#71839a"} />)}</Bar>
            </BarChart></ResponsiveContainer></div>
          ) : <EmptyChart onCreate={props.onCreate} />}
          <div className="chart-legend">{statusData.slice(0, 4).map((item) => <span key={item.key}><i style={{ background: statusColors[item.key] ?? "#71839a" }} />{item.name}<b>{item.value}</b></span>)}</div>
        </section>

        <section className="panel exceptions-chart-panel">
          <div className="panel-header"><div><h2>Exception mix</h2><p>By synthetic category</p></div><button className="icon-button small-icon" aria-label="Exception information" title="Synthetic exception categories"><HelpCircle size={16} /></button></div>
          {categoryData.length ? (
            <div className="donut-area">
              <div className="donut-chart"><ResponsiveContainer width="100%" height="100%"><PieChart><Pie data={categoryData} dataKey="value" nameKey="name" innerRadius={56} outerRadius={76} paddingAngle={3} stroke="none">{categoryData.map((item, index) => <Cell key={item.name} fill={["#e5a04f", "#5a9b89", "#8e83b9", "#d27362"][index % 4]} />)}</Pie><Tooltip /></PieChart></ResponsiveContainer></div>
              <div className="donut-center"><strong>{exceptions.length}</strong><span>total</span></div>
            </div>
          ) : (
            <div className="empty-donut"><span className="empty-donut-icon"><Check size={18} /></span><strong>No exceptions yet</strong><span>New issues will show here.</span></div>
          )}
          <div className="category-list">{categoryData.length ? categoryData.slice(0, 4).map((item, index) => <div className="category-item" key={item.name}><span><i style={{ background: ["#e5a04f", "#5a9b89", "#8e83b9", "#d27362"][index % 4] }} />{item.name}</span><strong>{item.value}</strong></div>) : <div className="category-item"><span>Queue status</span><strong>Clear</strong></div>}</div>
          <button className="link-button exception-link" onClick={props.onViewExceptions}>Open exception queue <ChevronRight size={15} /></button>
        </section>
      </div>

      {props.simulationRun && <section className={`run-status run-${props.simulationRun.status}`}><span className="run-status-icon"><Sparkles size={17} /></span><div className="run-status-copy"><strong>Latest simulation <span className="mono">{props.simulationRun.simulation_id.slice(0, 8)}</span></strong><span>{props.simulationRun.trades_created} trades · seed {props.simulationRun.seed} · {props.simulationRun.events_persisted}/{props.simulationRun.events_expected} events persisted</span></div><span className="status-pill"><i />{titleCase(props.simulationRun.status)}</span></section>}

      <section className="panel table-panel overview-table-panel">
        <div className="panel-header"><div><h2>Recent trades</h2><p>Latest activity in the synthetic book</p></div><button className="subtle-button" onClick={props.onViewTrades}>See all trades <ArrowUpRight size={14} /></button></div>
        <TradeTable trades={[...trades].slice(0, 6)} onTrade={props.onTrade} compact />
      </section>

      <section className="panel recent-exceptions-panel">
        <div className="panel-header"><div><h2>Needs your attention</h2><p>Open items in the exception queue</p></div><button className="subtle-button" onClick={props.onViewExceptions}>View queue <ArrowUpRight size={14} /></button></div>
        {exceptions.filter((item) => item.status === "open").slice(0, 3).length ? exceptions.filter((item) => item.status === "open").slice(0, 3).map((item) => <button className="attention-row" key={item.id} onClick={() => props.onException(item)}><span className="attention-icon"><CircleAlert size={16} /></span><span className="attention-copy"><strong>{titleCase(item.category)}</strong><small>{item.description}</small></span><span className="attention-time">{formatDate(item.created_at, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}</span><ChevronRight size={16} /></button>) : <div className="queue-clear"><span><Check size={16} /></span><div><strong>Nothing needs your attention</strong><small>Open exceptions will appear here as the worker processes events.</small></div></div>}
      </section>
    </>
  );
}

function MetricCard({ label, value, detail, icon: Icon, iconTone, trend }: { label: string; value: string; detail: string; icon: typeof Activity; iconTone: string; trend: string }) {
  return <article className="metric-card"><div className={`metric-icon metric-${iconTone}`}><Icon size={18} strokeWidth={1.8} /></div><span className="metric-label">{label}</span><div className="metric-value">{value}</div><div className="metric-bottom"><span>{detail}</span><i className="metric-divider" /><span className="metric-trend">{trend}</span></div></article>;
}

function EmptyChart({ onCreate }: { onCreate: () => void }) {
  return <div className="chart-empty"><div className="chart-empty-mark"><Activity size={22} /></div><strong>Your activity will appear here</strong><span>Create a synthetic simulation to populate the dashboard.</span><button className="text-button" onClick={onCreate}>Create first simulation <ArrowUpRight size={14} /></button></div>;
}

function TradeBook({ trades, total, search, setSearch, statusFilter, setStatusFilter, onTrade, onCreate }: { trades: Trade[]; total: number; search: string; setSearch: (value: string) => void; statusFilter: string; setStatusFilter: (value: string) => void; onTrade: (trade: Trade) => void; onCreate: () => void }) {
  const statuses = [...new Set(trades.map((trade) => trade.status))];
  return <>
    <div className="page-heading subpage-heading"><div><p className="eyebrow">SETTLEMENT OPERATIONS</p><h1>Trade book</h1><p className="heading-subtitle">Review terms, lifecycle status, and risk signals for simulated trades.</p></div><button className="button button-primary" onClick={onCreate}><Plus size={17} /> Run a simulation</button></div>
    <div className="inline-summary"><div className="summary-icon"><FileClock size={18} /></div><div><strong>{total} trades in the current view</strong><span>Records are synthetic and refreshed automatically.</span></div><span className="summary-sync"><i /> Live sync</span></div>
    <section className="panel table-panel full-table-panel">
      <div className="table-toolbar"><div className="table-heading"><h2>All trades</h2><span className="count-badge">{trades.length}</span></div><div className="table-filters"><label className="search-field"><Search size={16} /><input aria-label="Search trades" placeholder="Search counterparty, ID…" value={search} onChange={(event) => setSearch(event.target.value)} />{search && <button aria-label="Clear search" onClick={() => setSearch("")}><X size={14} /></button>}</label><label className="select-filter"><Filter size={15} /><select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}><option value="all">All statuses</option>{statuses.map((status) => <option key={status} value={status}>{titleCase(status)}</option>)}</select><ChevronDown size={14} /></label><button className="icon-button filter-button" aria-label="More filters" title="Additional filters are coming soon"><SlidersHorizontal size={16} /></button></div></div>
      <TradeTable trades={trades} onTrade={onTrade} />
      <div className="table-pagination"><span>Showing <strong>{trades.length ? 1 : 0}–{trades.length}</strong> of <strong>{trades.length}</strong> loaded records <em>(API page limit: 200)</em></span><div><button className="page-step" disabled><ChevronLeft size={15} /></button><span className="page-current">1</span><button className="page-step" disabled><ChevronRight size={15} /></button></div></div>
    </section>
  </>;
}

function TradeTable({ trades, onTrade, compact = false }: { trades: Trade[]; onTrade: (trade: Trade) => void; compact?: boolean }) {
  if (!trades.length) return <div className={`table-empty ${compact ? "compact-empty" : ""}`}><span className="empty-mark"><Command size={19} /></span><strong>No trades to show</strong><span>Run a simulation to create synthetic trade records.</span></div>;
  return <div className="table-scroll"><table className="trade-table"><thead><tr><th>TRADE / COUNTERPARTY</th><th>INSTRUMENT</th><th>SIDE</th><th>TRADE VALUE</th><th>SETTLEMENT DATE</th><th>STATUS</th><th></th></tr></thead><tbody>{trades.map((trade) => <tr key={trade.id} onClick={() => onTrade(trade)} tabIndex={0} onKeyDown={(event) => { if (event.key === "Enter") onTrade(trade); }}><td><div className="trade-identity"><span className="instrument-avatar">{trade.instrument_type.slice(0, 2).toUpperCase()}</span><span><strong>{trade.counterparty_name}</strong><small className="mono">{trade.id.slice(0, 8)}…</small></span></div></td><td><span className="instrument-name">{titleCase(trade.instrument_type)}</span></td><td><span className={`side-pill side-${trade.side.toLowerCase()}`}>{trade.side.toLowerCase() === "buy" ? <ArrowDownLeft size={12} /> : <ArrowUpRight size={12} />}{titleCase(trade.side)}</span></td><td className="amount-cell">{formatMoney(trade.trade_value, trade.currency)}</td><td>{formatDate(trade.expected_settlement_date)}</td><td><StatusPill status={trade.status} /></td><td><button className="row-arrow" aria-label={`Open trade ${trade.id}`} onClick={(event) => { event.stopPropagation(); onTrade(trade); }}><ChevronRight size={16} /></button></td></tr>)}</tbody></table></div>;
}

function StatusPill({ status }: { status: string }) {
  return <span className={`status-pill status-${status}`}><i />{titleCase(status)}</span>;
}

function ExceptionQueue({ exceptions, onOpen, onTrade }: { exceptions: ExceptionRecord[]; onOpen: (exception: ExceptionRecord) => void; onTrade: (id: string) => void }) {
  const [filter, setFilter] = useState("open");
  const rows = exceptions.filter((item) => filter === "all" || item.status === filter);
  return <>
    <div className="page-heading subpage-heading"><div><p className="eyebrow">OPERATIONS WORKFLOW</p><h1>Exception queue</h1><p className="heading-subtitle">Investigate synthetic settlement issues and record your decisions.</p></div><div className="queue-heading-count"><strong>{exceptions.filter((item) => item.status === "open").length}</strong><span>open items</span></div></div>
    <div className="queue-intro"><span className="queue-intro-icon"><CircleAlert size={18} /></span><div><strong>Review each item against its evidence</strong><p>Record a review or resolution in the audit history. Changes are persisted to the local database.</p></div><span className="synthetic-tag">SYNTHETIC</span></div>
    <div className="queue-filter-row"><div className="filter-tabs">{["open", "reviewed", "resolved", "all"].map((value) => <button key={value} className={filter === value ? "filter-tab active" : "filter-tab"} onClick={() => setFilter(value)}>{titleCase(value)}<span>{value === "all" ? exceptions.length : exceptions.filter((item) => item.status === value).length}</span></button>)}</div><div className="queue-sort"><SlidersHorizontal size={15} /> Most recent <ChevronDown size={14} /></div></div>
    <section className="exception-list">{rows.length ? rows.map((exception) => <article className="exception-card" key={exception.id}>
      <button className="exception-main" onClick={() => onOpen(exception)}><span className={`exception-type-icon exception-type-${exception.category}`}><CircleAlert size={18} /></span><span className="exception-main-copy"><span className="exception-card-top"><strong>{titleCase(exception.category)}</strong><StatusPill status={exception.status} /></span><span className="exception-description">{exception.description}</span><span className="exception-metadata"><span><Clock3 size={13} />{formatDate(exception.created_at, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}</span><span className="mono">Trade {exception.trade_id.slice(0, 8)}…</span></span></span><ChevronRight size={17} className="exception-chevron" /></button>
      <button className="exception-trade-link" onClick={() => onTrade(exception.trade_id)}>View trade <ArrowUpRight size={13} /></button>
    </article>) : <div className="table-empty exception-empty"><span className="empty-mark"><Check size={19} /></span><strong>{filter === "open" ? "No open exceptions" : "No exceptions in this view"}</strong><span>{filter === "open" ? "You’re caught up. New issues appear when events are processed." : "Try another status filter or run a simulation."}</span></div>}</section>
  </>;
}

function SimulationModal({ onClose, onSubmit, busy }: { onClose: () => void; onSubmit: (event: FormEvent<HTMLFormElement>) => void; busy: boolean }) {
  return <div className="modal-scrim" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}><section className="simulation-modal" role="dialog" aria-modal="true" aria-labelledby="simulation-title"><div className="modal-top"><span className="modal-symbol"><Sparkles size={19} /></span><button className="icon-button" aria-label="Close" onClick={onClose}><X size={18} /></button></div><p className="eyebrow">SIMULATION LAB</p><h2 id="simulation-title">Create a new run</h2><p className="modal-copy">Generate reproducible synthetic trades and lifecycle events. No real records are touched.</p><form onSubmit={onSubmit} className="simulation-form"><label>Number of trades<span className="field-help">Between 1 and 1,000 synthetic trades</span><input name="count" type="number" min="1" max="1000" defaultValue="25" required /></label><div className="form-pair"><label>Random seed<span className="field-help">Reuse a seed to reproduce trade terms</span><input name="seed" type="number" min="0" defaultValue="42" required /></label><label>As-of date<span className="field-help">Optional simulation anchor</span><input name="as_of_date" type="date" /></label></div><div className="simulation-callout"><ShieldCheck size={16} /><span>Scenario mix includes successful settlement and common operational exceptions.</span></div><div className="modal-actions"><button className="button button-secondary" type="button" onClick={onClose}>Cancel</button><button className="button button-primary" type="submit" disabled={busy}>{busy ? <span className="button-spinner" /> : <Plus size={16} />}{busy ? "Creating…" : "Create simulation"}</button></div></form></section></div>;
}

function TradeDrawer({ trade, events, predictions, loading, riskBusy, onPredict, onClose }: { trade: Trade; events: SettlementEvent[]; predictions: RiskPrediction[]; loading: boolean; riskBusy: boolean; onPredict: (stage: string) => void; onClose: () => void }) {
  const latestPrediction = predictions[0];
  return <div className="drawer-scrim" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}><aside className="detail-drawer" role="dialog" aria-modal="true" aria-labelledby="trade-drawer-title"><div className="drawer-header"><div><p className="eyebrow">TRADE DETAILS</p><span className="mono drawer-id">{trade.id}</span></div><button className="icon-button" aria-label="Close trade details" onClick={onClose}><X size={19} /></button></div><div className="drawer-content"><div className="drawer-title-row"><span className="instrument-avatar instrument-avatar-large">{trade.instrument_type.slice(0, 2).toUpperCase()}</span><div><h2 id="trade-drawer-title">{trade.counterparty_name}</h2><p>{titleCase(trade.instrument_type)} · {trade.currency}</p></div></div><div className="drawer-status-row"><StatusPill status={trade.status} /><span>Executed {formatDate(trade.executed_at)}</span></div>
    <div className="detail-section"><h3>Trade terms</h3><div className="detail-grid"><DetailValue label="Trade value" value={formatMoney(trade.trade_value, trade.currency)} /><DetailValue label="Side" value={titleCase(trade.side)} /><DetailValue label="Quantity" value={Number(trade.quantity).toLocaleString()} /><DetailValue label="Settlement date" value={formatDate(trade.expected_settlement_date)} /><DetailValue label="Cash available" value={formatMoney(trade.cash_available, trade.currency)} /><DetailValue label="Securities available" value={Number(trade.securities_available).toLocaleString()} /></div></div>
    <div className="detail-section"><div className="section-title-row"><h3>Risk assessment</h3><span className="synthetic-tag">MODEL</span></div>{latestPrediction ? <div className="risk-result"><div className="risk-result-top"><div><span className="risk-label">Predicted settlement risk</span><strong>{Math.round(latestPrediction.probability * 100)}<small>%</small></strong></div><span className={`risk-category risk-${latestPrediction.risk_category}`}>{titleCase(latestPrediction.risk_category)} risk</span></div><div className="risk-bar"><i style={{ width: `${Math.min(100, latestPrediction.probability * 100)}%` }} /></div><span className="risk-version">{titleCase(latestPrediction.prediction_stage)} · {latestPrediction.model_version}</span>{latestPrediction.explanation.shap_factors?.length ? <div className="shap-list"><strong>Top explanation factors</strong>{latestPrediction.explanation.shap_factors.slice(0, 4).map((factor) => <div key={factor.feature}><span>{titleCase(factor.feature.replace("numeric__", "").replace("categorical__", ""))}</span><b className={factor.contribution >= 0 ? "factor-positive" : "factor-negative"}>{factor.contribution >= 0 ? "+" : ""}{factor.contribution.toFixed(3)}</b></div>)}</div> : null}</div> : <div className="risk-empty"><span><Sparkles size={17} /></span><strong>No saved risk score</strong><small>Generate a point-in-time estimate using the locally trained synthetic model.</small></div>}<div className="risk-actions"><label htmlFor="risk-stage">Prediction stage</label><select id="risk-stage" defaultValue="pre_settlement"><option value="confirmation">Confirmation</option><option value="instructions">Instructions</option><option value="pre_settlement">Pre-settlement</option></select><button className="button button-secondary button-wide" disabled={riskBusy} onClick={(event) => { const stage = (event.currentTarget.parentElement?.querySelector("select") as HTMLSelectElement)?.value ?? "pre_settlement"; onPredict(stage); }}>{riskBusy ? <span className="button-spinner" /> : <Sparkles size={15} />}{riskBusy ? "Scoring…" : "Generate risk estimate"}</button><small>Scores use synthetic-only training data and are not real-world risk assessments.</small></div></div>
    <div className="detail-section"><div className="section-title-row"><h3>Event timeline</h3><span className="count-badge">{events.length}</span></div>{loading ? <div className="loading-row"><span className="button-spinner" /> Loading events…</div> : events.length ? <div className="timeline">{events.map((item) => <div className="timeline-item" key={item.event_id}><span className="timeline-dot" /><div><strong>{titleCase(item.event_type)}</strong><small>{formatDate(item.occurred_at, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}</small>{typeof item.payload.description === "string" && <p>{item.payload.description}</p>}</div></div>)}</div> : <div className="empty-small">No persisted lifecycle events yet. Check that the worker is running.</div>}</div>
    </div></aside></div>;
}

function DetailValue({ label, value }: { label: string; value: string }) {
  return <div className="detail-value"><span>{label}</span><strong>{value}</strong></div>;
}

function ExceptionDrawer({ exception, note, setNote, busy, onAction, onTrade, onClose }: { exception: ExceptionDetail; note: string; setNote: (note: string) => void; busy: boolean; onAction: (action: "reviewed" | "resolved" | "reopened") => void; onTrade: () => void; onClose: () => void }) {
  return <div className="drawer-scrim" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}><aside className="detail-drawer exception-drawer" role="dialog" aria-modal="true" aria-labelledby="exception-drawer-title"><div className="drawer-header"><div><p className="eyebrow">EXCEPTION REVIEW</p><span className="mono drawer-id">{exception.id}</span></div><button className="icon-button" aria-label="Close exception details" onClick={onClose}><X size={19} /></button></div><div className="drawer-content"><div className="exception-drawer-title"><span className={`exception-type-icon exception-type-${exception.category}`}><CircleAlert size={19} /></span><div><span className="eyebrow">{titleCase(exception.category)}</span><h2 id="exception-drawer-title">{exception.description}</h2></div></div><div className="drawer-status-row"><StatusPill status={exception.status} /><span>Opened {formatDate(exception.created_at)}</span></div>
    <div className="detail-section"><div className="section-title-row"><h3>Evidence</h3><span className="synthetic-tag">SYNTHETIC</span></div><div className="evidence-list">{Object.entries(exception.evidence).length ? Object.entries(exception.evidence).map(([key, value]) => <div key={key}><span>{titleCase(key)}</span><strong>{typeof value === "object" ? JSON.stringify(value) : String(value)}</strong></div>) : <p>No structured evidence attached to this exception.</p>}</div><button className="subtle-button evidence-trade" onClick={onTrade}>Open linked trade <ArrowUpRight size={14} /></button></div>
    <div className="detail-section"><h3>Investigation history</h3>{exception.investigations.length ? <div className="timeline">{exception.investigations.map((item, index) => <div className="timeline-item" key={`${item.created_at}-${index}`}><span className="timeline-dot timeline-dot-green" /><div><strong>{titleCase(item.action)} <small>by {item.actor}</small></strong><small>{formatDate(item.created_at, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}</small>{item.note && <p>{item.note}</p>}</div></div>)}</div> : <div className="empty-small">No analyst actions have been recorded.</div>}</div>
    <div className="detail-section investigation-form"><h3>Add an investigation note</h3><textarea value={note} onChange={(event) => setNote(event.target.value)} maxLength={2000} placeholder="Document what you checked or what needs follow-up…" /><div className="note-count">{note.length}/2,000</div><div className="investigation-actions">{exception.status === "open" ? <><button className="button button-secondary" disabled={busy} onClick={() => onAction("reviewed")}>{busy ? "Saving…" : "Mark reviewed"}</button><button className="button button-primary" disabled={busy} onClick={() => onAction("resolved")}><Check size={15} />Resolve</button></> : exception.status === "resolved" ? <button className="button button-secondary" disabled={busy} onClick={() => onAction("reopened")}>Reopen exception</button> : <><button className="button button-secondary" disabled={busy} onClick={() => onAction("reopened")}>Reopen</button><button className="button button-primary" disabled={busy} onClick={() => onAction("resolved")}><Check size={15} />Resolve</button></>}</div></div>
    </div></aside></div>;
}

export default App;
