import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import App from './App';
import { useWorkspace } from './store';

const account = { id: 'user-1', email: 'doctor@hospital.test', status: 'active', memberships: [{ hospital_id: 'hospital-1', hospital_name: 'Northside Medical', status: 'active', roles: ['doctor'], permissions: ['chat.use', 'knowledge_base.read'] }] };
function mount(path = '/app') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[path]}><App/></MemoryRouter></QueryClientProvider>);
}
function json(data: unknown, status = 200): Response { return new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }); }

afterEach(() => { cleanup(); vi.unstubAllGlobals(); useWorkspace.getState().setHospitalId(null); document.cookie = 'csrf_token=; max-age=0'; });

describe('workspace foundation', () => {
  it('shows navigation from the selected membership permissions', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/auth/me')) return json(account);
      if (url.endsWith('/platform/hospitals')) return json({ detail: 'Platform administrator permission required' }, 403);
      return json([]);
    });
    vi.stubGlobal('fetch', fetchMock);
    mount();
    expect(await screen.findByRole('link', { name: /Medical chat/ })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /User management/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /Documents/ })).not.toBeInTheDocument();
  });

  it('announces emergency routing without rendering evidence', async () => {
    document.cookie = 'csrf_token=csrf-value';
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/auth/me')) return json(account);
      if (url.endsWith('/platform/hospitals')) return json({}, 403);
      if (url.endsWith('/knowledge-bases')) return json([{ id: 'kb', name: 'Reference library', status: 'active' }]);
      if (url.endsWith('/chat')) return json({
        status: 'emergency', answer: 'Contact your local emergency services.',
        claims: [], citations: [], limitations: [], safety: { warnings: [] },
        metadata: { latency_ms: 2, retrieved_count: 0 },
      });
      return json([]);
    }));
    mount('/app/chat');
    fireEvent.click(await screen.findByLabelText(/Reference library/));
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'Emergency scenario' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ask question' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Contact your local emergency services.');
    expect(screen.queryByRole('heading', { name: 'Sources' })).not.toBeInTheDocument();
  });

  it('sends one-turn questions only to explicitly selected authorized knowledge bases', async () => {
    document.cookie = 'csrf_token=csrf-value';
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/auth/me')) return json(account);
      if (url.endsWith('/platform/hospitals')) return json({ detail: 'Forbidden' }, 403);
      if (url.endsWith('/knowledge-bases')) return json([{ id: 'kb-1', name: 'Public examples', description: 'Synthetic sources only', access_classification: 'restricted', status: 'active', corpus_version: 1 }]);
      if (url.endsWith('/chat') && init?.method === 'POST') return json({ message_id: 'message-1', status: 'answered', answer: 'Synthetic source answer.', claims: [{ quote: 'Synthetic source answer.', chunk_id: 'chunk-1' }], citations: [{ chunk_id: 'chunk-1', document_id: 'doc-1', document_title: 'Example source', version_number: 1, page_number: 2, section_title: 'Summary' }], limitations: [], safety: { classification: 'knowledge_lookup', warnings: ['Learning only'], requires_professional_review: true }, metadata: { cache_hit: false, model: 'openrouter/free', retrieved_count: 1, latency_ms: 40 } });
      return json([]);
    });
    vi.stubGlobal('fetch', fetchMock);
    mount('/app/chat');
    expect(await screen.findByRole('heading', { name: 'Medical knowledge chat' })).toBeInTheDocument();
    expect(await screen.findByText('Public examples')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText(/Public examples/));
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'What does the synthetic source say?' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ask question' }));
    expect(await screen.findByText('Synthetic source answer.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Source 1' })).toHaveAttribute('href', '#chat-source-1');
    expect(screen.getByText('Example source').closest('.chat-citation')).toHaveAttribute('id', 'chat-source-1');
    const chatCall = fetchMock.mock.calls.find(([url, init]) => String(url).endsWith('/chat') && init?.method === 'POST');
    expect(chatCall).toBeDefined();
    expect(JSON.parse(String(chatCall?.[1]?.body))).toEqual({ question: 'What does the synthetic source say?', knowledge_base_ids: ['kb-1'], locale: 'en' });
    expect(new Headers(chatCall?.[1]?.headers).get('X-Hospital-ID')).toBe('hospital-1');
    expect(new Headers(chatCall?.[1]?.headers).get('X-CSRF-Token')).toBe('csrf-value');
  });

  it('loads only permission-scoped knowledge bases and documents', async () => {
    const documentAccount = { ...account, memberships: [{ ...account.memberships[0]!, permissions: ['knowledge_base.read', 'document.read'] }] };
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/auth/me')) return json(documentAccount);
      if (url.endsWith('/platform/hospitals')) return json({ detail: 'Forbidden' }, 403);
      if (url.endsWith('/knowledge-bases')) return json([{ id: 'kb-1', name: 'Approved references', description: null, access_classification: 'restricted', status: 'active', corpus_version: 1 }]);
      if (url.includes('/documents?')) return json([]);
      return json([]);
    });
    vi.stubGlobal('fetch', fetchMock);
    mount('/app/documents');
    expect(await screen.findByRole('heading', { name: 'Documents' })).toBeInTheDocument();
    expect(await screen.findByText('No documents found')).toBeInTheDocument();
    const urls = fetchMock.mock.calls.map(([url]) => String(url));
    expect(urls.some((url) => url.endsWith('/knowledge-bases'))).toBe(true);
    expect(urls.some((url) => url.includes('/documents?'))).toBe(true);
    expect(urls.some((url) => /chat|analytics|conversations/.test(url))).toBe(false);
  });

  it('uploads a selected reference as multipart data with cookie CSRF and hospital scope', async () => {
    document.cookie = 'csrf_token=csrf-value';
    const documentAccount = { ...account, memberships: [{ ...account.memberships[0]!, permissions: ['knowledge_base.read', 'knowledge_base.manage', 'document.read', 'document.manage'] }] };
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/auth/me')) return json(documentAccount);
      if (url.endsWith('/platform/hospitals')) return json({ detail: 'Forbidden' }, 403);
      if (url.endsWith('/knowledge-bases')) return json([{ id: 'kb-1', name: 'Approved references', description: null, access_classification: 'restricted', status: 'active', corpus_version: 1 }]);
      if (url.includes('/documents?')) return json([]);
      if (url.endsWith('/documents') && init?.method === 'POST') return json({ id: 'doc-1' });
      return json([]);
    });
    vi.stubGlobal('fetch', fetchMock);
    mount('/app/documents');
    expect(await screen.findByText('No documents found')).toBeInTheDocument();
    fireEvent.click(await screen.findByRole('button', { name: 'Upload document' }));
    fireEvent.change(screen.getByLabelText('Library'), { target: { value: 'kb-1' } });
    const file = new File(['approved reference bytes'], 'reference.txt', { type: 'text/plain' });
    fireEvent.change(screen.getByLabelText(/File \(PDF/), { target: { files: [file] } });
    const submit = screen.getByRole('button', { name: 'Upload for processing' });
    expect(submit).toBeEnabled();
    fireEvent.submit(submit.closest('form')!);
    await waitFor(() => expect(fetchMock.mock.calls.some(([url, init]) => String(url).endsWith('/documents') && init?.method === 'POST')).toBe(true));
    const uploadCall = fetchMock.mock.calls.find(([url, init]) => String(url).endsWith('/documents') && init?.method === 'POST');
    expect(uploadCall?.[1]?.body).toBeInstanceOf(FormData);
    expect(new Headers(uploadCall?.[1]?.headers).get('Content-Type')).toBeNull();
    expect(new Headers(uploadCall?.[1]?.headers).get('X-CSRF-Token')).toBe('csrf-value');
    expect(new Headers(uploadCall?.[1]?.headers).get('X-Hospital-ID')).toBe('hospital-1');
  });

  it('completes the cookie-backed login handoff without writing browser storage', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/auth/login')) return json({ status: 'authenticated' });
      if (url.endsWith('/auth/me')) return json(account);
      if (url.endsWith('/platform/hospitals')) return json({ detail: 'Forbidden' }, 403);
      return json([]);
    });
    vi.stubGlobal('fetch', fetchMock);
    const localStorageSet = vi.spyOn(Storage.prototype, 'setItem');
    mount('/login');
    fireEvent.change(screen.getByLabelText('Work email'), { target: { value: 'doctor@hospital.test' } });
    fireEvent.change(screen.getByPlaceholderText('Enter your password'), { target: { value: 'correct horse battery staple' } });
    fireEvent.click(screen.getByRole('button', { name: /Sign in/ }));
    expect(await screen.findByText('Start with trusted knowledge.')).toBeInTheDocument();
    expect(fetchMock.mock.calls[0]?.[1]).toMatchObject({ credentials: 'include' });
    expect(localStorageSet).not.toHaveBeenCalled();
    localStorageSet.mockRestore();
  });

  it('sends the selected hospital header after switching workspaces', async () => {
    const twoHospitals = { ...account, memberships: [{ ...account.memberships[0]!, permissions: [...account.memberships[0]!.permissions, 'hospital.read'] }, { ...account.memberships[0]!, hospital_id: 'hospital-2', hospital_name: 'Lakeside Clinic', permissions: [...account.memberships[0]!.permissions, 'hospital.read'] }] };
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/auth/me')) return json(twoHospitals);
      if (url.endsWith('/platform/hospitals')) return json({ detail: 'Forbidden' }, 403);
      if (url.endsWith('/hospitals/current')) return json({ id: 'hospital-2', name: 'Lakeside Clinic', status: 'active' });
      return json([]);
    });
    vi.stubGlobal('fetch', fetchMock);
    mount('/app/settings/hospital');
    expect(await screen.findByRole('heading', { name: 'Hospital profile' })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Select hospital'), { target: { value: 'hospital-2' } });
    expect((await screen.findAllByText('Lakeside Clinic')).length).toBeGreaterThan(0);
    const currentHospitalRequest = fetchMock.mock.calls.filter(([url]) => String(url).endsWith('/hospitals/current')).at(-1);
    expect(new Headers(currentHospitalRequest?.[1]?.headers).get('X-Hospital-ID')).toBe('hospital-2');
  });

  it('revokes a non-current session through the session API', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/auth/me')) return json(account);
      if (url.endsWith('/auth/sessions')) return json([{ id: 'session-old', created_at: '2026-01-01T00:00:00Z', last_seen_at: '2026-01-02T00:00:00Z', expires_at: '2026-02-01T00:00:00Z', user_agent: 'Test browser', current: false }]);
      if (url.endsWith('/platform/hospitals')) return json({ detail: 'Forbidden' }, 403);
      return new Response(null, { status: 204 });
    });
    vi.stubGlobal('fetch', fetchMock);
    mount('/app/profile');
    expect(await screen.findByText('Test browser')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Revoke' }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([url, init]) => String(url).endsWith('/auth/sessions/session-old') && init?.method === 'DELETE')).toBe(true));
  });

  it('uses the authenticated logout endpoint and returns to sign in', async () => {
    document.cookie = 'csrf_token=csrf-value';
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/auth/me')) return json(account);
      if (url.endsWith('/platform/hospitals')) return json({ detail: 'Forbidden' }, 403);
      return json({ status: 'logged_out' });
    });
    vi.stubGlobal('fetch', fetchMock);
    mount();
    await screen.findByText('Start with trusted knowledge.');
    fireEvent.click(screen.getByTitle('Sign out'));
    expect(await screen.findByRole('heading', { name: 'Sign in to your workspace' })).toBeInTheDocument();
    const logoutCall = fetchMock.mock.calls.find(([url]) => String(url).endsWith('/auth/logout'));
    expect(logoutCall?.[1]?.method).toBe('POST');
    expect(new Headers(logoutCall?.[1]?.headers).get('X-CSRF-Token')).toBe('csrf-value');
  });
});
