import { useQuery } from '@tanstack/react-query';
import { RefreshCw } from 'lucide-react';
import { api } from './api';
import './operations.css';

type Timing = { count: number; mean_ms: number | null; p95_ms: number | null };
type Counts = Record<string, number>;
type Snapshot = {
  budget?: {day:string; daily:number; monthly:number; unconfirmed:number; daily_limit:number;
    monthly_limit:number; request_limit:number; members:Counts};
  requests: Timing; client_errors: number; server_errors: number; chats: number;
  outcomes: Counts; stages: Record<string, Timing>; mean_chunks: number | null;
  cache: Record<string, Counts>; rerank_fallbacks: number;
  savings?: { calls: number; cost_reports: number; token_reports: number; tokens: number | null; cost: number | null };
  provider_calls: number; provider_failures: number; token_reports: number; cost_reports: number;
  tokens: number | null; cost: number | null; database_ms: number; redis_ms: number | null;
  jobs: Counts; queue: Timing; processing: Timing;
  audit: {event: string; outcome: string; count: number}[];
  recent: {id: string; status: number; ms: number; stages: Counts}[];
};

const ms = (n: number | null) => n === null ? 'No samples' : n + ' ms';
const rate = (n: number, total: number) => total ? (100*n/total).toFixed(1) + '%' : 'No samples';
const sum = (counts: Counts) => Object.values(counts).reduce((a,b) => a+b,0);

function Stat({title, value, detail}: {title: string; value: string | number; detail: string}) {
  return <div className="card op-stat"><span>{title}</span><strong>{value}</strong><small>{detail}</small></div>;
}

