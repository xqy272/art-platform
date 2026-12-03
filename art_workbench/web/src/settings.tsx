import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import { Button, Input, Label, TextArea, TextField } from 'react-aria-components';
import { ApiError, api, readable, request, save, stored, studio, write } from './api';
import type { Connection, Snapshot } from './api';
import { href } from './navigation';
import type { Route } from './navigation';
import { Alert, Icon, useAction } from './ui';
import type { IconName } from './ui';
import { IntegrationStatus } from './integrations';

type ConnectionDraft = {
  name: string; kind: Connection['kind']; base_url: string; model: string; protocol: string; is_default: boolean;
  defaults?: Record<string, unknown>;
};
type Maintenance = {
  space: {
    bytes: { referenced_blobs: number; unreferenced_blobs: number; database: number; cache: number; trash: number };
    counts: Record<string, number>; free_bytes: number; archived_projects: number; cleanup_retention_seconds: number;
  };
  cleanup: {
    candidates: { sha256: string; bytes: number }[]; reclaimable_bytes: number; retention_seconds: number;
    minimum_age_seconds: number; action: string;
  };
  pending_reconciliation: number;
};
const empty: ConnectionDraft = { kind: 'chat', name: '', base_url: '', model: '', protocol: 'responses', is_default: true };
const kindNames = { chat: '对话与读图', image: '图像生成与编辑', video: '视频生成', cli: 'JSON 协议适配器' };
const statusNames: Record<string, string> = {
  configured: '已配置，尚未验证制作', checked: '连接已检查', available: '连接可用',
  unconfigured: '未配置', failed: '连接检查失败', verified: '已验证标注的能力',
  connection_checked: '只读目录已检查', probe_unavailable: '无可用的只读能力探针',
  probe_failed: '只读检查未通过', missing_dependency: '缺少可执行文件',
};
function bytes(size: number) {
  if (size < 1024) return size + ' B';
  if (size < 1024 * 1024) return (size / 1024).toFixed(1) + ' KiB';
  if (size < 1024 * 1024 * 1024) return (size / (1024 * 1024)).toFixed(1) + ' MiB';
  return (size / (1024 * 1024 * 1024)).toFixed(1) + ' GiB';
}

const settingsSections = [
  { id: 'general', name: '常规与外观', icon: 'half' }, { id: 'models', name: '模型与连接', icon: 'chat' },
  { id: 'tools', name: '工具环境', icon: 'branch' }, { id: 'usage', name: '使用情况', icon: 'work' },
  { id: 'data', name: '工作区与数据', icon: 'archive' },
] as const satisfies readonly {id:string; name:string; icon:IconName}[];

