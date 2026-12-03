import { expect, test } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { command, lantern, localServer } from './helpers';

test('fifth connection edits and draft diagnostics remain local to its card', async ({ page }, info) => {
  const app = await localServer();
  try {
    const project = await command(page.request, app.url, '/projects', { title: '连接日用验证' });
    for (let i = 0; i < 5; i++) await command(page.request, app.url, '/connections', {
      kind: 'chat', name: '只读假连接 ' + i, model: 'fixture-' + i, base_url: 'http://127.0.0.1:9/v1',
    });
    await page.goto(app.url + '/#project=' + project.id + '&view=settings');
    const card = page.locator('.connection-item').filter({ hasText: '只读假连接 4' });
    await card.getByRole('button', { name: '编辑连接', exact: true }).click();
    const form = card.locator('form');
    await expect(form).toBeVisible();
    await expect(form.getByLabel('连接名称')).toBeFocused();
    await form.getByLabel('模型', { exact: true }).fill('unsaved-model');
    await form.getByRole('button', { name: '测试当前配置', exact: true }).click();
    await expect(form.getByRole('status')).toContainText('未能连到模型服务');
    await expect(form.getByRole('status')).toBeInViewport();
    const data = await (await page.request.get(app.url + '/api/v2/connections')).json();
    expect(data.connections.at(-1).config_version).toBe(1);
    expect(data.connections.at(-1).model).toBe('fixture-4');
    const budget = await (await page.request.get(app.url + '/api/v2/projects/' + project.id + '/budget')).json();
    expect(budget.reserved + budget.settled).toBe(0);
    await page.screenshot({ path: info.outputPath('fifth-draft-local-feedback.png') });
    await page.getByRole('button', { name: '工具环境', exact: true }).click();
    await expect(page.getByRole('heading', { name: '工具环境', exact: true })).toBeVisible();
    await page.getByRole('button', { name: '模型与连接', exact: true }).click();
    await card.getByRole('button', { name: '编辑连接', exact: true }).click();
    await expect(card.getByLabel('模型', { exact: true })).toHaveValue('unsaved-model');
  } finally { await app.stop(); }
});

test('normal chat renders bubbles, per-file retry, model choice and narrow conversation drawer', async ({ page }, info) => {
  const app = await localServer();
  const observed: string[] = [];
  const provider = createServer(async (req, res) => {
    let raw = ''; for await (const chunk of req) raw += String(chunk);
    const payload = JSON.parse(raw); observed.push(payload.model);
    res.setHeader('Content-Type', 'application/json');
    res.end(JSON.stringify({ id: 'local-' + observed.length, output: [
      { type: 'message', content: [{ type: 'output_text', text: '本地替身讨论 ' + payload.model }] },
    ] }));
  });
  await new Promise<void>((resolve) => provider.listen(0, '127.0.0.1', resolve));
  try {
    const project = await command(page.request, app.url, '/projects', { title: '普通发送日用' });
    const port = (provider.address() as { port: number }).port;
    const configs = [];
    for (const model of ['first', 'second']) configs.push(await command(page.request, app.url, '/connections', {
      kind: 'chat', name: model, model, base_url: 'http://127.0.0.1:' + port,
    }));
    await page.goto(app.url + '/#project=' + project.id + '&view=chat');
    await page.getByRole('button', { name: '开始对话', exact: true }).click();
    const input = page.getByLabel('给美术助手的消息');
    await input.fill('看构图，先只给意见');
    await page.getByRole('button', { name: '发送', exact: true }).click();
    await expect(page.locator('.chat-message.assistant')).toContainText('first');
    const user = await page.locator('.chat-message.user').boundingBox();
    const assistant = await page.locator('.chat-message.assistant').boundingBox();
    expect(user!.x).toBeGreaterThan(assistant!.x);
    await page.locator('.composer-models > summary').click();
    await page.getByLabel('assistant本会话模型').selectOption(configs[1].id + ':1');
    await expect(page.getByLabel('assistant本会话模型')).toHaveValue(configs[1].id + ':1');
    await page.locator('.composer-models > summary').click();
    let failures = 0, originalUploads = 0;
    await page.route('**/api/v2/projects/*/imports', async (route) => {
      const name = route.request().headers()['x-file-name'];
      if (name === 'lantern.png') originalUploads++;
      if (name === 'more.png' && !failures++) await route.fulfill({ status: 503, json: { error: { code: 'fixture', message: '附件测试失败' } } });
      else await route.continue();
    });
    await input.fill('附件失败时保留正文');
    const bytes = await readFile(lantern);
    await page.getByLabel('上传对话图片').setInputFiles([{ name: 'lantern.png', mimeType: 'image/png', buffer: bytes },
      { name: 'more.png', mimeType: 'image/png', buffer: bytes }]);
    const failed = page.locator('.attachment-status').filter({ hasText: 'more.png' });
    await expect(failed).toContainText('附件测试失败');
    await expect(input).toHaveValue('附件失败时保留正文');
    await expect(page.getByRole('button', { name: '发送', exact: true })).toBeDisabled();
    await failed.getByRole('button', { name: '重试此附件' }).click();
    await expect(page.locator('.attachment-status')).toHaveCount(0);
    expect(originalUploads).toBe(1);
    await input.fill('先只讨论这两份参考');
    await input.press('Enter');
    await expect(page.locator('.chat-message.assistant').last()).toContainText('second');
    expect(observed).toEqual(['first', 'second']);
    await page.screenshot({ path: info.outputPath('chat-desktop-bubbles.png') });
    await input.fill('窄屏和切会话保留草稿');
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByRole('button', { name: '打开会话列表' }).click();
    await expect(page.getByRole('dialog', { name: '项目会话选择' })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('button', { name: '打开会话列表' })).toBeFocused();
    await expect(input).toHaveValue('窄屏和切会话保留草稿');
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
    await page.screenshot({ path: info.outputPath('chat-narrow-bubbles.png'), fullPage: true });
    const snapshot = await (await page.request.get(app.url + '/api/v2/projects/' + project.id + '/workbench')).json();
    expect(snapshot.work).toHaveLength(0);
  } finally { provider.close(); await app.stop(); }
});

