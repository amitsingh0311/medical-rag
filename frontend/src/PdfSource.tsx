import { useEffect, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight, Minus, Plus } from 'lucide-react';
import { getDocument, GlobalWorkerOptions, TextLayer, type PDFDocumentProxy } from 'pdfjs-dist';
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url';
import { readSourcePdf, type ChatCitation } from './api';

GlobalWorkerOptions.workerSrc = workerUrl;

function highlight(layer: TextLayer, quotes: string[]) {
  // Map the normalized sequence back to offsets in the original PDF text runs.
  const offsets: number[] = [];
  const parts = layer.textDivs.map((node) => node.textContent ?? '');
  const raw = parts.join('');
  let compact = '';
  for (let i = 0; i < raw.length; i++) {
    if (!/\s/.test(raw[i])) { offsets.push(i); compact += raw[i]; }
  }
  const ranges: [number, number][] = [];
  for (const quote of quotes) {
    const needle = quote.replace(/\s/g, '');
    const index = compact.indexOf(needle);
    if (needle && index >= 0 && compact.indexOf(needle, index + 1) < 0)
      ranges.push([offsets[index], offsets[index + needle.length - 1] + 1]);
  }
  ranges.sort((a, b) => a[0] - b[0]);
  let start = 0;
  layer.textDivs.forEach((node, i) => {
    const part = parts[i];
    const end = start + part.length;
    let cursor = 0;
    const fragment = document.createDocumentFragment();
    for (const [from, to] of ranges) {
      if (to <= start || from >= end) continue;
      const left = Math.max(cursor, from - start);
      const right = Math.min(part.length, to - start);
      if (right <= left) continue;
      fragment.append(part.slice(cursor, left));
      const mark = document.createElement('mark');
      mark.textContent = part.slice(left, right);
      fragment.append(mark);
      cursor = right;
    }
    if (cursor) { fragment.append(part.slice(cursor)); node.replaceChildren(fragment); }
    start = end;
  });
  return ranges.length;
}

type Props = { citation: ChatCitation; hospitalId: string; quotes: string[] };

export default function PdfSource({ citation, hospitalId, quotes }: Props) {
  const [pdf, setPdf] = useState<PDFDocumentProxy>();
  const [page, setPage] = useState(citation.page_number ?? 1);
  const [zoom, setZoom] = useState(1);
  const [error, setError] = useState(false);
  const [matched, setMatched] = useState<number>();
  const host = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const controller = new AbortController();
    let task: ReturnType<typeof getDocument> | undefined;
    async function load() {
      const data = await readSourcePdf(citation, hospitalId, controller.signal);
      if (controller.signal.aborted) return;
      task = getDocument({ data, disableWorkerRendering: true, maxImageSize: 16000000 });
      const doc = await task.promise;
      if (!controller.signal.aborted) setPdf(doc);
    }
    void load().catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => { controller.abort(); void task?.destroy(); };
  }, [citation, hospitalId]);

  useEffect(() => {
    const container = host.current;
    if (!pdf || !container) return;
    let stopped = false;
    let cancel: (() => void) | undefined;
    async function draw(doc: PDFDocumentProxy, element: HTMLDivElement) {
      const source = await doc.getPage(page);
      if (stopped) return;
      const base = source.getViewport({ scale: 1 });
      const scale = Math.min(3000 / Math.max(base.width, base.height), zoom * element.clientWidth / base.width);
      const viewport = source.getViewport({ scale });
      const surface = document.createElement('div');
      surface.className = 'pdf-sheet';
      surface.style.width = viewport.width + 'px';
      surface.style.setProperty('--total-scale-factor', String(scale * source.userUnit));
      const canvas = document.createElement('canvas');
      const ratio = Math.min(window.devicePixelRatio || 1, 2, 4000 / Math.max(viewport.height, viewport.width));
      canvas.width = Math.ceil(viewport.width * ratio);
      canvas.height = Math.ceil(viewport.height * ratio);
      const layerNode = document.createElement('div');
      layerNode.className = 'pdf-text';
      surface.append(canvas, layerNode);
      element.replaceChildren(surface);
      const render = source.render({ canvas, viewport, transform: [ratio, 0, 0, ratio, 0, 0] });
      const layer = new TextLayer({ textContentSource: source.streamTextContent(), container: layerNode, viewport });
      cancel = () => { render.cancel(); layer.cancel(); };
      await Promise.all([render.promise, layer.render()]);
      if (stopped) return;
      setMatched(page === (citation.page_number ?? 1) ? highlight(layer, quotes) : 0);
      element.scrollTo(0, 0);
    }
    void draw(pdf, container).catch(() => { if (!stopped) setError(true); });
    return () => { stopped = true; cancel?.(); container.replaceChildren(); };
  }, [pdf, page, zoom, quotes, citation.page_number]);
  if (error) return <p role="alert">This PDF could not be displayed. The extracted passage is shown above.</p>;
  const cited = citation.page_number ?? 1;
  return <section className="pdf-viewer" aria-label="PDF viewer">
    <div className="pdf-tools">
      <button aria-label="Previous page" disabled={!pdf || page <= 1} onClick={() => { setMatched(undefined); setPage(page - 1); }}><ChevronLeft/></button>
      <span>Page {page} of {pdf?.numPages ?? '…'}</span>
      <button aria-label="Next page" disabled={!pdf || page >= pdf.numPages} onClick={() => { setMatched(undefined); setPage(page + 1); }}><ChevronRight/></button>
      <button disabled={page === cited} onClick={() => { setMatched(undefined); setPage(cited); }}>Cited page</button>
      <button aria-label="Zoom out" disabled={zoom <= 1} onClick={() => setZoom(zoom - .25)}><Minus/></button>
      <button aria-label="Zoom in" disabled={zoom >= 2} onClick={() => setZoom(zoom + .25)}><Plus/></button>
    </div>
    {matched === undefined && <p role="status">Rendering page…</p>}
    {page === cited && matched !== undefined && matched < quotes.length &&
      <p>Some excerpts could not be located uniquely on this page. Check the text above.</p>}
    <div className="pdf-scroll" ref={host}/>
  </section>;
}