export function Settings({ snapshot, route, dark, setDark, sidebar, toggleSidebar }: {
  snapshot: Snapshot; route: Route; dark:boolean; setDark:(dark:boolean)=>void; sidebar:boolean; toggleSidebar:()=>void;
}) {
  const client = useQueryClient();
  const connections = useQuery({ queryKey: ['connections'], queryFn: ({ signal }) => studio.connections(signal) });
  const action = useAction();
  const [editing, setEditing] = useState<Connection | 'new' | null>(null);
  const [checks, setChecks] = useState<Record<string, string>>({});
  const [section, setSection] = useState(() => settingsSections.find(item => item.id === route.query)?.id ?? 'models');
  const refresh = () => client.invalidateQueries({ queryKey: ['connections'] });
  return <section className="page settings-page">
    <div className="page-heading workbench-page-heading"><div><h1>设置与维护</h1><p>{snapshot.project.title}</p></div>
      <a className="button secondary" href={route.from ? '#' + route.from : href({ project: snapshot.project.id, view: 'home' })}>
        <Icon name="back" />返回工作</a></div>
    <div className="settings-layout">
    <nav className="settings-sections" aria-label="设置分区">
      {settingsSections.map(({id,name,icon}) => <Button key={id} className="button subtle" aria-pressed={section === id} onPress={() => setSection(id)}>
        <Icon name={icon} />{name}</Button>)}
    </nav>
    <div className="settings-content">
    {section === 'models' && <><div className="section-block"><div className="between"><h2>模型与连接</h2>
      <Button className="button primary" onPress={() => setEditing('new')}><Icon name="plus" />添加连接</Button></div>
      <p className="muted section-empty">切换默认连接后，新制作使用新的设置。</p>
      <Alert value={action.error || (connections.isError ? readable(connections.error) : '')} />
      {editing === 'new' && <ConnectionForm key="new" scope={snapshot.cursor.store_epoch} connection={null}
        onSaved={async () => { await refresh(); setEditing(null); }} onCancel={() => setEditing(null)} />}
      {(['chat', 'image', 'video', 'cli'] as const).map((kind) => {
        const group = connections.data?.connections.filter((c) => c.kind === kind) ?? [];
        return <div key={kind} className="connection-group"><h3>{kindNames[kind]}</h3>
          {!group.length ? <p className="muted section-empty">{connections.isLoading ? '正在读取…' : '未配置。可按需要接入，不影响其它已支持功能。'}</p>
            : group.map((c) => <article className="connection-item" key={c.id}>
              <div className="between"><strong>{c.name}</strong><span className="badge">{c.is_default ? '新工作默认' : '可选连接'}</span></div>
              <p>{c.model || '由运行器指定'}</p><p className="muted connection-address">{c.base_url}</p>
              <p className="muted">{statusNames[c.status] ?? c.status} · {c.has_key ? '凭据已保存' : '未保存凭据'}</p>
              {c.kind === 'image' && c.defaults?.image_edit === false && <p className="muted">只允许文生图。</p>}
              {c.last_checked_at && <p className="muted">最近检查：{new Date(c.last_checked_at).toLocaleString('zh-CN')}</p>}
              <div className="actions compact"><Button className="button secondary" onPress={() => setEditing(c)}>编辑连接</Button>
                <Button className="button secondary" isDisabled={action.busy} onPress={() => void action.run(async () => {
                  const result = await studio.checkConnection(c.id);
                  setChecks((old) => ({ ...old, [c.id]: result.message ?? (result.status === 'ok' ? '连接检查通过；制作能力需按对应方法实测。' : result.status) }));
                  await refresh();
                })}>检查连接</Button></div>
              {checks[c.id] && <p className="hint" role="status">{checks[c.id]}</p>}
              {editing !== 'new' && editing?.id === c.id && <ConnectionForm key={c.id} scope={snapshot.cursor.store_epoch} connection={c}
                onSaved={async () => { await refresh(); setEditing(null); }} onCancel={() => setEditing(null)} />}
              {c.capabilities && Object.keys(c.capabilities).length > 0 && <details><summary>验证范围</summary>
                <pre className="safe-details">{JSON.stringify(c.capabilities, null, 2)}</pre></details>}
            </article>)}
        </div>;
      })}
      <p className="muted section-empty">检查连接只读取服务能力，不发送生成请求。能对话不等于支持参考图或蒙版编辑。</p>
    </div></>}
    {section==='general'&&<><section className="section-block"><h2>常规与外观</h2>
      <div className="setting-row"><div><strong>界面主题</strong><p className="muted">用于工作区与控件。画布底色在审阅中设置。</p></div>
        <div className="segmented" aria-label="主题"><Button className="button subtle" aria-pressed={!dark} onPress={()=>setDark(false)}>浅色</Button>
          <Button className="button subtle" aria-pressed={dark} onPress={()=>setDark(true)}>深色</Button></div></div>
      <div className="setting-row"><div><strong>工作区左栏</strong><p className="muted">显示项目、作品分类和制作入口。</p></div>
        <Button className="button secondary" aria-pressed={sidebar} onPress={toggleSidebar}>{sidebar ? '已展开' : '已收起'}</Button></div>
    </section><section className="section-block"><h2>键盘操作</h2>
      <dl className="shortcut-list"><div><dt>查找当前项目</dt><dd><kbd>Ctrl</kbd> <kbd>K</kbd></dd></div>
        <div><dt>快速预览已选作品</dt><dd><kbd>Space</kbd></dd></div>
        <div><dt>重命名已选作品</dt><dd><kbd>F2</kbd></dd></div>
        <div><dt>审阅画布内逐帧定位</dt><dd><kbd>←</kbd> <kbd>→</kbd></dd></div></dl></section></>}
    {section==='usage'&&<Budget snapshot={snapshot} />}
    {section === 'tools' && <><ToolEnvironment /><IntegrationStatus online /></>}
    {section === 'data' && <><MaintenancePanel snapshot={snapshot} />
    <RestoreAndLegacy snapshot={snapshot} />
    <LegacyHistory snapshot={snapshot} />
    <ArchiveProject snapshot={snapshot} />
    <Trash snapshot={snapshot} />
    <div className="section-block"><h2>交付记录</h2><p className="muted">交付包固定版本，不会随之后的采用变化。</p>
      <a className="button secondary" href={href({ project: snapshot.project.id, view: 'delivery' })}><Icon name="delivery" />查看本项目交付</a></div>
    </>}
    </div></div>
  </section>;
}

