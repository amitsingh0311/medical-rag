import { expect, test } from '@playwright/test';

function samplePdf() {
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>',
    ...[6,7].map(i => '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 500 700] /Resources << /Font << /F1 5 0 R >> >> /Contents ' + i + ' 0 R >>'),
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    ...['Introduction', 'Training begins at noon.'].map(text => {
      const stream = 'BT /F1 15 Tf 40 600 Td (' + text + ') Tj ET\n';
      return '<< /Length ' + stream.length + ' >>\nstream\n' + stream + 'endstream';
    }),
  ];
  let pdf = '%PDF-1.4\n';
  let refs = 'xref\n0 8\n0000000000 65535 f \n';
  objects.forEach((object, i) => {
    refs += String(pdf.length).padStart(10, '0') + ' 00000 n \n';
    pdf += (i + 1) + ' 0 obj\n' + object + '\nendobj\n';
  });
  return pdf + refs + 'trailer\n<< /Size 8 /Root 1 0 R >>\nstartxref\n' + pdf.length + '\n%%EOF';
}

test('each excerpt links to its own server-resolved source', async ({ page, context }) => {
  await context.addCookies([{ name: 'csrf_token', value: 'test', url: 'http://127.0.0.1:5173' }]);
  const membership = {
    hospital_id: 'hospital-a', hospital_name: 'Northside', status: 'active',
    roles: ['doctor'], permissions: ['chat.use', 'knowledge_base.read', 'hospital.read', 'document.read'],
  };
  const claims = [
    { chunk_id: 'a', quote: 'Training begins at noon.' },
    { chunk_id: 'b', quote: 'The training room is upstairs.' },
  ];
  await page.route('**/api/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/auth/me')) return route.fulfill({ json: {
      id: 'doctor', email: 'doctor@example.test', status: 'active', memberships: [membership],
    } });
    if (path.endsWith('/knowledge-bases')) return route.fulfill({ json: [
      { id: 'kb', name: 'Public examples', status: 'active', corpus_version: 1 },
    ] });
    if (path.endsWith('/chat/sources/a')) return route.fulfill({ json: {
      document_id: 'doc', version_number: 1, page_number: 2, text: claims[0].quote, pdf: true,
    } });
    if (path.endsWith('/versions/1/content')) return route.fulfill({ contentType: 'application/pdf', body: samplePdf() });
    if (path.endsWith('/feedback')) {
      expect(route.request().postDataJSON()).toEqual({ token: 'receipt', category: 'missing', comment: 'Missing time zone' });
      return route.fulfill({ status: 204 });
    }
    if (path.endsWith('/chat')) return route.fulfill({ json: {
      status: 'answered', feedback_token: 'receipt', message_id: 'msg', claims, answer: claims.map((c) => c.quote).join(' '),
      citations: claims.map((c) => ({
        chunk_id: c.chunk_id, document_id: 'doc', page_number: 2, document_title: 'Handbook ' + c.chunk_id, version_number: 1,
      })),
      safety: { warnings: [] }, limitations: [], metadata: { latency_ms: 10, retrieved_count: 2 },
    } });
    return route.fulfill({ status: 403, json: { detail: 'Forbidden' } });
  });
  await page.goto('/app/chat');
  await page.getByLabel(/Public examples/).check();
  await page.getByLabel('Your question').fill('When and where is training?');
  await page.getByRole('button', { name: 'Ask question' }).click();
  await page.getByRole('button', { name: 'Not helpful' }).click();
  await page.getByLabel('Reason').selectOption('missing');
  await page.getByLabel('Optional comment').fill('Missing time zone');
  await page.getByRole('button', { name: 'Send feedback' }).click();
  await expect(page.getByText(/Feedback received/)).toBeVisible();
  for (const [index, claim] of claims.entries()) {
    await page.getByText(claim.quote).getByRole('link').click();
    await expect(page.locator('.chat-citation:target')).toContainText('Handbook ' + claim.chunk_id);
    await expect(page.locator('#chat-source-' + (index + 1))).toBeFocused();
  }
  await page.locator('#chat-source-1').getByText('Preview source').click();
  await expect(page.locator('.source-passage mark')).toHaveText(claims[0].quote);
  await expect(page.locator('.pdf-text mark')).toBeVisible({ timeout: 15000 });
  await page.getByLabel('Previous page').click();
  await expect(page.getByText('Page 1 of 2')).toBeVisible();
  await page.getByText('Cited page').click();
  await expect(page.locator('.pdf-text mark')).toHaveText(claims[0].quote);
  await page.getByLabel('Close preview').click();
  await page.locator('#chat-source-2').getByText('Preview source').click();
  await expect(page.getByText(/Source unavailable or changed/)).toBeVisible();
});
