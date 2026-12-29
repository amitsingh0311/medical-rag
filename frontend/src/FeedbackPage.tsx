import { useState, type FormEvent } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { api } from './api';
import { labels } from './feedbackLabels';

type Group = { category: string; outcome: string; state: string; week: string; n: number };
type Case = { question: string; expected_status: string; expected_quote: string };
type Report = Pick<Group, 'category' | 'outcome' | 'state'> & {
  message_id: string; comment: string; created_at: string; model: string | null;
  prompt_version: string; retrieval_version: string; can_review: boolean;
  resolution: string | null; test_case: Case | null;
};

function Review({ item, hospital, refresh }: { item: Report; hospital: string; refresh: () => void }) {
  const [promote, setPromote] = useState(false);
  const [answer, setAnswer] = useState(false);
  const update = useMutation({
    gcTime: 0,
    mutationFn: (body: object) => api<void>('/feedback/' + item.message_id, {
      method: 'PATCH', body: JSON.stringify(body),
    }, hospital),
    onSuccess: refresh,
  });
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    update.mutate({ resolution: form.get('resolution'), test_case: promote ? {
      question: form.get('question'), expected_status: answer ? 'answered' : 'abstained',
      expected_quote: form.get('quote') ?? '',
    } : null });
  }
  return <article className="review-report card">
    <div className="review-actions"><strong>{labels[item.category]}</strong>
      <small>{item.outcome} / {new Date(item.created_at).toLocaleDateString()}</small>
      <span className="status-pill neutral">{item.state}</span></div>
    <p>{item.comment || 'No comment supplied.'}</p>
    <small>{item.model || 'No model reported'} / Prompt {item.prompt_version} / Retrieval {item.retrieval_version}</small>
    {item.resolution && <p>Resolution &mdash; {item.resolution}</p>}
    {item.test_case && <p>Test &mdash; {item.test_case.question} ({item.test_case.expected_status}) {item.test_case.expected_quote}</p>}
    {item.state === 'open' && (item.can_review ? <details><summary>Review report</summary>
      <form className="review-form" onSubmit={submit}>
        <label>Resolution<textarea required minLength={3} maxLength={500} name="resolution"/></label>
        <label><input type="checkbox" checked={promote} onChange={e => setPromote(e.target.checked)}/> Create a reviewed regression case</label>
        {promote && <>
          <small>Write a separate public or synthetic example. Verify any quote against an approved public reference. Never include patient details.</small>
          <label>Test question<input name="question" required minLength={5} maxLength={300}/></label>
          <label>Expected behavior<select value={answer ? 'answered' : 'abstained'} onChange={e => setAnswer(e.target.value === 'answered')}>
            <option value="abstained">Abstain</option><option value="answered">Answer with evidence</option>
          </select></label>
          {answer && <label>Expected verbatim quote<textarea required maxLength={500} name="quote"/></label>}
        </>}
        <button className="button primary" disabled={update.isPending}>{promote ? 'Approve test case' : 'Resolve report'}</button>
        {update.isError && <p role="alert">Review could not be saved. Check the example and refresh the queue.</p>}
      </form>
    </details> : <p>Another reviewer must handle this report.</p>)}
  </article>;
}

export default function FeedbackPage({ hospital, owner }: { hospital: string; owner: string }) {
  const [offset, setOffset] = useState(0);
  const report = useQuery({
    queryKey: ['feedback', hospital, owner, offset], gcTime: 0, retry: false,
    queryFn: () => api<{ items: Report[]; totals: Group[] }>('/feedback?offset=' + offset, { cache: 'no-store' }, hospital),
  });
  const download = useMutation({
    gcTime: 0,
    mutationFn: () => api<Case[]>('/feedback/cases', { cache: 'no-store' }, hospital),
    onSuccess: cases => {
      const url = URL.createObjectURL(new Blob([JSON.stringify(cases, null, 2)], { type: 'application/json' }));
      const link = document.createElement('a');
      link.href = url;
      link.download = 'reviewed-cases.json';
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    },
  });
  if (report.isError) return <p role="alert">Feedback is unavailable. Check your review permissions.</p>;
  if (!report.data) return <p role="status">Loading feedback...</p>;
  const { items, totals } = report.data;
  const count = (predicate: (row: Group) => boolean) => totals.reduce((n, row) => n + (predicate(row) ? row.n : 0), 0);
  const total = count(() => true);
  const positive = count(r => r.category === 'helpful');
  const gaps = count(r => r.category === 'missing');
  const weekly = new Set(totals.map(r => r.week.slice(0, 10) + '/' + r.category));
  const repeated = count(r => {
    const previous = new Date(r.week.slice(0, 10) + 'T00:00:00Z');
    previous.setUTCDate(previous.getUTCDate() - 7);
    return r.category !== 'helpful' && weekly.has(previous.toISOString().slice(0, 10) + '/' + r.category);
  });
  const metrics = { Helpful: positive, 'Not helpful': total - positive, 'Citation complaints': count(r => r.category === 'citation'),
    'Reported gaps': gaps, 'Repeat complaints': repeated, Resolved: count(r => r.state !== 'open') };
  return <section className="feedback-page">
    <header><span className="eyebrow">QUALITY REVIEW</span><h1>Answer feedback</h1>
      <p>{total} reports across this hospital. Percentages use submitted reports only.</p></header>
    <div className="review-metrics">{Object.entries(metrics).map(([label, n]) =>
      <div key={label} className="card"><small>{label}</small><strong>{total ? Math.round(100*n/total)+'%' : 'No data'}</strong>{n} reports</div>)}</div>
    <details className="review-report card"><summary>Weekly trends and recurring issues</summary>
      <p>Repeat complaints count negative reports whose category also appeared in the previous UTC week. A reported gap means someone selected missing information.</p>
      {Array.from(new Set(totals.map(r => r.week))).map(week => <p key={week}><strong>{week.slice(0,10)}</strong> &mdash; {
        Object.entries(labels).map(([id,label]) => {
          const n = count(r => r.week === week && r.category === id);
          return n ? label + ' (' + n + ')' : '';
        }).filter(Boolean).join(', ')}</p>)}
    </details>
    <div className="review-actions">
      <button className="button secondary" onClick={() => void report.refetch()}>Refresh</button>
      <button className="button secondary" disabled={!count(r => r.state === 'approved') || download.isPending}
        onClick={() => download.mutate()}>Download reviewed cases</button>
      {download.isError && <p role="alert">Could not export cases.</p>}
    </div>
    {!total && <p>No feedback yet.</p>}
    {items.map(item => <Review key={item.message_id} item={item} hospital={hospital} refresh={() => { void report.refetch(); }}/>)}
    <div className="review-actions">
      {offset > 0 && <button onClick={() => setOffset(offset-100)}>Previous reports</button>}
      {offset+100 < total && <button onClick={() => setOffset(offset+100)}>Next reports</button>}
    </div>
  </section>;
}