test('drag a real source rectangle, preview, invalidate and submit the exact current edit', async ({ page }, info) => {
  const app = await localServer();
  try {
    const project = await command(page.request, app.url, '/projects', { title: '精修验收' });
    const boot = await (await page.request.get(app.url + '/api/v2/bootstrap')).json();
    const bytes = await readFile(lantern);
    const uploaded = await page.request.post(app.url + '/api/v2/projects/' + project.id + '/imports', {
      data: bytes, headers: { 'Idempotency-Key': crypto.randomUUID(), 'X-Workbench-Token': boot.write_token,
        'X-Workspace-Epoch': boot.store_epoch, 'X-File-Name': 'lantern.png', 'Content-Type': 'image/png' },
    });
    expect(uploaded.ok()).toBeTruthy();
    const { asset_id, version } = await uploaded.json();
    await page.goto(app.url + '/#project=' + project.id + '&view=edit&asset=' + asset_id + '&version=' + version.id);
    const img = page.getByRole('img', { name: 'lantern.png', exact: true }).first();
    await expect(img).toBeVisible();
    const box = (await img.boundingBox())!;
    await page.mouse.move(box.x + box.width * .22, box.y + box.height * .3);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width * .68, box.y + box.height * .66);
    await page.mouse.up();
    const offset = Number(await page.getByLabel('左侧（px）').inputValue());
    expect(offset).toBeGreaterThan(50);
    await page.getByText('按范围调色、替换或调整时序').click();
    await page.getByLabel('把画布选择作为加工范围').check();
    await page.getByRole('button', { name: '预览这个配方' }).click();
    await expect(page.getByRole('img', { name: '精修实际预览' })).toBeVisible();
    await expect(page.getByRole('button', { name: '按预览生成候选' })).toBeEnabled();
    await page.getByLabel('亮度倍率').fill('1.5');
    await expect(page.getByRole('button', { name: '按预览生成候选' })).toBeDisabled();
    await page.getByRole('button', { name: '预览这个配方' }).click();
    await page.getByRole('button', { name: '按预览生成候选' }).click();
    await expect(page.getByRole('link', { name: '查看此精修工作' })).toBeVisible();
    await expect.poll(async () => {
      const snapshot = await (await page.request.get(app.url + '/api/v2/projects/' + project.id + '/workbench')).json();
      return snapshot.work.map((w: { state: string }) => w.state);
    }).toEqual(['ready']);
    await page.screenshot({ path: info.outputPath('precise-refinement-preview.png') });
  } finally { await app.stop(); }
});