function Trash({ snapshot }: { snapshot: Snapshot }) {
  const query = useQuery({ queryKey: ['trash', snapshot.project.id], queryFn: ({ signal }) => api.trashList(snapshot.project.id, signal) });
  const client = useQueryClient();
  const action = useAction();
  return <div className="section-block"><h2>回收站</h2><p className="muted">恢复作品会保留原版本和名称，不会重新制作。</p>
    {query.data?.assets.length ? <div className="records">{query.data.assets.map((asset) => <article key={asset.id}>
      <div><strong>{asset.name}</strong><p className="muted">{asset.tags?.join('，') || '没有标签'}</p></div>
      <Button className="button secondary" isDisabled={action.busy} onPress={() => void action.run(async () => {
        await api.trash(asset, false);
        await Promise.all([query.refetch(), client.invalidateQueries({ queryKey: ['workbench', snapshot.project.id] })]);
      })}>恢复此作品</Button>
    </article>)}</div> : <p className="muted section-empty">{query.isLoading ? '正在读取…' : '没有移入回收站的作品。'}</p>}
    <Alert value={action.error || (query.isError ? readable(query.error) : '')} />
  </div>;
}

function ToolEnvironment() {
  const query = useQuery({ queryKey: ['methods'], queryFn: ({ signal }) => studio.methods(signal) });
  return <div className="section-block"><h2>工具环境</h2><p className="muted">每种工序分别报告实际依赖；可运行不表示艺术效果或所有源格式已验证。</p>
    <div className="records">{query.data?.methods.filter((m) => !m.id.startsWith('provider.')).map((m) =>
      <article key={m.id}><div><strong>{m.name ?? m.id}</strong><p>{m.id}</p>
        <p className="muted">{m.reason ?? (m.available === false ? '缺少依赖' : '本机工序可用')}</p></div>
        <span className="badge">{m.available === false ? '需配置环境' : '已安装'}</span></article>)}</div>
    <Alert value={query.isError ? readable(query.error) : ''} />
  </div>;
}

function ArchiveProject({ snapshot }: { snapshot: Snapshot }) {
  const client = useQueryClient();
  const projects = useQuery({ queryKey: ['projects'], queryFn: ({ signal }) => api.projects(signal) });
  const action = useAction();
  const current = projects.data?.find((p) => p.id === snapshot.project.id);
  return <div className="section-block"><h2>项目归档</h2>
    <p className="muted">归档保留作品、源和制作记录，可随时取消归档。它不释放文件空间。</p>
    <Button className="button secondary" isDisabled={action.busy || !current} onPress={() => void action.run(async () => {
      await write('/projects/' + snapshot.project.id + '/archive', { archived: !current?.archived });
      await client.invalidateQueries({ queryKey: ['projects'] });
    })}>{current?.archived ? '取消归档此项目' : '归档此项目'}</Button>
    <Alert value={action.error} />
  </div>;
}

function Budget({ snapshot }: { snapshot: Snapshot }) {
  const path = '/projects/' + snapshot.project.id + '/budget';
  const query = useQuery({ queryKey: ['budget', snapshot.project.id], queryFn: ({ signal }) =>
    request<{ max_requests: number | null; reserved: number; settled: number }>(path, { signal }) });
  const [limit, setLimit] = useState<string | null>(null);
  const action = useAction();
  const value = limit ?? (query.data?.max_requests == null ? '' : String(query.data.max_requests));
  const valid = value.trim() === '' || Number.isSafeInteger(Number(value)) && Number(value) >= 0;
  return <div className="section-block"><h2>本项目模型请求用量</h2>
    <p className="muted">默认不限制次数。统计包含助手对话、结果检查和媒体请求；实际费用以服务商账单为准。</p>
    {query.data && <p className="hint">已完成 {query.data.settled} 次 · 在途或待核对 {query.data.reserved} 次 · {query.data.max_requests == null
      ? '未设置次数限制' : '你设置的累计上限 ' + query.data.max_requests + ' 次'}</p>}
    <form className="budget-form" onSubmit={(e) => {
      e.preventDefault();
      void action.run(async () => {
        await write(path, { max_requests: value.trim() === '' ? null : Number(value) }); await query.refetch(); setLimit(null);
      });
    }}><label className="field-label">可选累计请求上限<input className="input" type="number" min={0} step={1}
      placeholder="留空表示不限次数" value={value} onChange={(e) => setLimit(e.target.value)} /></label>
      <Button className="button secondary" type="submit" isDisabled={action.busy || !query.data || !valid}>保存限制设置</Button></form>
    <Alert value={action.error || (query.isError ? readable(query.error) : '')} />
  </div>;
}

