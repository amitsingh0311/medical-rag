import { expect, test } from '@playwright/test';

test('hospital analytics distinguish missing data, partial usage and access loss', async ({ page }) => {
  const timing = { mean_ms: 43, p95_ms: 58, count: 2 };
  const empty = { mean_ms: null, p95_ms: null, count: 0 };
  let snapshot = 'empty';
  await page.route('**/api/v1/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/auth/me')) return route.fulfill({ json: {
      id: 'admin', email: 'admin@example.test', status: 'active',
      memberships: [{ hospital_id: 'a', hospital_name: 'Northside', status: 'active',
        roles: ['hospital_admin'], permissions: ['hospital.settings.manage', 'hospital.read'] }],
    } });
    if (path.endsWith('/operations') && snapshot !== 'denied') {
      expect(route.request().headers()['x-hospital-id']).toBe('a');
      const hasData = snapshot === 'partial';
      return route.fulfill({ json: {
        budget: {day:'2026-12-29',daily:123,monthly:456,unconfirmed:10,daily_limit:20000,
          monthly_limit:300000,request_limit:8000,members:{'member-id':456}},
        requests: hasData ? timing : empty, client_errors: 0, server_errors: 0, chats: hasData ? 2 : 0,
        outcomes: hasData ? { abstained: 1, answered: 1 } : {}, mean_chunks: null,
        cache: { embedding: {}, answer: {} }, rerank_fallbacks: 0,
        stages: hasData ? { retrieval: timing } : {},
        provider_calls: hasData ? 2 : 0, provider_failures: 0, token_reports: 0,
        savings: { calls: 2, cost_reports: 1, token_reports: 1, tokens: 45, cost: 0.001 },
        cost_reports: hasData ? 1 : 0, tokens: null, cost: hasData ? 0.002 : null,
        database_ms: 4, redis_ms: null, jobs: {}, queue: empty, processing: empty, audit: [],
        recent: hasData ? [{ id: 'trace-example', status: 200, ms: 60, stages: { retrieval: 40 } }] : [],
      } });
    }
    return route.fulfill({ status: 403, json: { detail: 'Forbidden' } });
  });
  await page.goto('/app/analytics');
  await expect(page.getByText('No recorded RAG stages yet.')).toBeVisible();
  await expect(page.getByText('Unknown', { exact: true })).toHaveCount(2);
  await page.getByText('Monthly tokens by hospital membership').click();
  await expect(page.getByText('member-id')).toBeVisible();
  snapshot = 'partial';
  await page.getByRole('button', { name: 'Refresh' }).click();
  await expect(page.getByText('50.0%', { exact: true })).toBeVisible();
  await expect(page.getByText('1 of 2 calls reported', {exact: true})).toBeVisible();
  await expect(page.getByText(/Estimated provider cost avoided/)).toContainText('$0.001000');
  await expect(page.getByText('$0.002000')).toBeVisible();
  await page.getByText(/Recent chat traces/).click();
  await expect(page.getByText('trace-example')).toBeVisible();
  snapshot = 'denied';
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
  await page.getByRole('button', { name: 'Refresh' }).click();
  await expect(page.getByText(/Analytics unavailable/)).toBeVisible();
  await expect(page.getByText('trace-example')).toHaveCount(0);
  await expect(page.getByText('member-id')).toHaveCount(0);
});
