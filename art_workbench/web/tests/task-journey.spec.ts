import { expect, test } from '@playwright/test';
import { execFile } from 'node:child_process';
import { createServer } from 'node:http';
import { join } from 'node:path';
import { promisify } from 'node:util';
import { command, localServer, repo } from './helpers';

async function fixture(revision = false) {
  const observed: Record<string, unknown>[] = [];
  const provider = createServer(async (req, res) => {
    let raw = ''; for await (const chunk of req) raw += String(chunk);
    observed.push(JSON.parse(raw));
    res.setHeader('Content-Type', 'application/json');
    res.end(JSON.stringify({ id: 'journey-' + observed.length, status: 'completed', output: [
      { type: 'message', content: [{ type: 'output_text', text: '已接续原目标：三组动画尚未完成，现有设定候选保留。' }] },
    ] }));
  });
  await new Promise<void>((resolve) => provider.listen(0, '127.0.0.1', resolve));
  let seeded: { project: string; conversation: string; plan: string; work: string; old_turn: string; goal: string };
  const app = await localServer(async (root) => {
    const { stdout } = await promisify(execFile)(join(repo, '.venv-art/Scripts/python.exe'),
      ['-X', 'utf8', '-m', 'art_workbench.verify_task_journey', '--root', root, '--model-url',
        'http://127.0.0.1:' + (provider.address() as { port: number }).port, ...(revision ? ['--revision'] : [])],
      { cwd: repo, windowsHide: true });
    seeded = JSON.parse(stdout);
  });
  return { app, data: seeded!, observed, async stop() { provider.close(); await app.stop(); } };
}

test('one task preserves the animation goal, offers a concrete canvas choice and binds continuation', async ({ page }, info) => {
  const f = await fixture();
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  try {
    await page.goto(f.app.url + '/#project=' + f.data.project + '&view=chat&conversation=' + f.data.conversation);
    const task = page.getByRole('article', { name: '制作事项：苔铃 · 角色动画' });
    await expect(task).toHaveCount(1);
    await expect(task).toContainText('已有成果和原目标已保留');
    await expect(task).toContainText(f.data.goal);
    await expect(task).toContainText('尚未完成');
    await expect(task).toContainText('行走动画、跳跃动画、攻击动画');
    await expect(task).toContainText('苔铃 · 角色设定');
    await expect(task).toContainText('96 × 64');
    await expect(task.getByRole('button', { name: '等比适配画布', exact: true })).toBeVisible();
    await expect(task.getByRole('button', { name: '沿用当前图继续', exact: true })).toBeVisible();
    await expect(task).toContainText('你未要求这个画布尺寸');
    await page.setViewportSize({ width: 390, height: 844 });
    const mobileContinue = task.getByRole('button', { name: '沿用当前图继续', exact: true });
    await mobileContinue.scrollIntoViewIfNeeded();
    await expect(mobileContinue).toBeInViewport();
    const actionBox = (await mobileContinue.boundingBox())!;
    const readerBox = (await page.locator('.chat-scroll').boundingBox())!;
    expect(actionBox.y + actionBox.height).toBeLessThanOrEqual(readerBox.y + readerBox.height + 1);
    await page.setViewportSize({ width: 1366, height: 820 });
    await expect(page.getByRole('button', { name: '从记录继续', exact: true })).toHaveCount(0);
    await expect(page.locator('.plan-card')).toHaveCount(0);
    await expect(page.locator('.turn-item')).toHaveCount(0);
    await expect(page.locator('.message-byline').filter({ hasText: '回答中断' })).toHaveCount(0);
    expect(f.observed).toHaveLength(0);
    await task.scrollIntoViewIfNeeded();
    await page.locator('.chat-scroll').evaluate((node) => { node.scrollTop = 0; });
    await page.screenshot({ path: info.outputPath('animation-task-desktop.png') });
    await task.getByRole('button', { name: '预览当前候选' }).click();
    await expect(page.getByRole('button', { name: '关闭作品预览' })).toBeVisible();
    await page.getByRole('button', { name: '关闭作品预览' }).click();
    await page.getByLabel('给美术助手的消息').fill('尚未发送的修改意见');
    await task.getByRole('button', { name: '沿用当前图继续', exact: true }).click();
    await expect(page.locator('.markdown').last()).toContainText('已接续原目标');
    await expect(task).toHaveCount(1);
    await expect(page.getByLabel('给美术助手的消息')).toHaveValue('尚未发送的修改意见');
    expect(f.observed).toHaveLength(1);
    expect(JSON.stringify(f.observed[0])).toContain(f.data.goal);
    expect(JSON.stringify(f.observed[0])).toContain('pending_outputs');
    const conversation = await (await page.request.get(f.app.url + '/api/v2/conversations/' + f.data.conversation)).json();
    expect(conversation.messages.filter((m: { role: string; text: string }) => m.role === 'user' && m.text === '继续')).toHaveLength(1);
    const snapshot = await (await page.request.get(f.app.url + '/api/v2/projects/' + f.data.project + '/workbench')).json();
    expect(snapshot.work).toHaveLength(1);
    expect(snapshot.assets[0].name).toBe('苔铃 · 角色设定');
    await page.setViewportSize({ width: 390, height: 844 });
    await task.getByRole('link', { name: '审阅这个候选' }).scrollIntoViewIfNeeded();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
    await expect(task.getByRole('button', { name: '继续这项制作' })).toBeVisible();
    await page.screenshot({ path: info.outputPath('animation-task-narrow.png'), fullPage: true });
    expect(errors).toEqual([]);
  } finally { await f.stop(); }
});

