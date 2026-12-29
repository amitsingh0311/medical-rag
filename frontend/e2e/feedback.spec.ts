import { expect, test } from '@playwright/test';

test('reviewer can approve a separate regression question and export cases', async ({ page, context }) => {
  await context.addCookies([{ name: 'csrf_token', value: 'test', url: 'http://127.0.0.1:5173' }]);
  let state = 'open';
  const testCase = { question: 'Where is training held?', expected_status: 'abstained', expected_quote: '' };
  await page.route('**/api/v1/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/auth/me')) return route.fulfill({ json: {
      id: 'admin', email: 'reviewer@example.test', status: 'active',
      memberships: [{ hospital_id: 'a', hospital_name: 'Northside', status: 'active',
        roles: ['hospital_admin'], permissions: ['feedback.review', 'hospital.read'] }],
    } });
    if (path.endsWith('/feedback')) return route.fulfill({ json: {
      totals: [{ state, n: 1, category: 'missing', outcome: 'abstained', week: '2026-12-28' }],
      items: [{ message_id: 'msg', created_at: '2026-12-29', category: 'missing', state,
        outcome: 'abstained', comment: 'No location', can_review: true }],
    } });
    if (path.endsWith('/feedback/msg')) {
      expect(route.request().postDataJSON()).toEqual({ resolution: 'Missing schedule', test_case: testCase });
      state = 'approved';
      return route.fulfill({ status: 204 });
    }
    if (path.endsWith('/feedback/cases')) return route.fulfill({ json: [testCase] });
    return route.fulfill({ status: 403, json: { detail: 'Forbidden' } });
  });
  await page.goto('/app/feedback');
  await expect(page.getByText('No location')).toBeVisible();
  const download = page.getByRole('button', { name: 'Download reviewed cases' });
  await expect(download).toBeDisabled();
  await page.getByText('Review report').click();
  await page.getByLabel('Resolution').fill('Missing schedule');
  await page.getByLabel('Create a reviewed regression case').check();
  await page.getByLabel('Test question').fill(testCase.question);
  await page.getByRole('button', { name: 'Approve test case' }).click();
  await expect(page.getByText('approved', { exact: true })).toBeVisible();
  const file = page.waitForEvent('download');
  await download.click();
  expect((await file).suggestedFilename()).toBe('reviewed-cases.json');
});