function LegacyHistory({ snapshot }: { snapshot: Snapshot }) {
  const listing = useQuery({ queryKey: ['legacy-scopes', snapshot.project.id], queryFn: ({ signal }) =>
    request<{ scopes: { source_id: string; conversation_id: string; title: string }[] }>('/projects/' + snapshot.project.id + '/legacy-scopes', { signal }) });
  const [selected, setSelected] = useState<{ source_id: string; conversation_id: string } | null>(null);
  const history = useQuery({
    queryKey: ['legacy-history', selected?.source_id, selected?.conversation_id], enabled: !!selected,
    queryFn: ({ signal }) => request<{ records: { kind: string; payload: { role?: string; text?: string; created?: number; [key: string]: unknown } }[];
      files: { name: string; version_id?: string; asset_id?: string; download_url?: string; record_id?: string }[]; read_only: boolean }>(
        '/legacy-scopes/' + selected!.source_id + '/conversations/' + selected!.conversation_id, { signal }),
  });
  if (!listing.data?.scopes.length) return null;
  return <div className="section-block"><h2>接管的历史记录</h2><p className="muted">保留旧消息和任务身份，历史整组审阅不转换成新单项采用。</p>
    {listing.data.scopes.map((scope) => <Button className="button secondary" key={scope.source_id + scope.conversation_id}
      onPress={() => setSelected(scope)}>{scope.title || '原美术会话'}</Button>)}
    {history.isError && <Alert value={readable(history.error)} />}
    {history.data && <div className="legacy-history">
      {history.data.records.filter((record) => record.kind === 'messages').sort((a, b) => Number(a.payload.created ?? 0) - Number(b.payload.created ?? 0)).map((record, index) => <article className="legacy-message" key={index}>
        <strong>{record.payload.role === 'user' ? '你（原会话）' : record.payload.role === 'assistant' ? '原助手' : '原记录'}</strong>
        <p>{record.payload.text ?? '此记录没有正文。'}</p>
      </article>)}
      {!!history.data.files.length && <details><summary>接管的原文件</summary>{history.data.files.map((file) => <div key={file.record_id + ':' + file.name} className="actions compact">
        <span>{file.name}</span>{file.version_id && file.asset_id && <a className="button secondary" href={href({
          project: snapshot.project.id, view: 'edit', asset: file.asset_id, version: file.version_id,
        })}>查看作品</a>}{file.download_url && <a className="button secondary" href={file.download_url} download={file.name}>下载原件</a>}</div>)}</details>}
      <details><summary>原任务与收据详情（只读）</summary><pre className="safe-details">{JSON.stringify(history.data, null, 2)}</pre></details>
    </div>}
  </div>;
}

