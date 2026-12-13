import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from './api';

afterEach(() => { vi.unstubAllGlobals(); document.cookie = 'csrf_token=; max-age=0'; });

describe('cookie API client', () => {
  it('includes credentials, selected hospital scope, and the CSRF cookie on writes', async () => {
    document.cookie = 'csrf_token=csrf-value';
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => new Response(JSON.stringify({ status: 'ok' }), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    await api('/users/invite', { method: 'POST', body: JSON.stringify({ email: 'a@hospital.test' }) }, 'hospital-123');
    const [, options] = fetchMock.mock.calls[0]!;
    const headers = new Headers(options?.headers);
    expect(options?.credentials).toBe('include');
    expect(headers.get('X-Hospital-ID')).toBe('hospital-123');
    expect(headers.get('X-CSRF-Token')).toBe('csrf-value');
  });

  it('does not attach the CSRF header to read-only requests', async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => new Response(JSON.stringify([]), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    await api('/auth/me');
    const [, options] = fetchMock.mock.calls[0]!;
    expect(new Headers(options?.headers).has('X-CSRF-Token')).toBe(false);
  });

  it('extracts the safe message and request ID from the API error envelope', async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => new Response(JSON.stringify({ error: { code: 'INTERNAL_ERROR', message: 'An unexpected error occurred.', request_id: 'request-123', details: [] } }), { status: 500 }));
    vi.stubGlobal('fetch', fetchMock);
    await expect(api('/auth/me')).rejects.toMatchObject({ message: 'An unexpected error occurred.', status: 500, requestId: 'request-123' });
  });
});
