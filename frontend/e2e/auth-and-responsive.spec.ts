import { expect, test } from '@playwright/test';

test('login, recovery, invitation, and reset screens are keyboard accessible', async ({ page }) => {
  await page.goto('/login');
  await expect(page.getByRole('heading', { name: 'Sign in to your workspace' })).toBeVisible();
  await page.keyboard.press('Tab');
  await expect(page.getByLabel('Work email')).toBeFocused();
  await page.getByRole('link', { name: 'Forgot password?' }).click();
  await expect(page.getByRole('heading', { name: 'Reset your password' })).toBeVisible();
  await page.goto('/accept-invitation#token=invalid-but-long-enough-token');
  await expect(page.getByRole('heading', { name: 'Set up your account' })).toBeVisible();
  await page.goto('/reset-password#token=invalid-but-long-enough-token');
  await expect(page.getByRole('heading', { name: 'Choose a new password' })).toBeVisible();
});

test('auth screens fit a tablet viewport without horizontal overflow', async ({ page }) => {
  await page.setViewportSize({ width: 768, height: 900 });
  await page.goto('/login');
  await expect(page.getByRole('heading', { name: 'Sign in to your workspace' })).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
  expect(overflow).toBe(false);
});

test('invitation acceptance and password reset submit the single-use token to the existing endpoints', async ({ page }) => {
  const submissions: { path: string; body: Record<string, string> }[] = [];
  await page.route('**/api/v1/auth/accept-invitation', async (route) => {
    submissions.push({ path: new URL(route.request().url()).pathname, body: route.request().postDataJSON() as Record<string, string> });
    await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify({ status: 'account_activated', message: 'Invitation accepted.' }) });
  });
  await page.route('**/api/v1/auth/reset-password', async (route) => {
    submissions.push({ path: new URL(route.request().url()).pathname, body: route.request().postDataJSON() as Record<string, string> });
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ status: 'password_reset' }) });
  });
  await page.goto('/accept-invitation#token=long-invitation-token-contract-check-123456789');
  await page.getByLabel('New password').fill('long-secure-password-123');
  await page.getByLabel('Confirm password').fill('long-secure-password-123');
  await page.getByRole('button', { name: 'Accept invitation' }).click();
  await expect(page.getByRole('heading', { name: 'Your account is ready' })).toBeVisible();
  await page.goto('/reset-password#token=long-reset-token-contract-check-123456789');
  await page.getByLabel('New password').fill('another-secure-password-456');
  await page.getByLabel('Confirm password').fill('another-secure-password-456');
  await page.getByRole('button', { name: 'Update password' }).click();
  await expect(page.getByRole('heading', { name: 'Password updated' })).toBeVisible();
  expect(submissions).toEqual([
    { path: '/api/v1/auth/accept-invitation', body: { token: 'long-invitation-token-contract-check-123456789', password: 'long-secure-password-123' } },
    { path: '/api/v1/auth/reset-password', body: { token: 'long-reset-token-contract-check-123456789', password: 'another-secure-password-456' } },
  ]);
});