type LegacyPreview = {
  source_id: string; conversations: {
    id: string; title: string; imported_project_id?: string | null;
    uploads: { id: string; name: string; kind: string; bytes: number; issue?: string | null }[];
    artifacts: { id: string; kind: string; usable: boolean }[];
    tasks: { id: string; state: string; needs_reconciliation: boolean }[];
  }[];
};
function RestoreAndLegacy({ snapshot }: { snapshot: Snapshot }) {
  const client = useQueryClient();
  const action = useAction();
  const [packageInfo, setPackageInfo] = useState<{ package_id: string; preview: Record<string, unknown> } | null>(null);
  const [target, setTarget] = useState('');
  const [title, setTitle] = useState('');
  const [legacyRoot, setLegacyRoot] = useState(stored('workbench:legacy-path') ?? '');
  const [legacySource, setLegacySource] = useState('');
  const [legacy, setLegacy] = useState<LegacyPreview | null>(null);
  const [conversations, setConversations] = useState<Set<string>>(new Set());
  const [uploads, setUploads] = useState<Set<string>>(new Set());
  const [artifacts, setArtifacts] = useState<Set<string>>(new Set());
  const [result, setResult] = useState('');
  const toggle = (set: React.Dispatch<React.SetStateAction<Set<string>>>, id: string) =>
    set((previous) => { const next = new Set(previous); next.has(id) ? next.delete(id) : next.add(id); return next; });
  return <div className="section-block">
    <h2>恢复、导入和接管</h2>
    <div className="maintenance-grid">
      <article><h3>检查备份或项目包</h3><p className="muted">先校验包内容，再决定恢复到新位置或导入为新项目。</p>
        <label className="package-input">选择 ZIP<input type="file" accept=".zip,application/zip" aria-label="检查 ZIP 项目或备份" onChange={(e) => {
          const file = e.target.files?.[0]; e.target.value = '';
          if (file) void action.run(async () => {
            setPackageInfo(null); setResult(''); setPackageInfo(await api.package(file));
          });
        }} /></label>
        {packageInfo && <div className="package-preview"><h4>校验预览</h4>
          <pre className="safe-details">{JSON.stringify(packageInfo.preview, null, 2)}</pre>
          <TextField value={title} onChange={setTitle}><Label className="field-label">导入后的项目名称（可选）</Label><Input className="input" /></TextField>
          {packageInfo.preview.kind === 'art-project' && <Button className="button secondary" isDisabled={action.busy} onPress={() => void action.run(async () => {
            await write('/maintenance/import-project', { package_id: packageInfo.package_id, ...(title.trim() ? { title: title.trim() } : {}) });
            await client.invalidateQueries({ queryKey: ['projects'] }); setResult('项目已导入为新的项目。请从项目列表打开。');
          })}>导入为新项目</Button>}
          {packageInfo.preview.kind === 'workspace-backup' && <>
          <TextField value={target} onChange={setTarget}><Label className="field-label">恢复到新的空目录</Label>
            <Input className="input" placeholder="例如：D:\\ArtWorkspace-Restored" /></TextField>
          <p className="muted">不会覆盖当前项目，不包含旧凭据，未结请求只保留原身份。</p>
          <Button className="button secondary" isDisabled={action.busy || !target.trim()} onPress={() => void action.run(async () => {
            await write('/maintenance/restore', { package_id: packageInfo.package_id, target });
            setResult('已恢复到新位置。请用该目录启动工作台核对作品；没有重新派发外部任务。');
          })}>恢复到这个新目录</Button></>}
        </div>}
      </article>
      <article><h3>接管旧工作台资料</h3><p className="muted">只读扫描旧数据，显式选择会话和素材；旧库不写入，新项目不会猜测单项采用。</p>
        <form onSubmit={(e) => {
          e.preventDefault();
          void action.run(async () => {
            const preview = await request<LegacyPreview>('/legacy?root=' + encodeURIComponent(legacyRoot));
            setLegacy(preview); setConversations(new Set()); setUploads(new Set()); setArtifacts(new Set());
            setLegacySource(legacyRoot);
            save('workbench:legacy-path', legacyRoot);
          });
        }}><TextField value={legacyRoot} onChange={setLegacyRoot} isRequired><Label className="field-label">旧工作台或 data 目录</Label>
          <Input className="input" /></TextField><Button className="button secondary" type="submit" isDisabled={action.busy || !legacyRoot.trim()}>只读预检</Button></form>
        {legacy && <div className="legacy-preview">
          {legacy.conversations.length === 0 ? <p className="muted">此目录没有可接管的美术会话。</p>
            : legacy.conversations.map((c) => <div className="legacy-scope" key={c.id}>
              <label className="checkbox-label"><input type="checkbox" checked={conversations.has(c.id)}
                onChange={() => toggle(setConversations, c.id)} />{c.title}{c.imported_project_id ? '（已有接管记录）' : ''}</label>
              {conversations.has(c.id) && <>
                {c.uploads.map((u) => <label className="checkbox-label" key={u.id}><input type="checkbox" checked={uploads.has(u.id)}
                  disabled={!!u.issue} onChange={() => toggle(setUploads, u.id)} />{u.name} {u.issue ? '（原件缺失或需核对）' : ''}</label>)}
                {c.artifacts.map((a) => <label className="checkbox-label" key={a.id}><input type="checkbox" checked={artifacts.has(a.id)}
                  onChange={() => toggle(setArtifacts, a.id)} />产物 · {a.kind} · {a.id.slice(-6)}</label>)}
                {c.tasks.some((t) => t.needs_reconciliation) && <p className="muted">包含旧未结任务，仅保存身份与记录，不派发。</p>}
              </>}
            </div>)}
          <Button className="button primary" isDisabled={!conversations.size || action.busy} onPress={() => void action.run(async () => {
            const chosenScopes = legacy.conversations.filter((c) => conversations.has(c.id));
            const chosenUploads = new Set(chosenScopes.flatMap((c) => c.uploads.map((u) => u.id)));
            const chosenArtifacts = new Set(chosenScopes.flatMap((c) => c.artifacts.map((a) => a.id)));
            await write('/legacy/import', { root: legacySource, conversation_ids: [...conversations],
              upload_ids: [...uploads].filter((id) => chosenUploads.has(id)),
              artifact_ids: [...artifacts].filter((id) => chosenArtifacts.has(id)) });
            await client.invalidateQueries({ queryKey: ['projects'] }); setResult('所选会话和资料已接管到各自独立项目。旧文件保持原样。');
          })}>接管所选范围</Button>
        </div>}
      </article>
    </div>
    <Alert value={action.error} />{result && <p className="hint" role="status">{result}</p>}
    <p className="muted section-empty">当前项目：{snapshot.project.title}。归档与清理是不同操作；恢复不会修改当前工作区。</p>
  </div>;
}

