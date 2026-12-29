import { Rating } from './Feedback';
import { Evidence } from './Evidence';
import { useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useLocation } from 'react-router-dom';
import { BookOpen, Plus, Trash2, MessageCircle, Send, ShieldAlert } from 'lucide-react';
import { api, type ChatResponse, type ConversationSummary, type Conversation, type KnowledgeBase } from './api';
import { ApiError } from './api';
import { useWorkspace } from './store';
import './chat.css';

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return error instanceof Error ? error.message : 'The answer could not be loaded. Try again.';
}

export default function ChatPage({ ownerId, canPreview }: { ownerId: string; canPreview: boolean }) {
  const client = useQueryClient();
  const isHistory = useLocation().pathname === '/app/history';
  const [save, setSave] = useState(false);
  const [active, setActive] = useState<string | null>(null);
  const hospitalId = useWorkspace((state) => state.hospitalId);
  const [question, setQuestion] = useState('');
  const [selectedKnowledgeBases, setSelectedKnowledgeBases] = useState<string[]>([]);
  const knowledgeBases = useQuery({
    queryKey: ['chat-knowledge-bases', ownerId, hospitalId],
    queryFn: () => api<KnowledgeBase[]>('/knowledge-bases', {}, hospitalId ?? undefined),
    enabled: Boolean(hospitalId),
  });
  const listKey = ['conversations', ownerId, hospitalId];
  const [term, setTerm] = useState('');
  const [search, setSearch] = useState('');
  const saved = useQuery({
    queryKey: [...listKey, 'list', search],
    queryFn: () => api<ConversationSummary[]>(search ? '/conversations/search' : '/conversations',
      search ? { method: 'POST', body: JSON.stringify({ query: search }), cache: 'no-store' } : { cache: 'no-store' }, hospitalId ?? undefined),
    enabled: Boolean(hospitalId),
    gcTime: 0,
    retry: false,
  });
  const thread = useQuery({
    queryKey: [...listKey, active],
    queryFn: () => api<Conversation>(`/conversations/${active}`, { cache: 'no-store' }, hospitalId ?? undefined),
    enabled: Boolean(active && hospitalId),
    gcTime: 0,
    retry: false,
    refetchInterval: 60000,
  });
  const ask = useMutation({
    mutationFn: (body: { question: string; knowledge_base_ids: string[] }) =>
      api<ChatResponse>('/chat', {
        method: 'POST',
        body: JSON.stringify({ ...body, locale: 'en', ...(active ? { conversation_id: active } : save ? { save_history: true } : {}) }),
      }, hospitalId ?? undefined),
    gcTime: 0,
    onSuccess: async (result) => {
      if (result.conversation_id) {
        setActive(result.conversation_id);
        setQuestion('');
        await client.invalidateQueries({ queryKey: listKey });
      }
    },
    onError: () => { if (active) void thread.refetch(); },
  });
  function openConversation(key: string | null) {
    ask.reset();
    setQuestion('');
    setSelectedKnowledgeBases([]);
    setActive(key);
    setSave(Boolean(key));
  }
  const remove = useMutation({
    mutationFn: (id: string) => api<void>(`/conversations/${id}`, { method: 'DELETE' }, hospitalId ?? undefined),
    onSuccess: async (_, id) => {
      if (active === id) openConversation(null);
      client.removeQueries({ queryKey: [...listKey, id], exact: true });
      await client.invalidateQueries({ queryKey: listKey });
    },
  });
  const current = thread.isError ? undefined : thread.data;
  const libraries = active ? current?.knowledge_base_ids ?? [] : selectedKnowledgeBases;
  const busy = ask.isPending || remove.isPending;
  const full = (current?.count ?? 0) >= 20;
  const activeKnowledgeBases = knowledgeBases.data?.filter((item) => item.status === 'active') ?? [];

  function toggleKnowledgeBase(id: string) {
    setSelectedKnowledgeBases((selected) =>
      selected.includes(id) ? selected.filter((value) => value !== id) : [...selected, id],
    );
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const normalizedQuestion = question.trim();
    if (!normalizedQuestion || libraries.length === 0 || busy || full) return;
    ask.mutate({ question: normalizedQuestion, knowledge_base_ids: libraries });
  }

  return <>
    <div className="page-heading"><div><span className="eyebrow">APPROVED REFERENCES</span><h1>{isHistory ? 'Conversation history' : 'Medical knowledge chat'}</h1><p>Ask a question using sources you are authorized to read.</p></div></div>
    <div className="learning-notice" role="note"><ShieldAlert size={18}/><p><strong>Learning environment:</strong> Use only public or synthetic questions and documents. Questions and retrieved passages are sent to the configured external model. This tool is not clinically validated and does not support patient-specific advice.</p></div>

    <section className="chat-layout" aria-label="Knowledge chat">
      <aside className="chat-sources card">
        <div className="chat-panel-heading"><span className="feature-icon blue"><BookOpen size={17}/></span><div><h2>Knowledge bases</h2><p>Select one or more authorized libraries.</p></div></div>
        {knowledgeBases.isPending ? <div className="small-empty">Loading your libraries…</div> : null}
        {knowledgeBases.isError ? <div className="alert" role="alert">{errorMessage(knowledgeBases.error)}</div> : null}
        {!knowledgeBases.isPending && !knowledgeBases.isError && activeKnowledgeBases.length === 0 ? <div className="small-empty">No accessible active libraries. Ask an administrator to grant access.</div> : null}
        <div className="chat-kb-list">{activeKnowledgeBases.map((item) => <label key={item.id} className="chat-kb-option"><input type="checkbox" disabled={busy || Boolean(active)} checked={libraries.includes(item.id)} onChange={() => toggleKnowledgeBase(item.id)}/><span><strong>{item.name}</strong><small>{item.description || 'Approved reference library'}</small></span></label>)}</div>
        <div className="chat-history">
          <button type="button" className="button secondary" disabled={busy} onClick={() => openConversation(null)}><Plus size={15}/>New conversation</button>
          <h2>Saved conversations</h2>
          <form className="history-search" onSubmit={(event) => { event.preventDefault(); setSearch(term.trim()); }}>
            <input type="search" aria-label="Search saved questions" placeholder="Search questions" maxLength={120}
              value={term} onChange={(event) => setTerm(event.target.value)}/>
            <button className="evidence-action">Search</button>
          </form>
          {search && <button className="evidence-action" onClick={() => { setSearch(''); setTerm(''); }}>Clear search</button>}
          {saved.isPending && <p>Loading history...</p>}
          {saved.isError && <p role="alert">{errorMessage(saved.error)}</p>}
          {remove.error && <p role="alert">{errorMessage(remove.error)}</p>}
          {saved.data?.length === 0 && <p>{search ? 'No matching conversations.' : 'No saved conversations yet.'}</p>}
          {saved.data?.map((item) => <div key={item.id} className="history-item">
            <button type="button" aria-pressed={active === item.id} disabled={busy} onClick={() => openConversation(item.id)}>
              {new Date(item.updated_at).toLocaleString()}<small>{item.count} {item.count === 1 ? 'answer' : 'answers'}</small>
            </button>
            <button type="button" aria-label={`Delete conversation from ${new Date(item.updated_at).toLocaleString()}`} disabled={busy}
              onClick={() => { if (window.confirm('Permanently delete this conversation...')) remove.mutate(item.id); }}><Trash2 size={15}/></button>
          </div>)}
        </div>
      </aside>

      <div className="chat-main">
        {active && thread.isPending && <p role="status">Checking saved sources...</p>}
        {active && thread.isError && <div className="alert" role="alert">{errorMessage(thread.error)} Start a new conversation to select libraries.</div>}
        {active && current && <>
          <p className="chat-history-note">Expires {new Date(current.expires_at).toLocaleString()}. Review excerpts against the original sources. Start a new conversation to change libraries.</p>
          {current.turns.map((turn) => <article className="chat-answer" key={turn.message_id}>
            <h3 className="saved-question">{turn.question}</h3>
            <Evidence claims={turn.claims} citations={turn.citations} prefix={turn.message_id + '-source-'}
              canPreview={canPreview} hospitalId={hospitalId ?? ''}/>
            <Rating token={turn.feedback_token} hospital={hospitalId ?? ''}/>
          </article>)}
        </>}
        {ask.isPending && <div role="status" className="chat-progress">Searching approved sources and checking evidence...</div>}
        {ask.data?.status === 'answered' && !ask.data.conversation_id && <h3 className="saved-question">{ask.variables?.question}</h3>}
        {ask.data && !ask.data.conversation_id ? <article className={`chat-answer chat-answer-${ask.data.status}`} role={ask.data.status === 'emergency' ? 'alert' : 'status'}><div className="chat-answer-heading"><span className="feature-icon teal">{ask.data.status === 'emergency' ? <ShieldAlert size={17}/> : <MessageCircle size={17}/>}</span><div><h2>{ask.data.status === 'answered' ? 'Excerpts from approved sources' : ask.data.status === 'emergency' ? 'Urgent help' : 'Unable to answer from the selected evidence'}</h2><small>{ask.data.metadata.latency_ms} ms · {ask.data.metadata.retrieved_count} passages considered{ask.data.metadata.model ? ` · ${ask.data.metadata.model}` : ''}</small></div></div>
          {ask.data.status === 'answered' ?
            <Evidence claims={ask.data.claims} citations={ask.data.citations} prefix="chat-source-"
              hospitalId={hospitalId ?? ''} canPreview={canPreview}/> : <p>{ask.data.answer}</p>}
          {ask.data.limitations.map((limitation) => <p className="chat-limitation" key={limitation}>{limitation}</p>)}{ask.data.safety.warnings.map((warning) => <p className="chat-warning" key={warning}>{warning}</p>)}
          <Rating key={ask.data.message_id} token={ask.data.feedback_token} hospital={hospitalId ?? ''}/>
          </article> : active || ask.isPending || ask.data?.conversation_id ? null : <div className="chat-empty card"><div className="empty-illustration"><div className="illustration-ring ring-large"/><div className="illustration-ring ring-small"/><div className="illustration-icon"><MessageCircle size={26}/></div></div><span className="status-pill planned">Grounded answers</span><h2>Your sources come first</h2><p>Select an authorized library and ask a reference question. Answers without verifiable evidence are withheld.</p></div>}
        {ask.error ? <div className="alert" role="alert">{errorMessage(ask.error)}</div> : null}
        {full && <p role="status">This conversation has reached 20 answers. Start a new conversation.</p>}
        {!active && <label className="save-chat"><input type="checkbox" checked={save} disabled={busy} onChange={(event) => setSave(event.target.checked)}/> Save answered turns for follow-up questions</label>}
        <form className="chat-composer card" onSubmit={submit}><label htmlFor="chat-question">Your question</label><textarea id="chat-question" disabled={busy} value={question} onChange={(event) => setQuestion(event.target.value)} maxLength={4000} rows={4} placeholder="Ask about the selected approved references…"/><div className="chat-composer-footer"><span>{libraries.length ? `${libraries.length} library selected` : 'Select a library to begin'} · {question.length}/4000</span><button className="button primary" disabled={busy || full || !question.trim() || libraries.length === 0}>{ask.isPending ? 'Checking evidence…' : 'Ask question'}<Send size={15}/></button></div></form>
        <p className="chat-history-note">{active || save ? 'Saved questions can be sent again as context for follow-ups. Only use public or synthetic information.' : 'Temporary chat. Questions are independent and are not saved.'}</p>
      </div>
    </section>
  </>;
}
