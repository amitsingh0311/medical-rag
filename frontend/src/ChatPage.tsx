import { useState, type FormEvent } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { BookOpen, MessageCircle, Send, ShieldAlert } from 'lucide-react';
import { api, type ChatResponse, type KnowledgeBase } from './api';
import { ApiError } from './api';
import { useWorkspace } from './store';
import './chat.css';

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return error instanceof Error ? error.message : 'The answer could not be loaded. Try again.';
}

export default function ChatPage() {
  const hospitalId = useWorkspace((state) => state.hospitalId);
  const [question, setQuestion] = useState('');
  const [selectedKnowledgeBases, setSelectedKnowledgeBases] = useState<string[]>([]);
  const knowledgeBases = useQuery({
    queryKey: ['chat-knowledge-bases', hospitalId],
    queryFn: () => api<KnowledgeBase[]>('/knowledge-bases', {}, hospitalId ?? undefined),
    enabled: Boolean(hospitalId),
  });
  const ask = useMutation({
    mutationFn: (body: { question: string; knowledge_base_ids: string[] }) =>
      api<ChatResponse>('/chat', {
        method: 'POST',
        body: JSON.stringify({ ...body, locale: 'en' }),
      }, hospitalId ?? undefined),
  });
  const activeKnowledgeBases = knowledgeBases.data?.filter((item) => item.status === 'active') ?? [];

  function toggleKnowledgeBase(id: string) {
    setSelectedKnowledgeBases((selected) =>
      selected.includes(id) ? selected.filter((value) => value !== id) : [...selected, id],
    );
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const normalizedQuestion = question.trim();
    if (!normalizedQuestion || selectedKnowledgeBases.length === 0 || ask.isPending) return;
    ask.mutate({ question: normalizedQuestion, knowledge_base_ids: selectedKnowledgeBases });
  }

  return <>
    <div className="page-heading"><div><span className="eyebrow">APPROVED REFERENCES</span><h1>Medical knowledge chat</h1><p>Ask a question using sources you are authorized to read.</p></div></div>
    <div className="learning-notice" role="note"><ShieldAlert size={18}/><p><strong>Learning environment:</strong> Use only public or synthetic questions and documents. Questions and retrieved passages are sent to the configured external model. This tool is not clinically validated and does not support patient-specific advice.</p></div>

    <section className="chat-layout" aria-label="Knowledge chat">
      <aside className="chat-sources card">
        <div className="chat-panel-heading"><span className="feature-icon blue"><BookOpen size={17}/></span><div><h2>Knowledge bases</h2><p>Select one or more authorized libraries.</p></div></div>
        {knowledgeBases.isPending ? <div className="small-empty">Loading your libraries…</div> : null}
        {knowledgeBases.isError ? <div className="alert" role="alert">{errorMessage(knowledgeBases.error)}</div> : null}
        {!knowledgeBases.isPending && !knowledgeBases.isError && activeKnowledgeBases.length === 0 ? <div className="small-empty">No accessible active libraries. Ask an administrator to grant access.</div> : null}
        <div className="chat-kb-list">{activeKnowledgeBases.map((item) => <label key={item.id} className="chat-kb-option"><input type="checkbox" checked={selectedKnowledgeBases.includes(item.id)} onChange={() => toggleKnowledgeBase(item.id)}/><span><strong>{item.name}</strong><small>{item.description || 'Approved reference library'}</small></span></label>)}</div>
      </aside>

      <div className="chat-main">
        {ask.data ? <article className={`chat-answer chat-answer-${ask.data.status}`} aria-live="polite"><div className="chat-answer-heading"><span className="feature-icon teal"><MessageCircle size={17}/></span><div><h2>{ask.data.status === 'answered' ? 'Evidence-grounded response' : ask.data.status === 'emergency' ? 'Urgent help' : 'Unable to answer from the selected evidence'}</h2><small>{ask.data.metadata.latency_ms} ms · {ask.data.metadata.retrieved_count} passages considered{ask.data.metadata.model ? ` · ${ask.data.metadata.model}` : ''}</small></div></div><p className="chat-answer-text">{ask.data.answer}</p>{ask.data.limitations.map((limitation) => <p className="chat-limitation" key={limitation}>{limitation}</p>)}{ask.data.citations.length > 0 && <section className="chat-citations"><h3>Sources</h3>{ask.data.citations.map((citation) => <div className="chat-citation" key={citation.chunk_id}><strong>{citation.document_title}</strong><span>Version {citation.version_number}{citation.page_number ? ` · Page ${citation.page_number}` : ''}{citation.section_title ? ` · ${citation.section_title}` : ''}</span></div>)}</section>}{ask.data.safety.warnings.map((warning) => <p className="chat-warning" key={warning}>{warning}</p>)}</article> : <div className="chat-empty card"><div className="empty-illustration"><div className="illustration-ring ring-large"/><div className="illustration-ring ring-small"/><div className="illustration-icon"><MessageCircle size={26}/></div></div><span className="status-pill planned">Grounded answers</span><h2>Your sources come first</h2><p>Select an authorized library and ask a reference question. Answers without verifiable evidence are withheld.</p></div>}
        {ask.error ? <div className="alert" role="alert">{errorMessage(ask.error)}</div> : null}
        <form className="chat-composer card" onSubmit={submit}><label htmlFor="chat-question">Your question</label><textarea id="chat-question" value={question} onChange={(event) => setQuestion(event.target.value)} maxLength={4000} rows={4} placeholder="Ask about the selected approved references…"/><div className="chat-composer-footer"><span>{selectedKnowledgeBases.length ? `${selectedKnowledgeBases.length} library selected` : 'Select a library to begin'} · {question.length}/4000</span><button className="button primary" disabled={ask.isPending || !question.trim() || selectedKnowledgeBases.length === 0}>{ask.isPending ? 'Checking evidence…' : 'Ask question'}<Send size={15}/></button></div></form>
        <p className="chat-history-note">This learning chat does not save conversation history.</p>
      </div>
    </section>
  </>;
}
