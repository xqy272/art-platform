export type Project = { id: string; title: string; created_at: string; kind?: 'art' | 'experiment'; archived?: boolean;
  cover_url?: string | null; asset_count?: number };
export type Version = {
  id: string; asset_id: string; parent_id: string | null; work_id: string | null;
  sha256: string; width: number; height: number; bytes: number; created_at: string; media_url: string;
  media_kind?: string; manifest?: Record<string, unknown>; files?: { name: string; sha256: string; url: string }[];
  title?: string;
};
export type Crop = { x: number; y: number; width: number; height: number };
export type Adoption = { asset_id: string; slot: string; version_id: string | null; adoption_rev: number };
export type Asset = {
  id: string; project_id: string; name: string; versions: Version[]; adoption: Adoption;
  object_key?: string | null; slot?: string | null; group_name?: string | null;
  metadata_rev?: number; tags?: string[]; trashed?: boolean;
};
export type Work = {
  id: string; project_id: string; base_version_id: string | null; method: string; params: Record<string, unknown> & Partial<Crop>;
  state: string; version_id: string | null; plan_rev?: number; proposal_hash?: string;
  connection?: { name: string; model: string; base_url: string } | null;
  refs?: { version_id: string; role: string }[];
  origin_turn?: string | null;
  title?: string; method_name?: string;
  context?: { spec?: { rev: number; text: string }; handoff?: { id: string; host:string|null; transport:string } };
  error: { code: string; message: string } | null; created_at: string;
};
export type Delivery = {
  id: string; version_id: string; sha256: string; bytes: number; created_at: string; download_url: string;
};
export type Snapshot = {
  project: Project; assets: Asset[]; work: Work[]; deliveries: Delivery[];
  cursor: { store_epoch: string; seq: number };
};
type Bootstrap = {
  application: string; schema_version: number; store_epoch: string; write_token: string;
};

export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string, message: string, readonly details: Record<string, unknown> = {}) {
    super(message);
    this.name = 'ApiError';
  }
}

const prefix = '/api/v2';
const pendingKeys = new Map<string, string>();

export function stored(key: string) {
  try { return localStorage.getItem(key); } catch { return null; }
}

export function save(key: string, value: string | null) {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch { /* Storage can be disabled; the current session remains usable. */ }
}

async function digest(data: ArrayBuffer | Uint8Array<ArrayBuffer>) {
  const hash = await crypto.subtle.digest('SHA-256', data);
  return Array.from(new Uint8Array(hash), (byte) => byte.toString(16).padStart(2, '0')).join('');
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(prefix + path, { cache: 'no-store', redirect: 'error', ...init });
  const result = await response.json().catch(() => null);
  if (!response.ok) {
    throw new ApiError(response.status, result?.error?.code ?? 'request_failed',
      result?.error?.message ?? '本地服务没有返回有效回执。', result?.error ?? {});
  }
  return result as T;
}

async function bootstrap() {
  const boot = await request<Bootstrap>('/bootstrap');
  if (boot.application !== 'local-art-workbench' || boot.schema_version !== 2) {
    throw new ApiError(409, 'wrong_service', '当前端口没有兼容的美术服务。');
  }
  return boot;
}

async function command<T>(path: string, method: 'POST' | 'PUT', body: BodyInit, fingerprint: string,
  headers: Record<string, string> = {}) {
  const boot = await bootstrap();
  const identity = 'workbench:pending:' + await digest(new TextEncoder().encode(
    JSON.stringify([boot.store_epoch, method, path, fingerprint]),
  ));
  const key = pendingKeys.get(identity) ?? stored(identity) ?? crypto.randomUUID();
  pendingKeys.set(identity, key);
  save(identity, key);

  const send = (binding: Bootstrap) => request<T>(path, { method, body, headers: {
    'Content-Type': 'application/json',
    ...headers,
    'Idempotency-Key': key,
    'X-Workbench-Token': binding.write_token,
    'X-Workspace-Epoch': binding.store_epoch,
  } });
  const clear = () => {
    pendingKeys.delete(identity);
    save(identity, null);
  };
  try {
    let result: T;
    try { result = await send(boot); } catch (error) {
      if (!(error instanceof ApiError) || error.code !== 'write_identity_expired') throw error;
      const renewed = await bootstrap();
      if (renewed.store_epoch !== boot.store_epoch) {
        throw new ApiError(409, 'workspace_changed', '工作区已更换，原提交没有重发。');
      }
      result = await send(renewed);
    }
    clear();
    return result;
  } catch (error) {
    // If the connection dropped after commit, submit the same key next time.
    if (error instanceof ApiError && error.status >= 400 && error.status < 500 && error.status !== 408) clear();
    throw error;
  }
}

