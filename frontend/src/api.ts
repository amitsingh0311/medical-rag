export type Membership = { hospital_id: string; hospital_name: string; status: string; roles: string[]; permissions: string[] };
export type Account = { id: string; email: string; status: string; memberships: Membership[] };
export type Member = { user_id: string; email: string; account_status: string; membership_status: string; roles: string[]; permissions: string[] };
export type Invitation = { id: string; email: string; role: string; expires_at: string; accepted: boolean; revoked: boolean };
export type Session = { id: string; created_at: string; last_seen_at: string; expires_at: string; user_agent: string | null; current: boolean };
export type Hospital = { id: string; name: string; status: string };
export type KnowledgeBase = { id: string; name: string; description: string | null; access_classification: string; status: string; corpus_version: number };
export type DocumentVersion = { version_number: number; original_filename: string; media_type: string; size_bytes: number; sha256: string; approval_status: string; source_organization: string | null; author_department: string | null; effective_date: string | null; review_date: string | null; expires_at: string | null; uploaded_at: string; processing_status: string; safe_error_code: string | null };
export type HospitalDocument = { id: string; knowledge_base_id: string; title: string; category: string; description: string | null; status: string; current_version: number; created_at: string; processing_status: string; safe_error_code: string | null; version: DocumentVersion };
export type ChatClaim = { chunk_id: string; quote: string };
export type ChatCitation = { chunk_id: string; document_id: string; document_title: string; version_number: number; page_number: number | null; section_title: string | null };
export type ConversationSummary = { id: string; updated_at: string; expires_at: string; count: number };
export type SavedTurn = { feedback_token?: string | null; message_id: string; question: string; claims: ChatClaim[]; citations: ChatCitation[] };
export type Conversation = ConversationSummary & { knowledge_base_ids: string[]; turns: SavedTurn[] };
export type ChatResponse = { feedback_token?: string | null; conversation_id: string | null; message_id: string; status: 'answered' | 'abstained' | 'emergency'; answer: string; claims: ChatClaim[]; citations: ChatCitation[]; limitations: string[]; safety: { classification: string; warnings: string[]; requires_professional_review: boolean }; metadata: { cache_hit: boolean; model: string | null; retrieved_count: number; latency_ms: number } };

const apiRoot = import.meta.env.VITE_API_BASE_URL ?? '/api/v1';
function cookie(name: string): string | undefined {
  return document.cookie.split('; ').find((part) => part.startsWith(`${name}=`))?.slice(name.length + 1);
}
export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly requestId?: string) { super(message); this.name = 'ApiError'; }
}
export async function api<T>(path: string, options: RequestInit = {}, hospitalId?: string): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body && !(options.body instanceof FormData) && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
  if (hospitalId) headers.set('X-Hospital-ID', hospitalId);
  const method = (options.method ?? 'GET').toUpperCase();
  if (!['GET', 'HEAD', 'OPTIONS'].includes(method)) {
    const csrf = cookie('csrf_token');
    if (csrf) headers.set('X-CSRF-Token', decodeURIComponent(csrf));
  }
  let response: Response;
  try { response = await fetch(`${apiRoot}${path}`, { ...options, headers, credentials: 'include' }); }
  catch { throw new ApiError('The service could not be reached. Check your connection and try again.', 0); }
  if (!response.ok) {
    let message = `Request failed (${response.status}).`;
    let requestId: string | undefined;
    try {
      const body: unknown = await response.json();
      if (typeof body === 'object' && body !== null) {
        if ('detail' in body && typeof body.detail === 'string') message = body.detail;
        if ('error' in body && typeof body.error === 'object' && body.error !== null) {
          if ('message' in body.error && typeof body.error.message === 'string') message = body.error.message;
          if ('request_id' in body.error && typeof body.error.request_id === 'string') requestId = body.error.request_id;
        }
      }
    } catch { /* use status message */ }
    throw new ApiError(message, response.status, requestId);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}
export function request<T>(path: string, method: string, body?: unknown, hospitalId?: string): Promise<T> {
  return api<T>(path, { method, ...(body === undefined ? {} : { body: JSON.stringify(body) }) }, hospitalId);
}

export async function readSourcePdf(citation: ChatCitation, hospitalId: string, signal: AbortSignal) {
  const url = apiRoot + '/documents/' + encodeURIComponent(citation.document_id) +
    '/versions/' + citation.version_number + '/content';
  const response = await fetch(url, {
    credentials: 'include', cache: 'no-store', headers: { 'X-Hospital-ID': hospitalId }, signal,
  });
  if (!response.ok) throw new ApiError('Original PDF unavailable.', response.status);
  return new Uint8Array(await response.arrayBuffer());
}
