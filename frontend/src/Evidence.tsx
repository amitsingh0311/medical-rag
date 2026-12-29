import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { Check, ChevronDown, Copy, FileText, X } from 'lucide-react';
import { api, type ChatCitation, type ChatClaim } from './api';

const PdfSource = lazy(() => import('./PdfSource'));

type Source = { citation: ChatCitation; quotes: string[] };
type Preview = Pick<ChatCitation, 'document_id' | 'version_number' | 'page_number'> & { text: string; pdf: boolean };

function Highlighted({ text, quotes }: { text: string; quotes: string[] }) {
  const ranges = quotes.map((quote) => ({ start: text.indexOf(quote), quote }))
    .sort((a, b) => a.start - b.start);
  let cursor = 0;
  const pieces = ranges.map(({ start, quote }) => {
    if (start < cursor) return null;
    const before = text.slice(cursor, start);
    cursor = start + quote.length;
    return <span key={start}>{before}<mark>{quote}</mark></span>;
  });
  return <div className="source-passage">{pieces}{text.slice(cursor)}</div>;
}

function SourcePanel({ source, hospitalId, close }: { source: Source; hospitalId: string; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [preview, setPreview] = useState<Preview>();
  const [error, setError] = useState(false);
  const { citation, quotes } = source;
  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    const controller = new AbortController();
    void api<Preview>('/chat/sources/' + encodeURIComponent(citation.chunk_id),
      { signal: controller.signal, cache: 'no-store' }, hospitalId).then((result) => {
      if (controller.signal.aborted) return;
      if (result.document_id !== citation.document_id || result.version_number !== citation.version_number ||
          result.page_number !== citation.page_number || !quotes.every((q) => result.text.includes(q))) {
        setError(true);
      } else setPreview(result);
    }).catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => { controller.abort(); element?.close(); };
  }, [citation, hospitalId, quotes]);
  return <dialog className="source-panel" ref={dialog} onCancel={close} aria-labelledby="source-title">
    <header><div><span className="eyebrow">SOURCE PREVIEW</span>
      <h2 id="source-title">{citation.document_title}</h2>
      <p>Version {citation.version_number}{citation.section_title && ' · ' + citation.section_title}</p>
    </div><button className="icon-control" onClick={close} aria-label="Close preview"><X/></button></header>
    {error ? <p role="alert">Source unavailable or changed. Ask again to retrieve current evidence.</p>
      : preview ? <>
        <h3>Supporting passage</h3>
        <Highlighted text={preview.text} quotes={quotes}/>
        {preview.pdf && <Suspense fallback={<p role="status">Opening PDF…</p>}>
          <PdfSource citation={citation} hospitalId={hospitalId} quotes={quotes}/>
        </Suspense>}
      </> : <p role="status">Checking access to this source…</p>}
  </dialog>;
}

type Props = {
  claims: ChatClaim[];
  citations: ChatCitation[];
  hospitalId: string;
  canPreview: boolean;
  prefix: string;
};

export function Evidence({ claims, citations, hospitalId, canPreview, prefix }: Props) {
  const [source, setSource] = useState<Source>();
  const [copied, setCopied] = useState<'ready' | 'done' | 'failed'>('ready');
  const [expanded, setExpanded] = useState<number[]>([]);
  const rows = claims.map(({ quote, chunk_id }) => ({
    quote, index: citations.findIndex((item) => item.chunk_id === chunk_id),
  }));
  if (!rows.length || rows.some((row) => row.index < 0)) return <p role="alert">The supporting citations are unavailable.</p>;
  function toggle(index: number) {
    setExpanded((old) => old.includes(index) ? old.filter((id) => id !== index) : [...old, index]);
  }
  async function copy() {
    const excerpts = rows.map(({ quote, index }) => quote + ' [' + (index + 1) + ']');
    const sources = citations.map((c, i) => '[' + (i + 1) + '] ' + c.document_title + ', version ' + c.version_number +
      (c.page_number ? ', page ' + c.page_number : '') + (c.section_title ? ', ' + c.section_title : ''));
    try {
      await navigator.clipboard.writeText([...excerpts, '', ...sources, '', 'Learning use only. Review original sources.'].join('\n'));
      setCopied('done');
    } catch { setCopied('failed'); }
  }
  return <>
    <div className="chat-excerpts">{rows.map(({ quote, index }, i) =>
      <blockquote className="chat-answer-text" key={i}>{quote}{' '}
        <a className="chat-reference" aria-label={'Source ' + (index + 1)} href={'#' + prefix + (index + 1)}
          onClick={() => { if (!expanded.includes(index)) toggle(index); }}>[{index + 1}]</a>
      </blockquote>)}</div>
    <section className="chat-citations">
      <div className="source-bar"><h3>Sources</h3>
        <button className="evidence-action" onClick={() => void copy()}>
          {copied === 'done' ? <Check size={15}/> : <Copy size={15}/>}
          {copied === 'done' ? 'Copied with sources' : 'Copy answer'}
        </button>
      </div>
      {copied === 'failed' && <p role="alert">Clipboard unavailable. Select the excerpts and sources to copy manually.</p>}
      {citations.map((citation, index) => {
        const quotes = rows.filter((row) => row.index === index).map((row) => row.quote);
        const open = expanded.includes(index);
        return <div className="chat-citation" key={citation.chunk_id} id={prefix + (index + 1)} tabIndex={-1}>
          <button className="citation-toggle" aria-expanded={open} onClick={() => toggle(index)}>
            <b>[{index + 1}]</b>
            <span><strong>{citation.document_title}</strong>
              <small>Version {citation.version_number}{citation.page_number ? ' · Page ' + citation.page_number : ''}
                {citation.section_title ? ' · ' + citation.section_title : ''}</small>
            </span><ChevronDown size={16}/>
          </button>
          {open && <div className="citation-detail">
            {quotes.map((quote, i) => <p key={i}><mark>{quote}</mark></p>)}
            {canPreview ? <button className="evidence-action" onClick={() => setSource({ citation, quotes })}>
              <FileText size={15}/>Preview source</button> : <small>Original document access requires document read permission.</small>}
          </div>}
        </div>;
      })}
    </section>
    {source && <SourcePanel source={source} hospitalId={hospitalId} close={() => setSource(undefined)}/>}
  </>;
}
