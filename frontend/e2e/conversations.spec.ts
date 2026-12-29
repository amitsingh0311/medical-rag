import { expect, test } from '@playwright/test';

test('save, continue, reopen and delete a conversation', async ({ page, context }) => {
  await context.addCookies([{ name: 'csrf_token', value: 'test', url: 'http://127.0.0.1:5173' }]);
  const membership = { hospital_id: 'h', hospital_name: 'Northside', status: 'active',
    roles: ['doctor'], permissions: ['chat.use', 'knowledge_base.read'] };
  const turns: { message_id: string; question: string; claims: { chunk_id: string; quote: string }[];
    citations: {chunk_id: string; document_title: string; version_number: number}[] }[] = [];
  await page.route('**/api/v1/**', async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const summary = { id: 'thread', updated_at: '2026-01-10T12:00:00Z',
      expires_at: '2030-01-17T12:00:00Z', count: turns.length };
    if (path.endsWith('/auth/me')) return route.fulfill({ json: {
      id: 'doctor', email: 'doctor@example.test', status: 'active', memberships: [membership],
    } });
    if (path.endsWith('/knowledge-bases')) return route.fulfill({ json: [
      { id: 'kb', name: 'Public examples', status: 'active', corpus_version: 1 },
    ] });
    if (path.endsWith('/conversations/search')) {
      expect(route.request().postDataJSON()).toEqual({ query: 'missing' });
      return route.fulfill({ json: [] });
    }
    if (path.endsWith('/conversations')) return route.fulfill({ json: turns.length ? [summary] : [] });
    if (path.endsWith('/conversations/thread')) {
      if (request.method() === 'DELETE') {
        expect(request.headers()['x-csrf-token']).toBe('test');
        turns.length = 0;
        return route.fulfill({ status: 204 });
      }
      return route.fulfill({ json: { ...summary, knowledge_base_ids: ['kb'], turns } });
    }
    if (path.endsWith('/chat')) {
      const body = request.postDataJSON();
      expect(body.knowledge_base_ids).toEqual(['kb']);
      if (turns.length) expect(body.conversation_id).toBe('thread');
      else expect(body.save_history).toBe(true);
      const turn = { message_id: String(turns.length), question: body.question,
        claims: [{ chunk_id: 'c', quote: 'Training location is upstairs.' }],
        citations: [{ chunk_id: 'c', document_title: 'Schedule', version_number: 1 }] };
      turns.push(turn);
      return route.fulfill({ json: { ...turn, status: 'answered', conversation_id: 'thread' } });
    }
    return route.fulfill({ status: 403, json: {detail: 'Forbidden'} });
  });
  await page.goto('/app/chat');
  await page.getByLabel(/Public examples/).check();
  await page.getByLabel(/Save answered/).check();
  await page.getByLabel('Your question').fill('Where is training?');
  await page.getByRole('button', { name: 'Ask question' }).click();
  await expect(page.getByText('Training location is upstairs.')).toBeVisible();
  await expect(page.getByLabel(/Public examples/)).toBeDisabled();
  await page.getByLabel('Your question').fill('And tomorrow?');
  await page.getByRole('button', { name: 'Ask question' }).click();
  await expect(page.getByText('Training location is upstairs.')).toHaveCount(2);
  await page.goto('/app/history');
  await page.getByLabel('Search saved questions').fill('missing');
  await page.getByRole('button', { name: 'Search', exact: true }).click();
  await expect(page.getByText('No matching conversations.')).toBeVisible();
  await page.getByText('Clear search').click();
  await page.getByRole('button', { name: /2 answers/ }).click();
  await expect(page.getByRole('heading', { name: 'And tomorrow?' })).toBeVisible();
  page.once('dialog', (dialog) => dialog.accept());
  await page.getByRole('button', { name: /Delete conversation/ }).click();
  await expect(page.getByText('No saved conversations yet.')).toBeVisible();
  await expect(page.getByText('Training location is upstairs.')).toHaveCount(0);
});