export function write<T>(path: string, body: object, method: 'POST' | 'PUT' = 'POST') {
  const json = JSON.stringify(body);
  return command<T>(path, method, json, json);
}

export async function writeArchive<T>(path: string, archive: Uint8Array<ArrayBuffer>) {
  return command<T>(path, 'POST', archive, await digest(archive), { 'Content-Type': 'application/zip' });
}

export const api = {
  bootstrap: (signal?: AbortSignal) => request<Bootstrap>('/bootstrap', { signal }),
  projects: (signal?: AbortSignal) => request<Project[]>('/projects?covers=1', { signal }),
  snapshot: (project: string, signal?: AbortSignal) => request<Snapshot>(
    '/projects/' + encodeURIComponent(project) + '/workbench', { signal },
  ),
  project: (title: string) => write<Project>('/projects', { title }),
  async upload(project: string, file: File) {
    const ext = file.name.toLowerCase().split('.').at(-1) ?? '';
    const types: Record<string, string> = { png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', webp: 'image/webp', zip: 'application/zip', mp4: 'video/mp4' };
    const type = types[ext];
    if (!type) throw new ApiError(415, 'unsupported_media', '请选择 PNG、JPEG、WebP、MP4 或带预览的媒体源 ZIP。');
    const limit = ['zip', 'mp4'].includes(ext) ? 128 : 24;
    if (file.size > limit * 1024 * 1024) throw new ApiError(413, 'media_too_large', '此类素材最多 ' + limit + ' MiB。');
    const fingerprint = JSON.stringify([file.name, await digest(await file.arrayBuffer())]);
    return command<{ asset_id: string; version: Version; same_content_asset_id: string | null }>(
      '/projects/' + project + '/imports', 'POST', file, fingerprint,
      { 'Content-Type': type, 'X-File-Name': encodeURIComponent(file.name) },
    );
  },
  crop: (project_id: string, base_version_id: string, rect: Crop) =>
    write<{ id: string }>('/work-orders', { project_id, base_version_id, method: 'local.crop@1', rect }),
  adopt: (asset: string, version_id: string, rev: number) => command<Adoption>(
    '/assets/' + asset + '/adoption/default', 'PUT', JSON.stringify({ version_id }),
    JSON.stringify([version_id, rev]), { 'If-Match': '"adopt-' + rev + '"' },
  ),
  deliver: (project_id: string, version_id: string) => write<Delivery>('/deliveries', { project_id, version_id }),
  work: (body: object) => write<{ id: string; state: string }>('/work-orders', body),
  control: (id: string, body: object) => write<unknown>('/work-orders/' + id + '/control', body),
  review: (version: string, verdict: 'adoptable' | 'revise' | 'reject', note: string) =>
    write<unknown>('/versions/' + version + '/reviews', { verdict, note }),
  metadata: (asset: Asset, name: string, tags: string[]) => write<Asset>('/assets/' + asset.id + '/metadata',
    { name, tags, expected_rev: asset.metadata_rev ?? 0 }),
  trash: (asset: Asset, trashed: boolean) => write<Asset>('/assets/' + asset.id + '/trash',
    { trashed, expected_rev: asset.metadata_rev ?? 0 }),
  trashList: (project: string, signal?: AbortSignal) => request<{ assets: Asset[] }>('/projects/' + project + '/trash', { signal }),
  async package(file: File) {
    const fingerprint = JSON.stringify([file.name, await digest(await file.arrayBuffer())]);
    return command<{ package_id: string; preview: Record<string, unknown> }>('/maintenance/packages', 'POST', file, fingerprint,
      { 'Content-Type': 'application/zip', 'X-File-Name': encodeURIComponent(file.name) });
  },
  checkout: (version_id: string) => write<{ id?: string; checkout_id?: string; download_url: string }>('/checkouts', { version_id }),
  async checkin(id: string, file: File) {
    const fingerprint = JSON.stringify([file.name, await digest(await file.arrayBuffer())]);
    return command<unknown>('/checkins/' + id, 'POST', file, fingerprint,
      { 'Content-Type': file.name.toLowerCase().endsWith('.png') ? 'image/png' : 'application/zip', 'X-File-Name': encodeURIComponent(file.name) });
  },
};

export type MessageRef = { version_id: string; purpose: string; asset_id?: string; sha256?: string;
  region?: Crop; frames?: { start: number; end: number }; time?: { start: number; end: number }; priority?: number };
export type ChatMessage = {
  id: string; parent_id: string | null; role: 'user' | 'assistant' | 'system' | 'tool';
  text: string; state: string; refs: MessageRef[]; created_at: string;
  work_ids?: string[]; turn_id?: string;
};
export type Turn = {
  id: string; state: string; mode: 'auto' | 'discuss' | 'execute' | 'steer' | 'queue';
  error?: { code: string; message: string } | string | null; created_at: string;
  work_ids?: string[]; message_id?: string; plan?: Plan; models?: Record<string, ModelChoiceResult>;
  queue_rank?: number;
  activity_id?: string; recovery?: { can_resume: boolean; reason?: string };
};
export type Plan = { id: string; rev: number; state: string; proposal_hash: string; goal: string; decision?: string;
  steps: { step_id: string; state: string; work_id?: string; method: string; base?: { version_id: string };
    params: Record<string, unknown> }[] };
export type Activity = {
  id: string; root_id: string; rev: number; proposal_hash: string; title: string; objective: string;
  state: string; status: string; anchor_message_id: string; message_id: string; turn_ids: string[];
  steps: { id: string; title: string; state: string; work_id?: string; summary?: string }[];
  works: { id: string; state: string; method: string }[];
  versions: { id: string; asset_id: string; name: string; kind: string }[];
  pending_outputs: string[]; deliverables: { label: string; kind: string }[];
  review?: { outcome: string; note?: string };
  active_turns: { id: string; state: string }[];
  attempt_errors: { turn_id: string; error: { code?: string; message?: string } }[];
  decision?: { kind: string; summary: string; detail?: string; hash: string; version_id?: string; requires_choice?: boolean;
    options: { id: string; label: string }[] };
};
export type ModelChoiceResult = { state: string; source: string; connection_id?: string; connection_rev?: number;
  name?: string; model?: string; protocol?: string };
export type ModelChoice = { mode: 'inherit' | 'explicit' | 'disabled'; connection_id?: string; connection_rev?: number };
export type ModelSettings = { settings_rev: number; choices: Record<string, ModelChoice>;
  resolved: Record<string, ModelChoiceResult> };
export type ConversationBrief = { id: string; title: string; project_id?: string; updated_at?: string; head_id?: string };
export type Conversation = ConversationBrief & { project_id: string; head_id: string | null; messages: ChatMessage[]; turns: Turn[];
  activities?: Activity[] };
export type Connection = {
  id: string; config_version: number; kind: 'chat' | 'image' | 'video' | 'cli';
  name: string; base_url: string; model: string; protocol: string; is_default: boolean;
  has_key: boolean; status: string; last_checked_at?: string | null; capabilities?: Record<string, unknown>;
  defaults?: Record<string, unknown>;
};
export type Reference = {
  id: string; version_id: string; purpose: string; note: string; asset_name: string;
  media_url: string; width: number; height: number;
  region?: Crop;
};
export type Method = {
  id: string; name?: string; status?: string; inputs?: unknown; params?: unknown;
  description?: string; available?: boolean; reason?: string; [key: string]: unknown;
  experience?: {
    version: string; sources: (string | { title?: string; url?: string })[];
    steps: string[]; checks: string[]; limits: string[];
    local_review?: { revision: number; notes: string; result_version_id: string };
    examples: { label: string; url?: string; expectation: string; kind: string; id?: string;
      preview_url?: string; revision?: string; negative?: string }[];
    status: 'published' | 'experimental';
  };
};
export type ReferenceState = { references: Reference[]; methods: Method[]; spec: { rev: number; text: string } };
export type SearchResults = {
  assets: Asset[]; messages: { id: string; conversation_id: string; text: string; role: string }[];
  references: Reference[]; work: Work[];
};

export const studio = {
  conversations: (project: string, signal?: AbortSignal) => request<{ conversations: ConversationBrief[] }>(
    '/projects/' + project + '/conversations', { signal }),
  createConversation: (project: string, title: string) => write<ConversationBrief>(
    '/projects/' + project + '/conversations', { title }),
  conversation: (id: string, signal?: AbortSignal) => request<Conversation>('/conversations/' + id, { signal }),
  send: (id: string, body: { text: string; parent_id: string | null; refs: MessageRef[]; mode?: Turn['mode'];
    entry_action?: 'send' | 'steer' | 'queue'; target_turn_id?: string; settings_rev?: number; task_id?: string; task_rev?: number }) =>
    write<{ message_id: string; turn_id: string }>('/conversations/' + id + '/messages', body),
  control: (id: string, action: 'stop' | 'resume') => write<unknown>('/turns/' + id + '/control', { action }),
  queue: (id: string, body: object) => write<unknown>('/turns/' + id + '/queue', body),
  connections: (signal?: AbortSignal) => request<{ connections: Connection[] }>('/connections', { signal }),
  connection: (body: object) => write<Connection>('/connections', body),
  checkConnection: (id: string) => write<{ status: string; message?: string; models?: string[] }>(
    '/connections/' + id + '/check', {}),
  probeConnection: (body: object) => write<{ status: string; message: string; unverified: string[]; models: string[] }>(
    '/connections/probe', body),
  modelSettings: (id: string, signal?: AbortSignal) => request<ModelSettings>('/conversations/' + id + '/settings', { signal }),
  setModels: (id: string, body: { settings_rev: number; choices: Record<string, ModelChoice> }) =>
    write<ModelSettings>('/conversations/' + id + '/settings', body, 'PUT'),
  planDecision: (id: string, plan_rev: number, proposal_hash: string, action: 'confirm' | 'dismiss') =>
    write<Plan>('/plans/' + id + '/decision', { action, plan_rev, proposal_hash }),
  resolveReview: (task: Activity, choice: string) => write<Plan>('/plans/' + task.id + '/resolve-review', {
    plan_rev: task.rev, proposal_hash: task.proposal_hash, decision_hash: task.decision?.hash, choice,
  }),
  references: (project: string, signal?: AbortSignal) => request<ReferenceState>(
    '/projects/' + project + '/references', { signal }),
  addReference: (project: string, version_id: string, purpose: string, note: string, scope?:{region:Crop}) => write<Reference>(
    '/projects/' + project + '/references', { version_id, purpose, note, ...(scope?{scope}:{}) }),
  publishSpec: (project: string, text: string, expected_rev: number) => write<{ rev: number; text: string }>(
    '/projects/' + project + '/spec', { text, expected_rev }),
  methods: (signal?: AbortSignal) => request<{ methods: Method[] }>('/methods', { signal }),
  search: (project: string, query: string, signal?: AbortSignal) => request<SearchResults>(
    '/projects/' + project + '/search?q=' + encodeURIComponent(query), { signal }),
  continuation: (project: string, signal?: AbortSignal) => request<{
    snapshot: Snapshot; conversations: ConversationBrief[]; references: Reference[];
    decisions: { id: string; title?: string; message?: string; [key: string]: unknown }[];
  }>('/projects/' + project + '/continuation', { signal }),
};

export function readable(error: unknown) {
  return error instanceof ApiError ? error.message : '未收到本地服务的回执。可重新连接后核对原提交。';
}