test('a character group exposes its exact action, direction and frame on both review panes', async ({ page }) => {
  const app = await localServer();
  try {
    const project = await command(page.request, app.url, '/projects', { title: '动作方向组审阅' });
    const boot = await (await page.request.get(app.url + '/api/v2/bootstrap')).json();
    const uploaded = await page.request.post(app.url + '/api/v2/projects/' + project.id + '/imports', {
      data: await readFile(lantern), headers: { 'Idempotency-Key': crypto.randomUUID(),
        'X-Workbench-Token': boot.write_token, 'X-Workspace-Epoch': boot.store_epoch,
        'X-File-Name': 'character-frame.png', 'Content-Type': 'image/png' },
    });
    expect(uploaded.ok()).toBeTruthy();
    const source = (await uploaded.json()).version.id;
    const work = await command(page.request, app.url, '/work-orders', {
      project_id: project.id, method: 'character.clips@1',
      params: { identity: '动作审阅测试', asymmetric: true, clips: [
        { id: 'hit_north', action: 'hit', direction: 'north', frames: ['a', 'b'], durations_ms: [70, 120] },
        { id: 'walk_east', action: 'walk', direction: 'east', frames: ['a', 'b'], durations_ms: [90, 140] },
      ] }, refs: ['a', 'b'].map(role => ({ role, version_id: source })),
    });
    const ready = async (id: string) => (await page.request.get(app.url + '/api/v2/work-orders/' + id)).json();
    await expect.poll(async () => (await ready(work.id)).state).toBe('ready');
    const base = (await ready(work.id)).version_id;
    const edit = await command(page.request, app.url, '/work-orders', { project_id: project.id,
      method: 'local.refine@1', base_version_id: base,
      params: { operation: 'adjust', scope: { kind: 'clip', clip_id: 'hit_north', first: 2, last: 2 },
        settings: { brightness: 1.25 } },
    });
    await expect.poll(async () => (await ready(edit.id)).state).toBe('ready');
    const version = (await ready(edit.id)).version_id;
    const snapshot = await (await page.request.get(app.url + '/api/v2/projects/' + project.id + '/workbench')).json();
    const asset = snapshot.assets.find((a: { versions: { id: string }[] }) => a.versions.some(v => v.id === version));
    await page.goto(app.url + '/#project=' + project.id + '&view=review&asset=' + asset.id + '&version=' + version);
    for (const side of ['source', 'candidate']) {
      const pane = page.locator('[data-pane=' + side + ']');
      await expect(pane.locator('.timeline select')).toBeVisible();
      await pane.locator('.timeline select').selectOption('hit_north');
      await pane.getByLabel('序列帧').fill('1');
      await expect(pane.locator('img')).toHaveAttribute('src', /clips\/hit_north\/frames\/0001.png/);
      await expect(pane).toContainText('2 / 2 帧');
      await pane.locator('.timeline select').selectOption('walk_east');
      await expect(pane.getByLabel('序列帧')).toHaveValue('0');
      await expect(pane.locator('img')).toHaveAttribute('src', /clips\/walk_east\/frames\/0000.png/);
    }
  } finally { await app.stop(); }
});

test('an explicit context block can be adjusted in place and resumed with the same message', async ({ page }, info) => {
  const app = await localServer();
  let requests = 0;
  let outputLimit: number | undefined;
  const provider = createServer(async (req, res) => {
    let raw = ''; for await (const chunk of req) raw += String(chunk);
    const payload = JSON.parse(raw); requests++; outputLimit = payload.max_output_tokens;
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ output: [{ type: 'message', content: [{ type: 'output_text', text: '已沿原消息继续，上下文设置已生效。' }] }] }));
  });
  await new Promise<void>(resolve => provider.listen(0, '127.0.0.1', resolve));
  try {
    const project = await command(page.request, app.url, '/projects', { title: '上下文恢复' });
    const port = (provider.address() as { port: number }).port;
    await command(page.request, app.url, '/connections', { kind: 'chat', name: '明确窗口的测试连接', model: 'fixture',
      base_url: 'http://127.0.0.1:' + port, defaults: { context_tokens: 4096, output_tokens: 1000 } });
    await page.goto(app.url + '/#project=' + project.id + '&view=chat');
    await page.getByRole('button', { name: '开始对话', exact: true }).click();
    await page.getByLabel('给美术助手的消息').fill('只给意见：' + '保护灯光和轮廓'.repeat(1000));
    await page.getByRole('button', { name: '发送', exact: true }).click();
    await expect(page.locator('.turn-item')).toContainText('上下文待调整');
    await expect(page.locator('.turn-item')).toContainText('4,096 token');
    expect(requests).toBe(0);
    await page.getByRole('link', { name: '调整上下文设置' }).click();
    await page.getByRole('button', { name: '编辑连接', exact: true }).click();
    await page.getByText('上下文与回复长度', { exact: true }).click();
    await page.getByLabel('上下文窗口（token）', { exact: true }).fill('131072');
    await page.getByLabel('单次回复上限（token）', { exact: true }).fill('8192');
    await page.getByRole('button', { name: '保存连接', exact: true }).click();
    await expect(page.locator('.connection-form')).toHaveCount(0);
    await page.getByRole('link', { name: '返回工作', exact: true }).click();
    await page.getByRole('button', { name: '从记录继续', exact: true }).click();
    await expect(page.locator('.chat-message.assistant')).toContainText('已沿原消息继续，上下文设置已生效。');
    await expect(page.locator('.chat-message.user')).toHaveCount(1);
    expect(requests).toBe(1);
    expect(outputLimit).toBe(8192);
    await page.screenshot({ path: info.outputPath('explicit-context-resume.png') });
  } finally { provider.close(); await app.stop(); }
});
