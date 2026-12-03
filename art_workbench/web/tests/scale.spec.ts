import { expect, test } from '@playwright/test';
import { execFile, spawn } from 'node:child_process';
import { mkdtemp, realpath, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { promisify } from 'node:util';

const exec = promisify(execFile);
const repo = resolve(import.meta.dirname, '../../..');
const python = process.env.ART_WORKBENCH_PYTHON
  ?? join(repo, '.venv-art', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const scale = 1248;
const pageSize = 60;

async function runTempServer() {
  const temp = await mkdtemp(join(tmpdir(), 'art-scale-'));
  const child = spawn(python, ['-X', 'utf8', '-m', 'art_workbench', 'serve', '--data-root', join(temp, 'data'), '--port', '0'],
    { cwd: repo, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
  let stderr = '';
  child.stderr.setEncoding('utf8').on('data', (data) => { stderr = (stderr + data).slice(-8192); });
  const closed = new Promise<void>((done) => child.once('close', () => done()));
  const stop = async () => {
    if (child.exitCode === null && child.signalCode === null) child.kill();
    await closed;
    const actual = await realpath(temp);
    const parent = await realpath(tmpdir());
    if (dirname(actual) === parent && basename(actual).startsWith('art-scale-')) await rm(actual, { recursive: true });
  };
  try {
    const reader = createInterface({ input: child.stdout });
    const origin = await new Promise<string>((done, fail) => {
      const timer = setTimeout(() => fail(new Error('Startup timed out: ' + stderr)), 15_000);
      reader.once('line', (line) => {
        clearTimeout(timer);
        /^http:\/\/127\.0\.0\.1:\d+$/.test(line) ? done(line) : fail(new Error('Expected a localhost URL'));
      });
      child.once('error', (e) => { clearTimeout(timer); fail(e); });
      child.once('exit', () => { clearTimeout(timer); fail(new Error('Startup failed: ' + stderr)); });
    });
    return { origin, stop };
  } catch (error) {
    await stop();
    throw error;
  }
}

async function fixtures(): Promise<Buffer[]> {
  // Small deterministic PNGs to exercise the real import API without spending
  // time generating, copying or transmitting private project media.
  const { stdout } = await exec(python, ['-X', 'utf8', '-c', [
    'import base64,io,json',
    'from PIL import Image, ImageDraw',
    'files=[]',
    'for i in range(16):',
    ' im=Image.new("RGBA",(64,64),(22,28,43,255))',
    ' draw=ImageDraw.Draw(im)',
    ' draw.rectangle((8+i%7,12,55,53),outline=(i*13,220,164,255),width=3)',
    ' draw.line((10,53,49,14+i),fill=(241,191,i*11,255),width=2)',
    ' out=io.BytesIO()',
    ' im.save(out,format="PNG")',
    ' files.append(base64.b64encode(out.getvalue()).decode())',
    'print(json.dumps(files))',
  ].join('\n')], { cwd: repo, windowsHide: true, encoding: 'utf8', timeout: 15_000 });
  return (JSON.parse(stdout) as string[]).map((s) => Buffer.from(s, 'base64'));
}

async function seed(origin: string, images: Buffer[]) {
  const bootstrap = await fetch(origin + '/api/v2/bootstrap').then((r) => r.json()) as {
    store_epoch: string; write_token: string;
  };
  const auth = { 'X-Workbench-Token': bootstrap.write_token, 'X-Workspace-Epoch': bootstrap.store_epoch };
  const response = await fetch(origin + '/api/v2/projects', {
    method: 'POST', headers: { ...auth, 'Content-Type': 'application/json', 'Idempotency-Key': 'scale-create-project' },
    body: JSON.stringify({ title: '规模验收 · 本机素材' }),
  });
  if (!response.ok) throw new Error('Project setup failed: ' + response.status);
  const project = (await response.json() as { id: string }).id;
  const imports = origin + '/api/v2/projects/' + project + '/imports';
  const add = async (name: string, index: number) => {
    const result = await fetch(imports, {
      method: 'POST', headers: { ...auth, 'Content-Type': 'image/png',
        'X-File-Name': encodeURIComponent(name), 'Idempotency-Key': 'scale-fixture-' + index },
      body: new Uint8Array(images[index % images.length]),
    });
    if (!result.ok) throw new Error('Import failed for ' + name + ': ' + result.status + ' ' + await result.text());
    return (await result.json() as { asset_id: string }).asset_id;
  };
  const start = performance.now();
  let next = 0;
  await Promise.all(Array.from({ length: 4 }, async () => {
    for (;;) {
      const index = next++;
      if (index >= scale) return;
      await add('资料-' + String(index).padStart(4, '0') + '.png', index);
    }
  }));
  const seedMs = Math.round(performance.now() - start);
  const snapshot = await fetch(origin + '/api/v2/projects/' + project + '/workbench');
  const serialized = await snapshot.text();
  expect((JSON.parse(serialized) as { assets: unknown[] }).assets).toHaveLength(scale);
  return { project, imports, add, seedMs, snapshotBytes: Buffer.byteLength(serialized) };
}

test('real 1248-item collection: held selection, bounded pages, responsive draft and elapsed feedback', async ({ page }, info) => {
  test.skip(process.env.ART_WORKBENCH_SCALE !== '1', 'Opt-in local scale run; seeds 1,248 actual assets.');
  test.setTimeout(150_000);
  const app = await runTempServer();
  const pageErrors: string[] = [];
  const outside: string[] = [];
  page.on('pageerror', (error) => pageErrors.push(error.message));
  page.on('request', (request) => {
    const url = new URL(request.url());
    if (['http:', 'https:'].includes(url.protocol) && url.origin !== app.origin) outside.push(url.origin);
  });
  try {
    const images = await fixtures();
    const data = await seed(app.origin, images);
    await page.setViewportSize({ width: 1366, height: 768 });
    await page.addInitScript(() => {
      const scope = window as Window & { artworkColdMs?: number; artworkClickSamples?: number[] };
      const ready = new MutationObserver(() => {
        if (document.querySelector('.asset-grid [data-asset-id]') && document.querySelector('.collection-toolbar input')) {
          scope.artworkColdMs = performance.now();
          ready.disconnect();
        }
      });
      ready.observe(document, { childList: true, subtree: true });
      const samples: number[] = [];
      scope.artworkClickSamples = samples;
      let active: { id: string; start: number } | undefined;
      document.addEventListener('pointerdown', (e) => {
        const target = (e.target as HTMLElement).closest<HTMLElement>('[data-asset-id]');
        if (target?.dataset.assetId) active = { id: target.dataset.assetId, start: performance.now() };
      }, true);
      new MutationObserver(() => {
        if (!active) return;
        const selected = document.querySelector('[data-asset-id="' + CSS.escape(active.id) + '"]');
        if (selected?.getAttribute('aria-selected') === 'true' || selected?.hasAttribute('data-selected')) {
          samples.push(performance.now() - active.start);
          active = undefined;
        }
      }).observe(document, { subtree: true, childList: true, attributes: true, attributeFilter: ['data-selected', 'aria-selected'] });
    });
    await page.goto(app.origin + '/#view=library&project=' + data.project);
    const grid = page.getByRole('grid', { name: '项目作品' });
    const rows = grid.getByRole('row');
    await expect(rows).toHaveCount(pageSize);
    await expect(rows.first().locator('img')).toHaveAttribute('src', /\?preview=320$/);
    await expect(page.getByText(/第\s*1\s*\/\s*21\s*页.*1248\s*项/)).toBeVisible();
    const coldMs = await page.evaluate(() => Math.round((window as Window & { artworkColdMs?: number }).artworkColdMs ?? -1));
    expect(coldMs).toBeGreaterThan(0);
    for (let i = 0; i < 24; i++) await rows.nth(i % 2).click();
    const samples = (await page.evaluate(() => (window as Window & { artworkClickSamples?: number[] }).artworkClickSamples ?? [])).sort((a, b) => a - b);
    expect(samples.length).toBeGreaterThanOrEqual(20);
    const p95 = Math.round(samples[Math.ceil(samples.length * .95) - 1] * 10) / 10;

    await page.getByRole('button', { name: '下一页', exact: true }).click();
    await expect(page.getByText(/第\s*2\s*\/\s*21\s*页/)).toBeVisible();
    await expect(page.getByText(/1\s*项已选/)).toBeVisible();
    const pageTwoId = await rows.first().getAttribute('data-asset-id');
    await rows.first().dblclick();
    await expect(page.getByRole('heading', { name: '裁切' })).toBeVisible();
    await page.getByLabel('左侧（px）').fill('3');
    const sizes = [1366, 1360, 1359, 1100, 1099, 1024, 900, 899, 390];
    const layout: { width: number; scroll_width: number }[] = [];
    for (const width of sizes) {
      await page.setViewportSize({ width, height: 768 });
      await expect(page.getByLabel('左侧（px）')).toHaveValue('3');
      await expect(page.getByRole('button', { name: '生成候选' })).toBeVisible();
      const scroll_width = await page.evaluate(() => document.documentElement.scrollWidth);
      expect(scroll_width).toBe(width);
      layout.push({ width, scroll_width });
    }
    await page.setViewportSize({ width: 1366, height: 768 });
    await page.goBack();
    await expect(rows.first()).toHaveAttribute('data-asset-id', pageTwoId!);
    await expect(page.getByText(/第\s*2\s*\/\s*21\s*页/)).toBeVisible();
    await page.getByRole('button', { name: '上一页', exact: true }).click();
    const filter = page.getByRole('textbox', { name: '筛选作品' });
    await filter.fill('资料-00');
    await expect(page.getByText(/第\s*1\s*\/\s*2\s*页.*100\s*项/)).toBeVisible();
    await rows.first().click();
    await rows.first().press('Control+a');
    await expect(page.getByText(/100\s*项已选/)).toBeVisible();
    await data.add('资料-00-后台新增.png', scale);
    await expect(page.getByText(/101\s*项/).filter({ hasNotText: '已选' }).first()).toBeVisible({ timeout: 10_000 });
    await expect(page.getByText(/100\s*项已选/)).toBeVisible();
    await expect(rows).toHaveCount(pageSize);
    await expect(page.getByText(/101\s*项已选/)).toHaveCount(0);
    await filter.fill('');
    await rows.first().click();
    await rows.first().press('Space');
    await expect(page.getByRole('dialog', { name: '作品快速预览' })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog', { name: '作品快速预览' })).toBeHidden();
    const focusRestored = await rows.first().evaluate((row) => row === document.activeElement || row.contains(document.activeElement));

    // Delay only transport; the actual server still records an actual import.
    let send: (() => void) | undefined;
    const hold = new Promise<void>((done) => { send = done; });
    await page.route(data.imports, async (route) => {
      await hold;
      await route.continue();
    }, { times: 1 });
    const start = performance.now();
    await page.getByLabel('导入素材文件').setInputFiles({ name: '延迟回执.png', mimeType: 'image/png', buffer: images[0] });
    const working = page.getByRole('button', { name: /正在导入/ });
    await expect(working).toBeVisible();
    const actionMs = Math.round(performance.now() - start);
    try {
      await new Promise<void>((done) => setTimeout(done, 1250));
      await expect(working).toBeVisible();
    } finally { send?.(); }
    await expect(page.getByText('已导入 1 项。')).toBeVisible();
    expect(outside).toEqual([]);
    expect(pageErrors).toEqual([]);
    const results = {
      asset_count: scale, unique_small_pngs: images.length, page_rows: pageSize,
      seed_http_requests: scale, seed_ms: data.seedMs, full_snapshot_bytes: data.snapshotBytes,
      cold_navigation_to_first_interactive_rows_ms: coldMs,
      selection_dom_ms: { samples: samples.length, p95, max: Math.round(samples.at(-1)! * 10) / 10 },
      delayed_import: { transport_held_ms: 1250, busy_visible_after_playwright_action_ms: actionMs },
      preview_escape_focus_restored: focusRestored,
      layout,
    };
    const metrics = info.outputPath('scale-measurements.json');
    await writeFile(metrics, JSON.stringify(results, null, 2));
    await info.attach('scale-measurements', { path: metrics, contentType: 'application/json' });
    console.log(JSON.stringify(results));
    await page.screenshot({ path: info.outputPath('scale-desktop.png') });
  } finally { await app.stop(); }
});