export default function OperationsPage({hospital, owner}: {hospital: string; owner: string}) {
  const query = useQuery({
    queryKey: ['operations', owner, hospital], gcTime: 0, retry: false, refetchOnWindowFocus: false,
    queryFn: ({signal}) => api<Snapshot>('/operations', {signal, cache: 'no-store'}, hospital),
  });
  const data = query.data;
  if (query.isError) return <div className="alert" role="alert">Analytics unavailable. Check your connection and administrator access.
    <button className="button secondary" onClick={() => void query.refetch()}>Retry</button></div>;
  if (!data) return <p role="status">Loading operational metrics...</p>;
  const { requests, outcomes, provider_calls: calls, jobs } = data;
  const stages = Object.entries(data.stages).sort((a,b) => (b[1].p95_ms ?? 0)-(a[1].p95_ms ?? 0));
  const peak = Math.max(...stages.map(([,t]) => t.p95_ms ?? 0), 0.01);
  return <section className="operations">
    <header><div><span className="eyebrow">HOSPITAL OPERATIONS</span><h1>Usage analytics</h1>
      <small>Updated {new Date(query.dataUpdatedAt).toLocaleTimeString()} / Current API process</small></div>
      <button className="button secondary" disabled={query.isFetching} onClick={() => void query.refetch()}>
        <RefreshCw size={15}/>{query.isFetching ? 'Refreshing' : 'Refresh'}</button></header>
    <p>Last hour of authorized hospital traffic, limited to the latest 10,000 requests across this process. Samples reset on restart.</p>
    <div className="op-grid">
      <Stat title="API requests" value={requests.count} detail={data.client_errors + ' client errors'}/>
      <Stat title="Server error rate" value={rate(data.server_errors,requests.count)} detail={data.server_errors + ' server errors'}/>
      <Stat title="API latency / p95" value={ms(requests.p95_ms)} detail={'Mean ' + ms(requests.mean_ms)}/>
      <Stat title="Chat abstentions" value={rate(outcomes.abstained ?? 0,data.chats)} detail={(outcomes.abstained ?? 0) + ' of ' + data.chats + ' chats'}/>
    </div>
    <section className="card op-panel"><h2>RAG stage latency</h2>
      <p>Bars compare the 95th percentile for each stage. A skipped stage contributes no sample.</p>
      {!stages.length ? <p>No recorded RAG stages yet.</p> : <div className="op-scroll"><table>
        <thead><tr><th>Stage</th><th>Samples</th><th>Mean</th><th>p95</th><th>Relative p95</th></tr></thead>
        <tbody>{stages.map(([name,t]) => <tr key={name}><td>{name.replaceAll('_',' ')}</td><td>{t.count}</td>
          <td>{ms(t.mean_ms)}</td><td>{ms(t.p95_ms)}</td><td><meter aria-label={name} min={0} max={peak} value={t.p95_ms ?? 0}/></td></tr>)}</tbody>
      </table></div>}
      <p>Mean retrieved chunks {data.mean_chunks ?? 'unavailable'} / Reranker fallbacks {data.rerank_fallbacks}</p>
      <p>Answered {outcomes.answered ?? 0} / Abstained {outcomes.abstained ?? 0} / Emergency {outcomes.emergency ?? 0} / Failed {outcomes.failed ?? 0}</p>
    </section>
    {data.budget && <section className="card op-panel">
      <h2>Generation budget</h2>
      <p>Hospital usage through {data.budget.day} UTC. Limits are shared across hospitals.
        Other hospitals? usage is private.</p>
      <div className="op-grid">
        <Stat title="Today" value={data.budget.daily.toLocaleString()} detail={'Shared daily cap ' + data.budget.daily_limit.toLocaleString()}/>
        <Stat title="This month" value={data.budget.monthly.toLocaleString()} detail={'Shared monthly cap ' + data.budget.monthly_limit.toLocaleString()}/>
        <Stat title="Reserved without confirmation" value={data.budget.unconfirmed.toLocaleString()} detail={'Included above ? Request cap ' + data.budget.request_limit.toLocaleString()}/>
      </div>
      <details><summary>Monthly tokens by hospital membership</summary>
        {Object.entries(data.budget.members).length === 0 ? <p>No generation requests yet.</p> :
          <table><thead><tr><th>Membership ID</th><th>Tokens</th></tr></thead><tbody>
          {Object.entries(data.budget.members).sort((a,b)=>b[1]-a[1]).map(([id,n])=>
            <tr key={id}><td><code>{id}</code></td><td>{n.toLocaleString()}</td></tr>)}
          </tbody></table>}
      </details>
    </section>}
    <h2>Chat providers and cache</h2>
    <div className="op-grid">
      <Stat title="Provider failures" value={data.provider_failures} detail={calls + ' adapter calls'}/>
      <Stat title="Reported tokens" value={data.tokens ?? 'Unknown'} detail={data.token_reports + ' of ' + calls + ' calls reported'}/>
      <Stat title="Reported cost" value={data.cost === null ? 'Unknown' : '$' + data.cost.toFixed(6)} detail={data.cost_reports + ' of ' + calls + ' calls reported'}/>
      {Object.entries(data.cache).map(([name,c]) => <Stat key={name} title={name + ' cache hits'}
        value={rate(c.hit ?? 0,sum(c))} detail={sum(c)+' reads / '+((c.error ?? 0)+(c.invalid ?? 0))+' errors or invalid'}/>)}
    </div>
    {data.savings && <section className="card op-panel">
      <h2>Exact cache savings</h2>
      <p>{data.savings.calls} adapter calls avoided / {rate(data.savings.calls,calls+data.savings.calls)} of potential calls</p>
      <p>Estimated tokens saved {data.savings.tokens ?? 'unknown'} ({data.savings.token_reports} of {data.savings.calls} calls reported)</p>
      <p>Estimated provider cost avoided {data.savings.cost === null ? 'unknown' : '$'+data.savings.cost.toFixed(6)} ({data.savings.cost_reports} of {data.savings.calls} calls reported)</p>
      <small>Based on usage reported when entries were created. Excludes Redis and hosting costs.</small>
    </section>}
    <details className="card op-panel"><summary>Recent chat traces ({data.recent.length})</summary>
      <p>Latest first. Match the generated trace ID with the API response header X-Trace-ID.</p>
      {data.recent.map(trace => <div className="op-trace" key={trace.id}><code>{trace.id}</code>
        <strong>HTTP {trace.status} / {ms(trace.ms)}</strong>
        <small>{Object.entries(trace.stages).map(([k,v]) => k + ' ' + ms(v)).join(' / ')}</small></div>)}
    </details>
    <h2>Infrastructure and document jobs</h2>
    <p>Current probes and jobs created in the last 24 hours. Timings use up to 1,000 recent started jobs.</p>
    <div className="op-grid">
      <Stat title="Database" value={ms(data.database_ms)} detail="Session probe"/>
      <Stat title="Redis" value={data.redis_ms === null ? 'Unavailable' : ms(data.redis_ms)} detail="Ping probe"/>
      <Stat title="Failed jobs" value={jobs.failed ?? 0} detail={(jobs.queued ?? 0)+' queued / '+(jobs.processing ?? 0)+' processing'}/>
      <Stat title="Queue wait / p95" value={ms(data.queue.p95_ms)} detail={data.queue.count+' started'}/>
      <Stat title="Processing / p95" value={ms(data.processing.p95_ms)} detail={data.processing.count+' timed'}/>
    </div>
    <details className="card op-panel"><summary>Hospital audit events / 24 hours</summary>
      {!data.audit.length && <p>No hospital events recorded.</p>}
      {data.audit.map(row => <div key={row.event + row.outcome} className="op-trace">
        <span>{row.event}</span><strong>{row.outcome} / {row.count}</strong></div>)}
    </details>
  </section>;
}
