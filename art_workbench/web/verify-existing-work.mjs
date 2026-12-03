// Actual Edge review of an existing external work: no seed or model calls.
import { chromium, expect } from '@playwright/test';
import { writeFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import { resolve } from 'node:path';

let stdin = '';
for await (const chunk of process.stdin) stdin += chunk;
const data = JSON.parse(stdin);
const browser = await chromium.launch({ channel: 'msedge', headless: true, chromiumSandbox: true });
try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, acceptDownloads: true });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(data.origin + '/#' + new URLSearchParams({
    project: data.project_id, view: 'review', asset: data.asset_id, version: data.version_id,
  }));
  await expect(page.getByRole('region', { name: '审阅' })).toBeVisible();
  for (const side of ['source', 'candidate']) {
    const pane = page.locator('[data-pane=' + side + ']');
    await pane.locator('.timeline select').selectOption('hit_north');
    await pane.getByLabel('序列帧').fill('2');
    await expect(pane.locator('img')).toHaveAttribute('src', /clips\/hit_north\/frames\/0002.png/);
    await expect(pane).toContainText('3 / 6 帧');
  }
  await page.screenshot({ path: resolve(data.output, 'external-exact-frame-review.png') });
  await page.getByText('评审与局部返工', { exact: true }).click();
  await page.getByLabel('评审结论').selectOption('adoptable');
  await page.getByLabel('具体反馈').fill('Edge 技术复查：背向受击第3帧可播放，对照原版；艺术可用性仍待独立人审。');
  await page.getByRole('button', { name: '保存这版评审' }).click();
  await expect(page.getByText('已保存评审；采用和重新制作由各自操作决定。')).toBeVisible();
  await page.getByRole('button', { name: '采用当前版本', exact: true }).click();
  await expect(page.getByRole('button', { name: '已采用当前版本', exact: true })).toBeDisabled();
  const delivery = await page.request.get(data.origin + '/api/v2/deliveries/' + data.delivery.id + '/download');
  expect(delivery.ok()).toBeTruthy();
  const raw = await delivery.body();
  const digest = createHash('sha256').update(raw).digest('hex');
  expect(digest).toBe(data.delivery.sha256);
  await writeFile(resolve(data.output, 'external-fixed-delivery.zip'), raw);
  expect(errors).toEqual([]);
  await writeFile(resolve(data.output, 'browser-report.json'), JSON.stringify({
    passed: true, external_work_id: data.work_id, version_id: data.version_id,
    displayed_clip: 'hit_north', displayed_frame: 3, adopted: true,
    downloaded_sha256: digest, page_errors: errors,
  }, null, 2));
} finally {
  await browser.close();
}