function ConnectionForm({ connection, scope, onSaved, onCancel }: {
  connection: Connection | null; scope: string; onSaved: () => Promise<void>; onCancel: () => void;
}) {
  const storageKey = 'workbench:connection-draft:' + scope + ':' + (connection?.id ?? 'new');
  const form = useRef<HTMLFormElement>(null);
  useEffect(() => {
    form.current?.querySelector('input')?.focus({ preventScroll: true });
    form.current?.scrollIntoView({ block: 'nearest' });
  }, []);
  const [draft, setDraft] = useState<ConnectionDraft>(() => {
    const source = connection ? {
      name: connection.name, kind: connection.kind, base_url: connection.base_url,
      model: connection.model, protocol: connection.protocol, is_default: connection.is_default, defaults: connection.defaults,
    } : empty;
    try { return { ...source, ...JSON.parse(stored(storageKey) ?? '{}') }; } catch { return source; }
  });
  const [secret, setSecret] = useState('');
  const [command, setCommand] = useState(() => JSON.stringify(connection?.defaults?.command ?? []));
  const action = useAction();
  const update = (partial: Partial<ConnectionDraft>) => {
    setDraft((old) => { const next = { ...old, ...partial }; save(storageKey, JSON.stringify(next)); return next; });
  };
  const updateBudget = (key: 'context_tokens' | 'output_tokens', value: string) => {
    const defaults = { ...draft.defaults };
    if (value === '') delete defaults[key];
    else defaults[key] = Number(value);
    update({ defaults });
  };
  const probeAction = useAction();
  const [probe, setProbe] = useState<{ stamp: string; message: string; unverified: string[] } | null>(null);
  const stamp = JSON.stringify([draft, secret, command]);
  const stampRef = useRef(stamp);
  stampRef.current = stamp;
  const configured = () => {
    let values = draft;
    if (draft.kind === 'cli') {
      let parts: unknown;
      try { parts = JSON.parse(command); } catch { throw new ApiError(422, 'cli_command_required', '请输入专用 JSON 适配器的命令参数列表。'); }
      if (!Array.isArray(parts) || !parts.length || parts.some((p) => typeof p !== 'string' || !p)) {
        throw new ApiError(422, 'cli_command_required', '请输入非空的可执行文件与参数列表。');
      }
      values = { ...draft, base_url: '', defaults: { ...draft.defaults, command: parts } };
    }
    return { ...values, ...(connection ? { id: connection.id, config_version: connection.config_version } : {}),
      ...(secret ? { api_key: secret } : {}) };
  };
  return <form ref={form} className="inline-form connection-form" onSubmit={(e) => {
    e.preventDefault();
    void action.run(async () => {
      let configured = draft;
      if (draft.kind === 'cli') {
        let parts: unknown;
        try { parts = JSON.parse(command); } catch { throw new ApiError(422, 'cli_command_required', 'CLI 命令需要 JSON 字符串列表，例如 ["C:\\tools\\agent.exe","--json"]。'); }
        if (!Array.isArray(parts) || !parts.length || parts.some((v) => typeof v !== 'string' || !v)) {
          throw new ApiError(422, 'cli_command_required', 'CLI 命令需要非空的可执行文件与参数列表。');
        }
        configured = { ...draft, protocol: 'json_stdio', base_url: '', defaults: { ...draft.defaults, command: parts } };
      }
      await studio.connection({
        ...configured, ...(connection ? { id: connection.id, config_version: connection.config_version } : {}),
        ...(secret ? { api_key: secret } : {}),
      });
      setSecret(''); save(storageKey, null); await onSaved();
    });
  }}>
    <h3>{connection ? '编辑连接' : '添加连接'}</h3>
    <div className="form-grid"><TextField value={draft.name} onChange={(name) => update({ name })} isRequired>
      <Label className="field-label">连接名称</Label><Input className="input" placeholder="我的图像服务" /></TextField>
      <label>用途<select className="input" value={draft.kind} onChange={(e) => {
        const kind = e.target.value as Connection['kind'];
        update({ kind, protocol: kind === 'image' ? 'images' : kind === 'video' ? 'minimax' : kind === 'cli' ? 'json_stdio' : 'responses' });
      }}>
        {Object.entries(kindNames).map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select></label>
      {draft.kind !== 'cli' && <TextField value={draft.base_url} onChange={(base_url) => update({ base_url })} isRequired>
        <Label className="field-label">API 基础地址</Label>
        <Input className="input" placeholder="https://example.com/v1" /></TextField>}
      <TextField value={draft.model} onChange={(model) => update({ model })}><Label className="field-label">模型</Label>
        <Input className="input" placeholder="服务提供的模型名称" /></TextField>
      <label>协议<select className="input" value={draft.protocol} onChange={(e) => update({ protocol: e.target.value })}>
        {draft.kind === 'chat' && <><option value="responses">Responses API</option><option value="chat_completions">Chat Completions</option></>}
        {draft.kind === 'image' && <option value="images">图像 API</option>}
        {draft.kind === 'video' && <option value="minimax">MiniMax 视频 API</option>}
        {draft.kind === 'cli' && <option value="json_stdio">JSON 标准输入／输出</option>}
      </select></label>
      <TextField value={secret} onChange={setSecret}><Label className="field-label">{connection?.has_key ? '新密钥（留空保留已有凭据）' : 'API 密钥'}</Label>
        <Input className="input" type="password" autoComplete="off" /></TextField>
    </div>
    {draft.kind === 'chat' && <details className="connection-budget"><summary>上下文与回复长度</summary>
      <div className="form-grid">
        <label>上下文窗口（token）<input className="input" type="number" min={1024} max={2147483647} step={1}
          value={draft.defaults?.context_tokens == null ? '' : String(draft.defaults.context_tokens)}
          placeholder="留空：由服务端校验" onChange={(e) => updateBudget('context_tokens', e.target.value)} /></label>
        <label>单次回复上限（token）<input className="input" type="number" min={1} max={2147483647} step={1}
          value={draft.defaults?.output_tokens == null ? '' : String(draft.defaults.output_tokens)}
          placeholder="留空：使用服务端设置" onChange={(e) => updateBudget('output_tokens', e.target.value)} /></label>
      </div>
      <p className="muted">按此连接实际支持的窗口填写；留空时不以猜测值拦截。已发送请求保留原设置；因上下文被拦截的轮次，在保存后点“从记录继续”可使用新的长度设置。</p>
    </details>}
    {draft.kind === 'cli' && <TextField value={command} onChange={setCommand}><Label className="field-label">可执行文件与参数列表（JSON）</Label>
      <TextArea className="input" rows={3} placeholder='["C:\\tools\\agent.exe","--json"]' /></TextField>}
    {draft.kind === 'image' && <label className="checkbox-label"><input type="checkbox" checked={draft.defaults?.image_edit === false}
      onChange={(e) => update({ defaults: { ...draft.defaults, image_edit: !e.target.checked } })} />只允许文生图</label>}
    <label className="checkbox-label"><input type="checkbox" checked={draft.is_default}
      onChange={(e) => update({ is_default: e.target.checked })} />设为此用途的新工作默认连接</label>
    <Alert value={action.error || probeAction.error} />
    {probe?.stamp === stamp && <div className="hint" role="status"><p>{probe.message}</p>
      <small>待验：{probe.unverified.join('、')}</small></div>}
    <div className="actions"><Button className="button secondary" type="button"
      isDisabled={probeAction.busy || action.busy} onPress={() => void probeAction.run(async () => {
        const tested = stamp;
        try {
          const result = await studio.probeConnection(configured());
          if (stampRef.current === tested) setProbe({ stamp: tested, message: result.message, unverified: result.unverified });
        } catch (error) {
          if (stampRef.current === tested) throw error;
        }
      })}>{probeAction.busy ? '正在测试…' : '测试当前配置'}</Button>
      <Button className="button primary" type="submit"
      isDisabled={action.busy || !draft.name.trim() || !draft.model.trim() || (draft.kind !== 'cli' && !draft.base_url.trim())}>保存连接</Button>
      <Button className="button secondary" onPress={() => { setSecret(''); onCancel(); }}>关闭并保留配置草稿</Button>
      <Button className="button subtle" onPress={() => { save(storageKey, null); setSecret(''); onCancel(); }}>取消修改</Button></div>
    <p className="muted">密钥只留在本次输入中，不保存到浏览器草稿。保存后由本地服务管理。</p>
  </form>;
}

function MaintenancePanel({ snapshot }: { snapshot: Snapshot }) {
  const query = useQuery({ queryKey: ['maintenance'], queryFn: ({ signal }) => request<Maintenance>('/maintenance', { signal }) });
  const action = useAction();
  const [backup, setBackup] = useState<string | null>(null);
  const [portable, setPortable] = useState<string | null>(null);
  const [confirmCleanup, setConfirmCleanup] = useState(false);
  const [result, setResult] = useState('');
  const m = query.data;
  return <div className="section-block"><h2>数据与长期维护</h2>
    {query.isError && <Alert value={readable(query.error)} />}
    <div className="maintenance-grid">
      <article><h3>本机完整备份</h3><p className="muted">保留工作区记录、原件和交付，用于换机或恢复。</p>
        <Button className="button secondary" isDisabled={action.busy} onPress={() => void action.run(async () => {
          const created = await write<{ download_url: string }>('/maintenance/backup', {}); setBackup(created.download_url);
        })}>创建备份包</Button>{backup && <a className="button primary" href={backup}>下载备份</a>}
      </article>
      <article><h3>可迁移项目</h3><p className="muted">把当前项目交给另一工作区继续制作，接收端重新配置凭据。</p>
        <Button className="button secondary" isDisabled={action.busy} onPress={() => void action.run(async () => {
          const created = await write<{ download_url: string }>('/projects/' + snapshot.project.id + '/portable', {}); setPortable(created.download_url);
        })}>打包当前项目</Button>{portable && <a className="button primary" href={portable}>下载项目包</a>}
      </article>
      <article><h3>存储空间</h3>{m ? <dl className="storage-list">
        <dt>作品与交付</dt><dd>{bytes(m.space.bytes.referenced_blobs)}</dd>
        <dt>记录</dt><dd>{bytes(m.space.bytes.database)}</dd>
        <dt>未引用文件</dt><dd>{bytes(m.space.bytes.unreferenced_blobs)}</dd>
        <dt>缓存</dt><dd>{bytes(m.space.bytes.cache)}</dd>
        <dt>保留的回收文件</dt><dd>{bytes(m.space.bytes.trash)}</dd>
        <dt>可用磁盘</dt><dd>{bytes(m.space.free_bytes)}</dd>
      </dl> : <p className="muted">正在读取占用…</p>}
      </article>
      <article><h3>清理未引用文件</h3><p className="muted">已采用、交付、任务及外修使用的源受保护。清理前再次检查引用。</p>
        {m && <p>当前可回收 {bytes(m.cleanup.reclaimable_bytes)}，共 {m.cleanup.candidates.length} 个文件。</p>}
        {!confirmCleanup ? <Button className="button secondary" isDisabled={!m?.cleanup.candidates.length || action.busy}
          onPress={() => setConfirmCleanup(true)}>预览清理范围</Button>
          : <div className="cleanup-confirm"><p>仅回收上述未引用文件，移到保留区 {Math.round((m?.cleanup.retention_seconds ?? 0) / 86400)} 天。</p>
            <Button className="button secondary" onPress={() => setConfirmCleanup(false)}>取消</Button>
            <Button className="button primary" isDisabled={action.busy} onPress={() => void action.run(async () => {
              const cleaned = await write<{ moved: string[]; skipped: unknown[] }>('/maintenance/cleanup', { digests: m!.cleanup.candidates.map((c) => c.sha256) });
              setResult('已移入保留区 ' + cleaned.moved.length + ' 个文件；跳过 ' + cleaned.skipped.length + ' 项。');
              setConfirmCleanup(false); await query.refetch();
            })}>确认清理这批文件</Button></div>}
      </article>
    </div>
    <Alert value={action.error} />{result && <p role="status" className="hint">{result}</p>}
    {m?.pending_reconciliation ? <p className="hint">有未结工作需要按原身份核对，备份或恢复不会重新派发。</p> : null}
  </div>;
}
