import { spawn } from 'node:child_process';
import { mkdtemp, realpath, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import type { APIRequestContext } from '@playwright/test';

export const repo = resolve(import.meta.dirname, '../../..');
export const lantern = join(repo, 'art_workbench', 'data', 'samples', 'lantern.png');
export const python = process.env.ART_WORKBENCH_PYTHON
  ?? join(repo, '.venv-art', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
export async function localServer(prepare?: (root: string) => Promise<void>) {
  const root = await mkdtemp(join(tmpdir(), 'art-deepening-'));
  if (prepare) await prepare(root);
  const process = spawn(python, ['-X', 'utf8', '-m', 'art_workbench', 'serve', '--port', '0', '--data-root', root],
    { cwd: repo, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
  let error = '';
  process.stderr.on('data', (data) => { error += String(data); });
  const reader = createInterface({ input: process.stdout });
  const url = await new Promise<string>((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error(error)), 15000);
    reader.once('line', (line) => { clearTimeout(timeout); resolve(line); });
    process.once('error', reject);
  });
  return { url, root, async stop() {
    const done = new Promise<void>((resolve) => process.once('close', () => resolve()));
    process.kill(); await done;
    const actual = await realpath(root), parent = await realpath(tmpdir());
    if (dirname(actual) === parent && basename(actual).startsWith('art-deepening-')) await rm(actual, { recursive: true });
  } };
}
export async function command(request: APIRequestContext, url: string, path: string, data: object) {
  const boot = await (await request.get(url + '/api/v2/bootstrap')).json();
  const response = await request.post(url + '/api/v2' + path, { data,
    headers: { 'Idempotency-Key': crypto.randomUUID(), 'X-Workbench-Token': boot.write_token, 'X-Workspace-Epoch': boot.store_epoch } });
  if (!response.ok()) throw new Error(await response.text());
  return response.json();
}
