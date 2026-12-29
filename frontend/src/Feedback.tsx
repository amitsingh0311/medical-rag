import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { ThumbsUp, ThumbsDown } from 'lucide-react';
import { api, ApiError } from './api';
import './feedback.css';

import { labels } from './feedbackLabels';

export function Rating({ token, hospital }: { token?: string | null; hospital: string }) {
  const [category, select] = useState('');
  const [comment, setComment] = useState('');
  const send = useMutation({
    gcTime: 0,
    mutationFn: () => api<void>('/feedback', {
      method: 'POST', body: JSON.stringify({ token, category, comment }),
    }, hospital),
    onSuccess: () => setComment(''),
  });
  if (!token) return null;
  if (send.isSuccess || (send.error instanceof ApiError && send.error.status === 409)) {
    return <p role="status">Feedback received. Thank you.</p>;
  }
  return <div className="rating">
    <div className="review-actions">Was this response helpful?
      <button type="button" aria-pressed={category === 'helpful'} disabled={send.isPending}
        onClick={() => select('helpful')}><ThumbsUp size={15}/>Helpful</button>
      <button type="button" aria-pressed={!!category && category !== 'helpful'} disabled={send.isPending}
        onClick={() => select('not_helpful')}><ThumbsDown size={15}/>Not helpful</button>
    </div>
    {category && <form className="review-form" onSubmit={e => { e.preventDefault(); send.mutate(); }}>
      {category !== 'helpful' && <label>Reason<select value={category} onChange={e => select(e.target.value)}>
        {Object.entries(labels).slice(1).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
      </select></label>}
      <label>Optional comment<textarea maxLength={500} value={comment} onChange={e => setComment(e.target.value)}/></label>
      <small>Hospital reviewers will see this report. Leave out patient details. Feedback is saved separately from chat history.</small>
      <div className="review-actions"><button className="button primary" disabled={send.isPending}>Send feedback</button>
        <button type="button" disabled={send.isPending} onClick={() => { select(''); setComment(''); send.reset(); }}>Cancel</button>
      </div>
      {send.isError && <p role="alert">Could not submit. Use public examples only and check that the response is still current.</p>}
    </form>}
  </div>;
}