test('login, hospital switching, session revocation, and logout follow the cookie API contract', async ({ page, context }) => {
  await page.setViewportSize({ width: 1024, height: 768 });
  const memberships = [{ hospital_id: 'hospital-a', hospital_name: 'Northside', status: 'active', roles: ['doctor'], permissions: ['chat.use', 'hospital.read'] }, { hospital_id: 'hospital-b', hospital_name: 'Lakeside', status: 'active', roles: ['doctor'], permissions: ['chat.use', 'hospital.read'] }];
  const account = { id: 'user-a', email: 'doctor@hospital.test', status: 'active', memberships };
  const calls: { path: string; method: string; hospital?: string; csrf?: string }[] = [];
  await context.addCookies([{ name: 'csrf_token', value: 'browser-csrf-value', url: 'http://127.0.0.1:5173' }]);
  await page.route('**/api/v1/**', async (route) => {
    const request = route.request(); const url = new URL(request.url());
    calls.push({ path: url.pathname, method: request.method(), hospital: request.headers()['x-hospital-id'], csrf: request.headers()['x-csrf-token'] });
    if (url.pathname.endsWith('/auth/login')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ status: 'authenticated' }) });
    if (url.pathname.endsWith('/auth/me')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(account) });
    if (url.pathname.endsWith('/platform/hospitals')) return route.fulfill({ status: 403, contentType: 'application/json', body: JSON.stringify({ detail: 'Forbidden' }) });
    if (url.pathname.endsWith('/hospitals/current')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: 'hospital-b', name: 'Lakeside', status: 'active' }) });
    if (url.pathname.endsWith('/auth/sessions')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([{ id: 'old-session', created_at: '2026-01-01T00:00:00Z', last_seen_at: '2026-01-02T00:00:00Z', expires_at: '2027-01-01T00:00:00Z', user_agent: 'Test browser', current: false }]) });
    return route.fulfill({ status: 204, body: '' });
  });
  await page.goto('/login');
  await page.getByLabel('Work email').fill('doctor@hospital.test');
  await page.getByPlaceholder('Enter your password').fill('valid-password');
  await page.getByRole('button', { name: /Sign in/ }).click();
  await expect(page.getByText('Start with trusted knowledge.')).toBeVisible();
  await page.getByLabel('Select hospital').selectOption('hospital-b');
  await expect(page.getByRole('link', { name: 'Hospital settings' })).toBeVisible();
  await page.getByRole('link', { name: 'Hospital settings' }).click();
  await expect(page.getByRole('heading', { name: 'Hospital profile' })).toBeVisible();
  await expect.poll(() => calls.some((call) => call.path.endsWith('/hospitals/current') && call.hospital === 'hospital-b')).toBe(true);
  await page.getByRole('link', { name: 'Profile and security settings' }).click();
  await page.getByRole('button', { name: 'Revoke' }).click();
  await expect.poll(() => calls.some((call) => call.path.endsWith('/auth/sessions/old-session') && call.method === 'DELETE')).toBe(true);
  await page.getByTitle('Sign out').click();
  await expect(page.getByRole('heading', { name: 'Sign in to your workspace' })).toBeVisible();
  expect(calls.find((call) => call.path.endsWith('/auth/logout'))).toMatchObject({ method: 'POST', csrf: 'browser-csrf-value' });
});

test('document workspace stays responsive and uploads only to the selected hospital API', async ({ page, context }) => {
  await page.setViewportSize({ width: 768, height: 900 });
  await context.addCookies([{ name: 'csrf_token', value: 'document-csrf-value', url: 'http://127.0.0.1:5173' }]);
  const account = { id: 'user-a', email: 'manager@hospital.test', status: 'active', memberships: [{ hospital_id: 'hospital-a', hospital_name: 'Northside', status: 'active', roles: ['hospital_admin'], permissions: ['knowledge_base.read', 'knowledge_base.manage', 'document.read', 'document.manage'] }] };
  const calls: { path: string; method: string; hospital?: string; csrf?: string; contentType?: string }[] = [];
  await page.route('**/api/v1/**', async (route) => {
    const request = route.request(); const url = new URL(request.url());
    calls.push({ path: url.pathname, method: request.method(), hospital: request.headers()['x-hospital-id'], csrf: request.headers()['x-csrf-token'], contentType: request.headers()['content-type'] });
    if (url.pathname.endsWith('/auth/me')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(account) });
    if (url.pathname.endsWith('/platform/hospitals')) return route.fulfill({ status: 403, contentType: 'application/json', body: JSON.stringify({ detail: 'Forbidden' }) });
    if (url.pathname.endsWith('/knowledge-bases')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([{ id: 'kb-a', name: 'Approved references', description: null, access_classification: 'restricted', status: 'active', corpus_version: 1 }]) });
    if (url.pathname.endsWith('/documents') && request.method() === 'POST') return route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ id: 'doc-a' }) });
    if (url.pathname.includes('/documents')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([]) });
    return route.fulfill({ status: 204, body: '' });
  });
  await page.goto('/app/documents');
  await expect(page.getByRole('heading', { name: 'Documents', exact: true })).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
  expect(overflow).toBe(false);
  await page.getByRole('button', { name: 'Upload document' }).click();
  await page.getByLabel('Library').selectOption('kb-a');
  await page.getByLabel(/File \(PDF/).setInputFiles({ name: 'reference.txt', mimeType: 'text/plain', buffer: Buffer.from('approved reference body') });
  await page.getByRole('button', { name: 'Upload for processing' }).click();
  await expect.poll(() => calls.some((call) => call.path.endsWith('/documents') && call.method === 'POST')).toBe(true);
  expect(calls.find((call) => call.path.endsWith('/documents') && call.method === 'POST')).toMatchObject({ hospital: 'hospital-a', csrf: 'document-csrf-value' });
  expect(calls.find((call) => call.path.endsWith('/documents') && call.method === 'POST')?.contentType).toContain('multipart/form-data');
  expect(calls.some((call) => /\/chat|\/analytics|\/conversations/.test(call.path))).toBe(false);
});