test('known repair uses recorded evidence directly and usage defaults to unlimited', async ({ page }, info) => {
  const f = await fixture(true);
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  try {
    await page.goto(f.app.url + '/#project=' + f.data.project + '&view=chat&conversation=' + f.data.conversation);
    const task = page.getByRole('article', { name: '制作事项：苔铃 · 角色动画' });
    const guidance = task.locator('.task-decision');
    await expect(guidance).toContainText('背景还没有真正透明');
    await expect(guidance).not.toContainText('alpha_range');
    await expect(guidance).not.toContainText('primary.png');
    await expect(page.getByRole('button', { name: '说明修改要求', exact: true })).toHaveCount(0);
    await page.getByLabel('给美术助手的消息').fill('我还没发出的补充');
    await task.getByRole('button', { name: '按检查结果继续修复', exact: true }).click();
    await expect.poll(() => f.observed.length).toBe(1);
    await expect(page.getByLabel('给美术助手的消息')).toHaveValue('我还没发出的补充');
    expect(JSON.stringify(f.observed[0])).toContain('请按已保存的检查结果继续修复');
    expect(JSON.stringify(f.observed[0])).toContain('原制作的剩余工序');
    await expect(page.locator('.composer-task')).toHaveCount(0);
    await page.screenshot({ path: info.outputPath('known-repair-direct-action.png') });
    await page.goto(f.app.url + '/#project=' + f.data.project + '&view=settings');
    await page.getByRole('button', { name: '使用情况', exact: true }).click();
    await expect(page.getByRole('heading', { name: '本项目模型请求用量' })).toBeVisible();
    await expect(page.getByText('未设置次数限制', { exact: false })).toBeVisible();
    const limit = page.getByLabel('可选累计请求上限');
    await expect(limit).toHaveValue('');
    await limit.fill('1000');
    await page.getByRole('button', { name: '保存限制设置' }).click();
    await expect(page.getByText('你设置的累计上限 1000 次', { exact: false })).toBeVisible();
    await limit.fill('');
    await page.getByRole('button', { name: '保存限制设置' }).click();
    await expect(page.getByText('未设置次数限制', { exact: false })).toBeVisible();
    const usage = await (await page.request.get(f.app.url + '/api/v2/projects/' + f.data.project + '/budget')).json();
    expect(usage.max_requests).toBeNull();
    expect(usage.settled).toBe(1);
    expect(usage.reserved).toBe(1);
    expect(errors).toEqual([]);
    await page.screenshot({ path: info.outputPath('unlimited-usage-settings.png') });
  } finally { await f.stop(); }
});

test('canvas repair completes locally once, keeps both versions and does not auto-generate animations', async ({ page }, info) => {
  const f = await fixture();
  try {
    await page.goto(f.app.url + '/#project=' + f.data.project + '&view=chat&conversation=' + f.data.conversation);
    const task = page.getByRole('article', { name: '制作事项：苔铃 · 角色动画' });
    await task.getByRole('button', { name: '等比适配画布', exact: true }).click();
    await expect(task).toContainText('已有部分成果');
    await expect(task).toContainText('64 × 64');
    await expect(task).toContainText('尚未完成');
    await expect(task.getByRole('button', { name: '继续这项制作' })).toBeVisible();
    await task.getByText('制作详情与记录 · 2 个版本', { exact: true }).click();
    await expect(task.locator('.task-history')).toHaveCount(1);
    expect(f.observed).toHaveLength(0);
    const snapshot = await (await page.request.get(f.app.url + '/api/v2/projects/' + f.data.project + '/workbench')).json();
    expect(snapshot.work).toHaveLength(2);
    expect(snapshot.work.filter((w: { method: string }) => w.method === 'local.canvas@1')).toHaveLength(1);
    expect(snapshot.assets[0].versions).toHaveLength(2);
    await page.screenshot({ path: info.outputPath('local-canvas-repaired.png') });
    const stale = await page.request.get(f.app.url + '/api/v2/plans/' + f.data.plan);
    expect((await stale.json()).rev).toBe(2);
  } finally { await f.stop(); }
});
