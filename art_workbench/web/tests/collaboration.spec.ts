import { expect, test } from '@playwright/test';
import { spawn } from 'node:child_process';
import { mkdtemp, readFile, realpath, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { createInterface } from 'node:readline';

const repo = resolve(import.meta.dirname, '../../..');
const python = process.env.ART_WORKBENCH_PYTHON
  ?? join(repo, '.venv-art', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const source = join(repo, 'art_workbench', 'data', 'samples', 'lantern.png');

async function server() {
  const root = await mkdtemp(join(tmpdir(), 'art-collaboration-'));
  const child = spawn(python, ['-X', 'utf8', '-m', 'art_workbench', 'serve', '--data-root', root, '--port', '0'],
    { cwd: repo, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
  let errors = '';
  child.stderr.setEncoding('utf8').on('data', (chunk) => { errors = (errors + chunk).slice(-8192); });
  const closed = new Promise<void>((done) => { child.once('close', () => done()); });
  const stop = async () => {
    if (child.exitCode === null && child.signalCode === null) child.kill();
    await closed;
    const actual = await realpath(root), temp = await realpath(tmpdir());
    if (dirname(actual) === temp && basename(actual).startsWith('art-collaboration-')) await rm(actual, { recursive: true });
  };
  try {
    const reader = createInterface({ input: child.stdout });
    const url = await new Promise<string>((done, reject) => {
      const timer = setTimeout(() => reject(new Error('Startup timed out: ' + errors)), 15000);
      reader.once('line', (line) => {
        clearTimeout(timer);
        /^http:\/\/127\.0\.0\.1:\d+$/.test(line) ? done(line) : reject(new Error('Invalid local startup'));
      });
      child.once('error', (e) => { clearTimeout(timer); reject(e); });
      child.once('exit', () => { clearTimeout(timer); reject(new Error('Startup failed: ' + errors)); });
    });
    return { url, stop };
  } catch (e) { await stop(); throw e; }
}

test('four work domains, exact references, IME draft safety and real saved messages without a model', async ({ page }, info) => {
  const app = await server();
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  try {
    await page.goto(app.url);
    await page.getByLabel('项目名称').fill('夜林续作');
    await page.getByRole('button', { name: '创建项目' }).click();
    await expect(page.getByRole('heading', { name: '夜林续作', exact: true })).toBeVisible();
    for (const name of ['对话', '作品', '参考', '制作']) await expect(page.getByRole('navigation', { name: '工作区' }).getByRole('link', { name, exact: true })).toBeVisible();
    await page.getByRole('navigation', { name: '工作区' }).getByRole('link', { name: '作品', exact: true }).click();
    await page.locator('input[type=file]').setInputFiles(source);
    const asset = page.getByRole('row', { name: /lantern\.png/ });
    await asset.click();
    await expect(page.getByRole('link', { name: '打开作品', exact: true })).toBeVisible();
    await asset.press('Space');
    await expect(page.getByRole('dialog', { name: '作品快速预览' })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog', { name: '作品快速预览' })).toBeHidden();
    await page.getByRole('navigation', { name: '工作区' }).getByRole('link', { name: '参考', exact: true }).click();
    await page.getByRole('button', { name: '加入参考', exact: true }).click();
    await page.getByLabel('作品的确切版本').selectOption({ label: await page.getByLabel('作品的确切版本').locator('option').nth(1).innerText() });
    await page.getByLabel('参考用途').selectOption('风格');
    await page.getByLabel('学什么／不要改什么').fill('学习暖铜材质，保留提灯轮廓');
    await page.getByRole('button', { name: '保存参考', exact: true }).click();
    await expect(page.getByText('学习暖铜材质，保留提灯轮廓', { exact: true })).toBeVisible();
    await page.getByLabel('项目约定内容').fill('提灯使用暖铜色，轮廓不得改变。');
    await page.getByRole('button', { name: '发布约定新版本' }).click();
    await expect(page.getByText('已发布 v1')).toBeVisible();
    await page.getByRole('link', { name: '引用到对话', exact: true }).click();
    await page.getByRole('button', { name: '开始对话', exact: true }).click();
    const input = page.getByRole('textbox', { name: '给美术助手的消息' });
    await expect(input).toBeVisible();
    await expect(page.locator('.draft-reference')).toContainText('lantern.png');
    await input.fill('森林里的提灯先讨论方向，不制作。');
    await input.dispatchEvent('compositionstart');
    await input.dispatchEvent('keydown', { key: 'Enter', code: 'Enter', isComposing: true });
    await expect(page.locator('.chat-message')).toHaveCount(0);
    await input.dispatchEvent('compositionend');
    await page.getByRole('navigation', { name: '工作区' }).getByRole('link', { name: '参考', exact: true }).click();
    await page.getByRole('navigation', { name: '工作区' }).getByRole('link', { name: '对话', exact: true }).click();
    await expect(input).toHaveValue('森林里的提灯先讨论方向，不制作。');
    await expect(page.locator('.draft-reference')).toContainText('lantern.png');
    await input.press('Enter');
    await expect(page.locator('.chat-message.user')).toContainText('森林里的提灯先讨论方向，不制作。');
    await expect(page.getByRole('link', { name: '配置对话连接' })).toBeVisible();
    await page.reload();
    await expect(page.locator('.chat-message.user')).toHaveCount(1);
    await input.fill('隔天继续时保留这段草稿');
    await page.getByRole('button', { name: '从这里分支' }).first().click();
    await expect(page.getByText('正在从选定消息另起分支，原讨论与作品保留。')).toBeVisible();
    await page.getByRole('button', { name: '回到当前分支' }).click();
    await page.keyboard.press('Control+k');
    await page.getByRole('textbox', { name: '查找当前项目' }).fill('森林');
    await page.getByRole('button', { name: '查找', exact: true }).click();
    await page.locator('.search-result').filter({ hasText: '森林里的提灯先讨论方向' }).click();
    await expect(input).toHaveValue('隔天继续时保留这段草稿');
    await page.screenshot({ path: info.outputPath('conversation-desktop.png') });
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(input).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
    await page.screenshot({ path: info.outputPath('conversation-compact.png'), fullPage: true });
    await page.setViewportSize({ width: 1366, height: 820 });
    await expect(page.getByLabel('发送方式')).toHaveCount(0);
    const parsed = new URLSearchParams(new URL(page.url()).hash.slice(1));
    const boot = await (await page.request.get(app.url + '/api/v2/bootstrap')).json();
    await page.request.post(app.url + '/api/v2/conversations/' + parsed.get('conversation') + '/messages', {
      headers: { 'Idempotency-Key': 'legacy-browser-queued-message', 'X-Workbench-Token': boot.write_token,
        'X-Workspace-Epoch': boot.store_epoch },
      data: { text: '下一项：整理提灯轮廓', mode: 'queue', refs: [] },
    });
    await input.fill('下一项：整理提灯轮廓');
    await page.reload();
    await page.getByRole('button', { name: '编辑下一项', exact: true }).click();
    await page.getByLabel('编辑下一项', { exact: true }).fill('下一项：只调整提灯材质');
    await page.getByRole('button', { name: '保存下一项', exact: true }).click();
    await expect(page.locator('.queue-controls')).toContainText('下一项：只调整提灯材质');
    await page.getByRole('button', { name: '取消下一项', exact: true }).click();
    await expect(page.getByRole('button', { name: '取消下一项', exact: true })).toHaveCount(0);
    expect(errors).toEqual([]);
  } finally { await app.stop(); }
});

async function configureRealChat(origin: string) {
  const root = process.env.ART_WORKBENCH_TEST_LEGACY_SETTINGS;
  if (!root) throw new Error('Set ART_WORKBENCH_TEST_LEGACY_SETTINGS to the authorized source of connection settings');
  const boot = await fetch(origin + '/api/v2/bootstrap').then(response=>response.json());
  const post = async (path:string,body:object) => {
    const response=await fetch(origin + '/api/v2' + path,{method:'POST',body:JSON.stringify(body),
      headers:{'Idempotency-Key':crypto.randomUUID(),'X-Workbench-Token':boot.write_token,'X-Workspace-Epoch':boot.store_epoch,
        'Content-Type':'application/json'}});
    if(!response.ok) throw new Error(`Connection setup failed (${response.status})`);
    return response.json();
  };
  const installed=await post('/connections/import-legacy',{root});
  const chat=installed.connections.find((item:{kind:string})=>item.kind==='chat');
  if(!chat) throw new Error('No configured chat connection');
  const {id,config_version,kind,name,base_url,model,protocol,defaults}=chat;
  await post('/connections',{id,config_version,kind,name,base_url,model,protocol,defaults:{...defaults,reasoning_effort:'low'}});
}

test('a real configured model replies through the same workbench; no automatic media generation', async ({ page }, info) => {
  test.skip(process.env.ART_WORKBENCH_REAL_API !== '1', 'Real API acceptance requires an authorized connection.');
  test.setTimeout(150000);
  const app = await server();
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  try {
    await configureRealChat(app.url);
    await page.goto(app.url);
    await page.getByLabel('项目名称').fill('真实对话验证');
    await page.getByRole('button', { name: '创建项目' }).click();
    await page.getByRole('link', { name: '设置与维护', exact: true }).click();
    await expect(page.locator('.connection-item').first()).toBeVisible();
    await expect(page.locator('input[type=password]')).toHaveCount(0);
    await page.getByRole('navigation', { name: '工作区' }).getByRole('link', { name: '对话', exact: true }).click();
    await page.getByRole('button', { name: '开始对话', exact: true }).click();
    await page.getByLabel('给美术助手的消息').fill('这是本地美术平台的对话验收。只用一句中文确认你可以讨论美术需求。不要调用工具，不要生成图像。');
    await page.getByRole('button', { name: '发送', exact: true }).click();
    const reply = page.locator('.chat-message.assistant .markdown').first();
    await expect(reply).not.toBeEmpty({ timeout: 120000 });
    await expect(page.locator('.chat-message.assistant .message-byline span').first()).toHaveText('', { timeout: 120000 });
    await expect.poll(async () => (await reply.innerText()).length).toBeGreaterThan(8);
    await page.screenshot({ path: info.outputPath('real-conversation.png') });
    await page.reload();
    await expect(reply).not.toBeEmpty();
    await page.getByRole('navigation', { name: '工作区' }).getByRole('link', { name: '制作', exact: true }).click();
    await expect(page.getByRole('heading', { name: '还没有制作记录' })).toBeVisible();
    expect(errors).toEqual([]);
  } finally { await app.stop(); }
});

test('typed local production, real sequence playback and workspace backup stay connected', async ({ page }, info) => {
  const app = await server();
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  try {
    await page.goto(app.url);
    await page.getByLabel('项目名称').fill('工序与维护');
    await page.getByRole('button', { name: '创建项目' }).click();
    await page.getByRole('navigation', { name: '工作区' }).getByRole('link', { name: '制作', exact: true }).click();
    await page.getByRole('button', { name: '准备新工作' }).click();
    await page.getByLabel('制作方法').selectOption('vfx.procedural@1');
    await page.getByRole('button', { name: '提交制作', exact: true }).click();
    await page.getByRole('link', { name: '查看候选', exact: true }).click();
    await expect(page.getByLabel('序列帧').first()).toBeVisible();
    await page.getByRole('button', { name: '播放', exact: true }).first().click();
    await expect.poll(async () => Number(await page.getByLabel('序列帧').first().inputValue())).toBeGreaterThan(0);
    await page.getByRole('button', { name: '暂停', exact: true }).first().click();
    await page.getByRole('button', { name: '采用当前版本', exact: true }).click();
    await page.getByText('评审与局部返工', { exact: true }).click();
    await page.getByLabel('具体反馈').fill('保留前段，只调整命中峰值。');
    await page.getByRole('button', { name: '保存这版评审' }).click();
    await expect(page.getByText('已保存评审；采用和重新制作由各自操作决定。')).toBeVisible();
    await page.screenshot({ path: info.outputPath('sequence-review.png') });
    await page.getByRole('link', { name: '返回制作' }).click();
    await page.getByRole('link', { name: '设置与维护', exact: true }).click();
    await page.getByRole('button', { name: '工作区与数据', exact: true }).click();
    await expect(page.getByRole('heading', { name: '存储空间', exact: true })).toBeVisible();
    await page.getByRole('button', { name: '创建备份包' }).click();
    const downloaded = page.waitForEvent('download');
    await page.getByRole('link', { name: '下载备份', exact: true }).click();
    const bundle = info.outputPath('verified-workspace.zip');
    await (await downloaded).saveAs(bundle);
    expect((await readFile(bundle)).subarray(0, 2).toString()).toBe('PK');
    await page.getByLabel('检查 ZIP 项目或备份').setInputFiles(bundle);
    await expect(page.getByRole('heading', { name: '校验预览' })).toBeVisible();
    await expect(page.locator('.package-preview')).toContainText('workspace-backup');
    await page.screenshot({ path: info.outputPath('workspace-backup.png') });
    expect(errors).toEqual([]);
  } finally { await app.stop(); }
});

test('partial imports are not repeated and external edits produce a separate candidate', async ({ page }, info) => {
  const app = await server();
  try {
    await page.goto(app.url);
    await page.getByLabel('项目名称').fill('原件与外修');
    await page.getByRole('button', { name: '创建项目' }).click();
    await page.getByRole('navigation', { name: '工作区' }).getByRole('link', { name: '作品', exact: true }).click();
    await page.locator('input[type=file]').setInputFiles([
      { name: '提灯.png', mimeType: 'image/png', buffer: await readFile(source) },
      { name: '损坏.png', mimeType: 'image/png', buffer: Buffer.from('broken PNG') },
    ]);
    await expect(page.getByText('已导入 1 项，未完成项保留在下方。')).toBeVisible();
    await expect(page.getByRole('row', { name: /提灯\.png/ })).toHaveCount(1);
    await page.getByRole('button', { name: '只重试未导入项' }).click();
    await expect(page.getByRole('row', { name: /提灯\.png/ })).toHaveCount(1);
    await page.getByRole('row', { name: /提灯\.png/ }).dblclick();
    await page.getByText('交给外部编辑器', { exact: true }).click();
    await page.getByRole('button', { name: '签出这个版本' }).click();
    const event = page.waitForEvent('download');
    await page.getByRole('link', { name: '下载工作副本' }).click();
    const output = info.outputPath('checkout.zip');
    await (await event).saveAs(output);
    expect((await readFile(output)).subarray(0, 2).toString()).toBe('PK');
    await page.getByLabel('导回外部改稿').setInputFiles(source);
    await expect(page.getByRole('button', { name: '已导回新候选' })).toBeVisible();
    await expect(page.locator('.versions .version')).toHaveCount(2);
    await page.getByRole('link', { name: '打开审阅', exact: true }).click();
    await page.getByLabel('比较基准').selectOption({ label: await page.getByLabel('比较基准').locator('option').nth(1).innerText() });
    await expect(page.getByRole('img', { name: /原图/ }).first()).toBeVisible();
  } finally { await app.stop(); }
});

test('a real Agent uses a fixed version ID to produce a local crop without sending image bytes', async ({ page }, info) => {
  test.skip(process.env.ART_WORKBENCH_REAL_API !== '1' || process.env.ART_WORKBENCH_ASSET_METADATA_APPROVED !== '1',
    'Requires explicit approval to transmit this fixture asset metadata to the chosen provider; not covered by generic live API testing.');
  test.setTimeout(180000);
  const app = await server();
  try {
    await configureRealChat(app.url);
    await page.goto(app.url);
    await page.getByLabel('项目名称').fill('真实 Agent 本地工具');
    await page.getByRole('button', { name: '创建项目' }).click();
    await page.getByRole('navigation', { name: '工作区' }).getByRole('link', { name: '作品', exact: true }).click();
    await page.locator('input[type=file]').setInputFiles(source);
    await expect(page.getByRole('row', { name: /lantern\.png/ })).toHaveCount(1);
    await page.getByRole('link', { name: '设置与维护', exact: true }).click();
    await expect(page.locator('.connection-item').first()).toBeVisible();
    await page.getByRole('navigation', { name: '工作区' }).getByRole('link', { name: '对话', exact: true }).click();
    await page.getByRole('button', { name: '开始对话', exact: true }).click();
    const project = new URLSearchParams(new URL(page.url()).hash.slice(1)).get('project')!;
    const snapshot = await (await page.request.get(app.url + '/api/v2/projects/' + project + '/workbench')).json();
    const version = snapshot.assets[0].versions[0].id as string;
    await page.getByLabel('给美术助手的消息').fill(
      '请用固定版本 ' + version + '，从左 20、上 20 开始裁切 393×761，给我一个本地裁切候选。' +
      '此轮仅使用 local.crop@1。当前消息没有图片引用，请保留这种输入方式。',
    );
    await page.getByRole('button', { name: '发送', exact: true }).click();
    const result = page.getByRole('link', { name: '审阅这个候选', exact: true });
    await expect(result).toBeVisible({ timeout: 150000 });
    await result.click();
    await expect(page.getByRole('img', { name: '候选 1 · lantern.png' })).toBeVisible();
    await expect(page.getByRole('complementary', { name: '版本审阅' }).getByText('尚未采用', { exact: true })).toBeVisible();
    await page.screenshot({ path: info.outputPath('real-agent-crop.png') });
  } finally { await app.stop(); }
});

test('metadata menu, keyboard rename and recoverable trash operate on the chosen asset', async ({ page }) => {
  const app = await server();
  try {
    await page.goto(app.url);
    await page.getByLabel('项目名称').fill('作品信息与恢复');
    await page.getByRole('button', { name: '创建项目' }).click();
    await page.getByRole('navigation', { name: '工作区' }).getByRole('link', { name: '作品', exact: true }).click();
    await page.locator('input[type=file]').setInputFiles(source);
    const row = page.getByRole('row', { name: /lantern\.png/ });
    await row.click();
    await row.press('F2');
    await page.getByRole('dialog', { name: '重命名作品' }).getByLabel('作品名称').fill('不应保存的名称');
    await page.getByRole('dialog', { name: '重命名作品' }).getByLabel('作品名称').press('Escape');
    await expect(row).toHaveCount(1);
    await row.press('F2');
    const dialog = page.getByRole('dialog', { name: '重命名作品' });
    await expect(dialog.getByLabel('作品名称')).toHaveValue('lantern.png');
    await dialog.getByLabel('作品名称').fill('夜林提灯');
    await dialog.getByRole('button', { name: '保存作品信息' }).click();
    const renamed = page.getByRole('row', { name: /夜林提灯/ });
    await expect(renamed).toBeVisible();
    await renamed.getByRole('button', { name: '作品操作 夜林提灯' }).click();
    await page.getByRole('menuitem', { name: '编辑标签' }).click();
    await page.getByLabel('标签（逗号分隔）').fill('森林，道具');
    await page.getByRole('button', { name: '保存作品信息' }).click();
    await renamed.click({ button: 'right' });
    await page.getByRole('menuitem', { name: '移到回收站' }).click();
    await expect(renamed).toHaveCount(0);
    await page.getByRole('link', { name: '设置与维护', exact: true }).click();
    await page.getByRole('button', { name: '工作区与数据', exact: true }).click();
    await expect(page.getByText('森林，道具', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: '恢复此作品' }).click();
    await page.getByRole('navigation', { name: '工作区' }).getByRole('link', { name: '作品', exact: true }).click();
    await expect(renamed).toBeVisible();
    await renamed.dblclick();
    await page.getByRole('link', { name: '打开审阅', exact: true }).click();
    await page.getByRole('button', { name: '采用当前版本', exact: true }).click();
    await page.getByRole('link', { name: '返回作品', exact: true }).click();
    await renamed.click({ button: 'right' });
    await page.getByRole('menuitem', { name: '移到回收站' }).click();
    await expect(page.getByText('引用保护：当前采用。原文件没有移动。')).toBeVisible();
    await expect(renamed).toBeVisible();
  } finally { await app.stop(); }
});
