import { Activity, AlertTriangle, Check, CircleAlert, Database, Network, RefreshCw, Server } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "./api";
import type {
  CounterpartyRelationship,
  CounterpartySummary,
  ExceptionRecord,
  MonitoringSummary,
  Trade,
} from "./api";

type CounterpartyProps = {
  initialId: string | null;
  counterparties: CounterpartySummary[];
  exceptions: ExceptionRecord[];
  onTrade: (trade: Trade) => void;
  onException: (exception: ExceptionRecord) => void;
};

const titleCase = (value: string) =>
  value.replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());

export function CounterpartyPage({ initialId, counterparties, exceptions, onTrade, onException }: CounterpartyProps) {
  const [selectedId, setSelectedId] = useState(initialId ?? "");
  const [trades, setTrades] = useState<Trade[]>([]);
  const [relationships, setRelationships] = useState<CounterpartyRelationship[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const selected = counterparties.find((counterparty) => counterparty.id === selectedId);

  useEffect(() => {
    if (initialId) setSelectedId(initialId);
  }, [initialId]);

  useEffect(() => {
    if (!selectedId) return;
    let active = true;
    setLoading(true);
    setError("");
    void Promise.all([
      api<Trade[]>(`/counterparties/${selectedId}/trades?limit=50`),
      api<{ relationships: CounterpartyRelationship[] }>(`/counterparties/${selectedId}/relationships`),
    ])
      .then(([tradeRows, network]) => {
        if (!active) return;
        setTrades(tradeRows);
        setRelationships(network.relationships);
      })
      .catch((reason: unknown) => {
        if (active) setError(reason instanceof Error ? reason.message : "Could not load counterparty details");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [selectedId]);

  const relatedTradeIds = new Set(trades.map((trade) => trade.id));
  const relatedExceptions = exceptions.filter((exception) => relatedTradeIds.has(exception.trade_id));
  const failureCount = selected ? selected.failed_count : 0;

  return (
    <>
      <div className="page-heading subpage-heading">
        <div><p className="eyebrow">SYNTHETIC RELATIONSHIPS</p><h1>Counterparty intelligence</h1><p className="heading-subtitle">Settlement history and shared synthetic trading attributes.</p></div>
      </div>
      <div className="inline-alert insight-note"><Network size={16} /> Shared instruments and currencies show simulated overlap only; they do not imply a real financial exposure.</div>
      {error && <div className="inline-alert"><CircleAlert size={16} /> {error}</div>}
      <div className="counterparty-layout">
        <section className="panel counterparty-list-panel">
          <div className="panel-header"><div><h2>Counterparties</h2><p>{counterparties.length} synthetic entities</p></div></div>
          {counterparties.length ? counterparties.map((counterparty) => (
            <button key={counterparty.id} className={`counterparty-option ${selectedId === counterparty.id ? "counterparty-option-active" : ""}`} onClick={() => setSelectedId(counterparty.id)}>
              <span className="counterparty-avatar">{counterparty.name.slice(0, 1)}</span>
              <span className="counterparty-option-copy"><strong>{counterparty.name}</strong><small>{counterparty.region} · {counterparty.trade_count} trades</small></span>
              <span className="counterparty-rate">{counterparty.settlement_rate === null ? "—" : `${Math.round(counterparty.settlement_rate * 100)}%`}</span>
            </button>
          )) : <div className="table-empty"><strong>No counterparties yet</strong><span>Create a synthetic simulation to populate this view.</span></div>}
        </section>

        <section className="counterparty-detail-column">
          {selected ? <>
            <section className="panel counterparty-profile">
              <div className="panel-header"><div><p className="eyebrow">COUNTERPARTY PROFILE</p><h2>{selected.name}</h2><p>{selected.region} · synthetic sample only</p></div><span className="synthetic-tag">SIMULATED</span></div>
              <div className="metric-grid counterparty-metrics">
                <MiniMetric label="Trades" value={selected.trade_count} detail="All persisted records" />
                <MiniMetric label="Settled" value={selected.settled_count} detail={`${selected.settlement_rate === null ? "—" : `${Math.round(selected.settlement_rate * 100)}%`} settlement rate`} />
                <MiniMetric label="Failed" value={failureCount} detail="Recorded synthetic failures" />
                <MiniMetric label="Open exceptions" value={selected.open_exceptions} detail="Needs review" />
              </div>
            </section>

            <section className="panel relationship-panel">
              <div className="panel-header"><div><h2>Relationship map</h2><p>Linked by shared instrument or currency in the synthetic book</p></div></div>
              <RelationshipGraph name={selected.name} relationships={relationships} />
            </section>

            <section className="panel table-panel counterparty-trades">
              <div className="panel-header"><div><h2>Recent trades</h2><p>Up to 50 latest records for this counterparty</p></div></div>
              {loading ? <div className="loading-row"><span className="button-spinner" /> Loading counterparty history…</div> : trades.length ? <div className="counterparty-trade-list">{trades.slice(0, 8).map((trade) => <button key={trade.id} className="counterparty-trade-row" onClick={() => onTrade(trade)}><span><strong>{titleCase(trade.instrument_type)} · {trade.currency}</strong><small>{trade.id.slice(0, 8)} · {trade.expected_settlement_date}</small></span><span className={`status-pill status-${trade.status}`}><i />{titleCase(trade.status)}</span></button>)}</div> : <div className="table-empty"><strong>No trades loaded</strong><span>Select another counterparty or create a simulation.</span></div>}
            </section>

            <section className="panel related-exceptions">
              <div className="panel-header"><div><h2>Related exceptions</h2><p>From the currently loaded exception history</p></div></div>
              {relatedExceptions.length ? relatedExceptions.slice(0, 5).map((exception) => <button key={exception.id} className="related-exception-row" onClick={() => onException(exception)}><CircleAlert size={15} /><span><strong>{titleCase(exception.category)}</strong><small>{exception.description}</small></span><span className="status-pill">{titleCase(exception.status)}</span></button>) : <div className="empty-small">No related exceptions in the loaded record set.</div>}
            </section>
          </> : <section className="panel counterparty-prompt"><Network size={24} /><strong>Select a counterparty</strong><span>Review synthetic settlement history, linked trades, exceptions, and shared attributes.</span></section>}
        </section>
      </div>
    </>
  );
}

function MiniMetric({ label, value, detail }: { label: string; value: number; detail: string }) {
  return <article className="counterparty-mini-metric"><span>{label}</span><strong>{value.toLocaleString()}</strong><small>{detail}</small></article>;
}

function RelationshipGraph({ name, relationships }: { name: string; relationships: CounterpartyRelationship[] }) {
  const peers = relationships.slice(0, 6);
  const center = { x: 330, y: 145 };
  const points = peers.map((peer, index) => {
    const angle = -Math.PI / 2 + (2 * Math.PI * index) / Math.max(peers.length, 1);
    return { ...peer, x: center.x + 190 * Math.cos(angle), y: center.y + 96 * Math.sin(angle) };
  });
  return peers.length ? <div className="relationship-graph-wrap">
    <svg className="relationship-graph" viewBox="0 0 660 290" role="img" aria-label={`Shared synthetic attribute network around ${name}`}>
      {points.map((peer) => <line key={`edge-${peer.id}`} x1={center.x} y1={center.y} x2={peer.x} y2={peer.y} className="relationship-edge" />)}
      <circle cx={center.x} cy={center.y} r="43" className="relationship-node-center" />
      <text x={center.x} y={center.y - 3} textAnchor="middle" className="relationship-node-title">{name.split(" ")[0]}</text>
      <text x={center.x} y={center.y + 12} textAnchor="middle" className="relationship-node-subtitle">selected</text>
      {points.map((peer) => <g key={peer.id}>
        <circle cx={peer.x} cy={peer.y} r="34" className="relationship-node-peer" />
        <text x={peer.x} y={peer.y - 2} textAnchor="middle" className="relationship-node-title">{peer.name.split(" ")[0]}</text>
        <text x={peer.x} y={peer.y + 12} textAnchor="middle" className="relationship-node-subtitle">{peer.shared_instruments.length + peer.shared_currencies.length} shared</text>
      </g>)}
    </svg>
    <div className="relationship-legend">{points.map((peer) => <span key={`legend-${peer.id}`}><strong>{peer.name}:</strong> {[...peer.shared_instruments, ...peer.shared_currencies].map(titleCase).join(", ")}</span>)}</div>
  </div> : <div className="empty-small">No other synthetic counterparty shares an instrument or currency in this sample yet.</div>;
}

export function MonitoringPage({ summary, loading, onRefresh }: { summary: MonitoringSummary | null; loading: boolean; onRefresh: () => void }) {
  const artifacts = summary?.prediction_artifacts ?? {};
  return <>
    <div className="page-heading subpage-heading"><div><p className="eyebrow">PLATFORM OPERATIONS</p><h1>System monitoring</h1><p className="heading-subtitle">API dependencies, worker heartbeat, event backlog, and local model readiness.</p></div><button className="button button-secondary" onClick={onRefresh} disabled={loading}><RefreshCw size={15} className={loading ? "spin" : ""} /> Refresh</button></div>
    {!summary ? <div className="inline-alert"><CircleAlert size={16} /> Monitoring data is unavailable. Check the API connection and retry.</div> : <>
      <section className="metric-grid monitoring-health-grid">
        <HealthCard title="Database" value={summary.database} detail="PostgreSQL query check" healthy={summary.database === "ok"} icon={Database} />
        <HealthCard title="Event worker" value={summary.worker} detail={`${summary.worker_processed_events.toLocaleString()} events processed`} healthy={summary.worker === "healthy"} icon={Activity} />
        <HealthCard title="Kafka configuration" value={summary.kafka_configured ? "configured" : "missing"} detail="Configured flag only; broker connectivity is not probed here" healthy={summary.kafka_configured} icon={Server} />
      </section>
      <div className="monitoring-grid">
        <section className="panel monitoring-panel"><div className="panel-header"><div><h2>Event pipeline</h2><p>Transactional outbox and worker state</p></div></div>
          <MonitorRow label="Pending in outbox" value={summary.outbox.pending} tone={summary.outbox.pending ? "amber" : "green"} />
          <MonitorRow label="Published messages" value={summary.outbox.published} />
          <MonitorRow label="Dead-letter messages" value={summary.outbox.dead_letter} tone={summary.outbox.dead_letter ? "red" : "green"} />
          <MonitorRow label="Publish failures recorded" value={summary.outbox.publish_errors_recorded} tone={summary.outbox.publish_errors_recorded ? "amber" : "green"} />
          <MonitorRow label="Worker has last error" value={summary.worker_has_error ? "Yes" : "No"} tone={summary.worker_has_error ? "amber" : "green"} />
          <MonitorRow label="Last heartbeat" value={summary.worker_last_heartbeat ? new Date(summary.worker_last_heartbeat).toLocaleString() : "Not recorded"} />
        </section>
        <section className="panel monitoring-panel"><div className="panel-header"><div><h2>Prediction service</h2><p>Model artifacts on this API host</p></div></div>
          {Object.entries(artifacts).map(([stage, available]) => <MonitorRow key={stage} label={titleCase(stage)} value={available ? "Available" : "Not installed"} tone={available ? "green" : "amber"} />)}
          <div className="monitoring-footnote"><AlertTriangle size={15} /> Risk estimates need trained local artifacts. Missing artifacts disable inference; they do not produce a fallback score.</div>
        </section>
      </div>
      <div className="inline-alert insight-note"><Check size={16} /> All records and status indicators describe a local synthetic demonstration, not production financial infrastructure.</div>
    </>}
  </>;
}

function HealthCard({ title, value, detail, healthy, icon: Icon }: { title: string; value: string; detail: string; healthy: boolean; icon: typeof Activity }) {
  return <article className="metric-card monitoring-health-card"><div className={`metric-icon ${healthy ? "metric-green" : "metric-amber"}`}><Icon size={18} /></div><span className="metric-label">{title}</span><div className="metric-value">{titleCase(value)}</div><div className="metric-bottom"><span>{detail}</span><i className="metric-divider" /><span className="metric-trend">{healthy ? "Ready" : "Check"}</span></div></article>;
}

function MonitorRow({ label, value, tone = "neutral" }: { label: string; value: string | number; tone?: "neutral" | "green" | "amber" | "red" }) {
  return <div className="monitor-row"><span>{label}</span><strong className={`monitor-value monitor-${tone}`}>{value}</strong></div>;
}
