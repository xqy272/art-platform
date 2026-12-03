import { expect, test } from '@playwright/test';
import { execFile, spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdtemp, readFile, realpath, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { promisify } from 'node:util';

const repo = resolve(import.meta.dirname, '../../..');
const python = process.env.ART_WORKBENCH_PYTHON
  ?? join(repo, '.venv-art', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const source = join(repo, 'art_workbench', 'data', 'samples', 'lantern.png');
const exec = promisify(execFile);

async function localServer() {
  const root = await mkdtemp(join(tmpdir(), 'art-ui-'));
  // On Windows exercise the file users actually double-click, from another
  // directory. The other platforms don't run the Windows entry point.
  const settings: { windowsHide: boolean; stdio: ['ignore', 'pipe', 'pipe'] } = {
    windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'],
  };
  const windows = process.platform === 'win32';
  const child = windows
    ? spawn(process.env.ComSpec ?? 'cmd.exe',
        ['/d', '/v:off', '/s', '/c', '""%ART_TEST_LAUNCHER%" --no-open --data-root "%ART_TEST_ROOT%" --port 0"'],
        { ...settings, cwd: root, windowsVerbatimArguments: true,
          env: { ...process.env, ART_TEST_LAUNCHER: join(repo, 'start.cmd'), ART_TEST_ROOT: root } })
    : spawn(python, ['-X', 'utf8', '-m', 'art_workbench', 'serve', '--data-root', root, '--port', '0'],
        { ...settings, cwd: repo });
  let stderr = '';
  child.stderr.setEncoding('utf8').on('data', (chunk) => { stderr = (stderr + chunk).slice(-8192); });
  const closed = new Promise<void>((done) => { child.once('close', () => done()); });
  const stop = async () => {
    if (child.exitCode === null && child.signalCode === null) {
      if (windows && child.pid) {
        // Only stop the process tree started by this fixture, including Python.
        try {
          await exec('taskkill.exe', ['/PID', String(child.pid), '/T', '/F'], { windowsHide: true, timeout: 10_000 });
        } catch (error) {
          if (child.exitCode === null && child.signalCode === null) throw error;
        }
      } else {
        child.kill();
      }
    }
    await closed;
    const target = await realpath(root);
    const temp = await realpath(tmpdir());
    if (dirname(target) === temp && basename(target).startsWith('art-ui-')) await rm(target, { recursive: true });
  };
  try {
    const reader = createInterface({ input: child.stdout });
    const origin = await new Promise<string>((use, reject) => {
      const timer = setTimeout(() => reject(new Error('Local server did not start: ' + stderr)), 15_000);
      reader.once('line', (line) => {
        clearTimeout(timer);
        if (/^http:\/\/127\.0\.0\.1:\d+$/.test(line)) use(line);
        else reject(new Error('Unexpected startup response: ' + line));
      });
      child.once('error', (error) => { clearTimeout(timer); reject(error); });
      child.once('exit', () => { clearTimeout(timer); reject(new Error('Local server exited: ' + stderr)); });
    });
    const port = new URL(origin).port;
    return { origin, stop, async cli<T>(...args: string[]): Promise<T> {
      const { stdout } = await exec(python, ['-X', 'utf8', '-m', 'art_workbench', 'cli', '--port', port, ...args],
        { cwd: repo, windowsHide: true, encoding: 'utf8', timeout: 15_000 });
      return JSON.parse(stdout) as T;
    } };
  } catch (error) {
    await stop();
    throw error;
  }
}

test('real PNG from import through review and delivery; later CLI work appears in the browser', async ({ page, context }, info) => {
  const service = await localServer();
  const outside = new Set<string>();
  const pageErrors: string[] = [];
  context.on('request', (request) => {
    const url = new URL(request.url());
    if (['http:', 'https:'].includes(url.protocol) && url.origin !== service.origin) outside.add(url.href);
  });
  context.on('page', (tab) => tab.on('pageerror', (error) => pageErrors.push(error.message)));
  page.on('pageerror', (error) => pageErrors.push(error.message));
  try {
    await page.goto(service.origin);
    await page.getByLabel('项目名称').fill('森林提灯试作');
    await page.getByRole('button', { name: '创建项目' }).click();
    await page.getByRole('link', { name: '作品', exact: true }).click();
    await expect(page.getByRole('heading', { name: '作品', exact: true })).toBeVisible();
    await page.getByRole('button', {name:'导入素材',exact:true}).click();
    await page.getByLabel('选择本地素材文件',{exact:true}).setInputFiles(source);
    await page.getByRole('button',{name:'确认导入',exact:true}).click();
    await page.getByRole('button',{name:'回到作品库',exact:true}).click();
    await page.getByRole('row', { name: /lantern\.png/ }).dblclick();
    await expect(page.getByRole('heading', { name: '裁切' })).toBeVisible();
    await page.getByLabel('左侧（px）').fill('20');
    await page.getByLabel('顶部（px）').fill('20');
    await page.getByLabel('宽度（px）').fill('393');
    await page.getByLabel('高度（px）').fill('761');
    await page.reload();
    await expect(page.getByLabel('宽度（px）')).toHaveValue('393');
    await page.getByRole('button', { name: '生成候选' }).click();
    await page.getByRole('link', { name: '查看候选', exact: true }).click();
    await expect(page.getByRole('heading', { name: '候选 1' })).toBeVisible();
    const candidate = page.getByRole('img', { name: '候选 1 · lantern.png' });
    await expect.poll(() => candidate.evaluate((img) => (img as HTMLImageElement).naturalWidth)).toBe(393);
    await page.getByRole('button', { name: '采用当前版本', exact: true }).click();
    await expect(page.getByRole('button', { name: '已采用当前版本' })).toBeDisabled();
    await page.getByRole('button', { name: '生成交付包' }).click();
    const zipEvent = page.waitForEvent('download');
    await page.getByRole('link', { name: '下载 ZIP' }).click();
    const output = info.outputPath('lantern-delivery.zip');
    await (await zipEvent).saveAs(output);

    const project = new URLSearchParams(new URL(page.url()).hash.slice(1)).get('project')!;
    const snapshot = await service.cli<{
      assets: { versions: { id: string }[] }[];
      deliveries: { sha256: string }[];
    }>('snapshot', project);
    expect(createHash('sha256').update(await readFile(output)).digest('hex')).toBe(snapshot.deliveries[0].sha256);
    await page.screenshot({ path: info.outputPath('review-desktop.png') });
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(candidate).toBeVisible();
    await page.getByRole('button', { name: '原图', exact: true }).click();
    await expect(page.getByRole('img', { name: '原图 · lantern.png' })).toBeVisible();
    await expect(candidate).toBeHidden();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
    const switchToLight = page.getByRole('button', { name: '切换浅色' });
    if (!await switchToLight.isVisible()) await page.getByRole('button', { name: '切换深色' }).click();
    await switchToLight.click();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
    await page.screenshot({ path: info.outputPath('review-compact.png') });

    await page.close();
    const next = await service.cli<{ id: string }>(
      'crop', project, snapshot.assets[0].versions[0].id, '10', '10', '410', '779', '--key', 'browser-closed-crop',
    );
    await expect.poll(async () => (await service.cli<{ state: string }>('work', next.id)).state).toBe('ready');
    const reopened = await context.newPage();
    await reopened.goto(service.origin + '/#view=work&project=' + project);
    await expect(reopened.getByRole('link', { name: '查看候选', exact: true })).toHaveCount(2);
    await reopened.getByRole('link', { name: '查看候选', exact: true }).first().click();
    await expect(reopened.getByRole('heading', { name: '候选 2' })).toBeVisible();
    await expect(reopened.getByRole('complementary', { name: '版本审阅' }).locator('.review-adoption')).toContainText('候选 1');
    expect([...outside]).toEqual([]);
    expect(pageErrors).toEqual([]);
  } finally {
    await service.stop();
  }
});
