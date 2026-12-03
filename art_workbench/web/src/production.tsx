import { useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { Button, Input, Label, TextArea, TextField } from 'react-aria-components';
import { api, readable, request, save, stored, studio, write } from './api';
import type { Method, Snapshot, Work } from './api';
import { href, navigate } from './navigation';
import type { Route } from './navigation';
import { Alert, Icon, useAction } from './ui';

type Schema = { type?: string; enum?: string[]; properties?: Record<string, Schema>; required?: string[]; minimum?: number; maximum?: number; default?: unknown; description?: string };
const labels: Record<string, string> = {
  width: '宽度（px）', height: '高度（px）', sampling: '采样', brightness: '亮度倍率', contrast: '对比倍率', saturation: '饱和倍率',
  tint: '染色', palette: '色板', alpha_threshold: '透明阈值', threshold: '去底阈值', softness: '边缘柔和', despill: '去溢色强度',
  key: '背景色', fps: '帧率', duration_ms: '时长（ms）', start_ms: '开始（ms）', target_duration_ms: '目标时长（ms）',
  cell_width: '单元宽（px）', cell_height: '单元高（px）', count: '帧数', columns: '精灵表列数', loop: '循环播放',
  prompt: '制作要求', size: '图像尺寸', quality: '质量', name: '作品名称', identity: '角色身份', frame_count: '帧数',
  duration_seconds: '视频时长（秒）', resolution: '视频分辨率',
  root_motion: '根位移', hard_preserve: '硬保留蒙版外区域', preserve: '保持不变的文件', background: '背景颜色',
  tile_width: '地块宽度', tile_height: '地块高度', camera: '相机起点', camera_end: '相机终点',
  max_width: '最大宽度', max_height: '最大高度', tool: '外部编辑器', pixel: '像素采样',
  frames: '按顺序使用的帧', durations_ms: '每帧时长（ms）', events: '动作事件', anchor: '锚点坐标',
  layers: '图层', stages: '效果阶段', bones: '部件和骨骼', tracks: '动画轨道', states: '界面状态', sizes: '目标尺寸',
  margins: '九宫格边框', content_margins: '内容安全边距', grid: '地图布局', clips: '动作与方向片段',
};
const defaults: Record<string, Record<string, unknown>> = {
  'local.resize@1': { width: 256, height: 256, sampling: 'lanczos' },
  'local.canvas@1': { width: 1024, height: 1024, fit: 'contain' },
  'local.adjust@1': { brightness: 1, contrast: 1, saturation: 1 },
  'local.pixelize@1': { width: 32, height: 32, palette: ['#191b31', '#76548d', '#d19d70', '#f9dfad'], alpha_threshold: 128 },
  'local.chroma@1': { key: 'green', threshold: 50, softness: 20, despill: 1 },
  'vfx.procedural@1': { width: 128, height: 128, fps: 12, duration_ms: 600, loop: false,
    stages: [{ id: 'impact', effect: 'hit', start_ms: 0, duration_ms: 300, color: '#ffc36a', seed: 1 }] },
  'vfx.effekseer@1': { width: 128, height: 128, fps: 12, loop: false,
    stages: [{ id: 'impact', preset: 'hit.spark', duration_ms: 500 }] },
  'sequence.sheet@1': { cell_width: 32, cell_height: 32, columns: 8, loop: true },
  'video.extract@1': { start_ms: 0, duration_ms: 1000, fps: 12, max_width: 512, max_height: 512, loop: false },
  'provider.generate@1': { prompt: '', size: '1024x1024', quality: 'medium' },
  'provider.edit@1': { prompt: '', hard_preserve: false, size: '1024x1024' },
};
const workNames: Record<string, string> = {
  queued: '已接收', running: '制作中', ready: '候选已就绪', failed: '未完成', stopped: '已停止',
  waiting: '等待处理', paused: '已暂停，等待继续', waiting_approval: '需要批准这次生成', acceptance_unknown: '受理待核对，暂不重发',
};

export function ProductionWorkspace({ snapshot, route, refresh }: {
  snapshot: Snapshot; route: Route; refresh: () => Promise<unknown>;
}) {
  const registry = useQuery({ queryKey: ['methods'], queryFn: ({ signal }) => studio.methods(signal) });
  const [preparing, setPreparing] = useState(!!route.query&&!route.work);
  const [actionBrief,setActionBrief]=useState(false);
  const [actionGoal,setActionGoal]=useState('');
  const newAction=useAction();
  const [method, setMethod] = useState(route.query ?? 'local.resize@1');
  useEffect(() => { if (route.query) { setMethod(route.query); setPreparing(true); } }, [route.query]);
  const known = registry.data?.methods;
  const chosen = known?.find((m) => m.id === method);
  const focused = snapshot.work.find(item=>item.id===route.work);
  const records = focused ? [focused,...snapshot.work.filter(item=>item.id!==focused.id)] : snapshot.work;
  useEffect(()=>{
    if (focused) document.getElementById('work-'+focused.id)?.scrollIntoView({block:'nearest'});
  },[focused?.id]);
  return <section className="page production-page">
    <div className="page-heading"><div><span className="eyebrow">{snapshot.project.title}</span><h1>制作</h1></div>
      <div className="actions"><Button className="button secondary" onPress={()=>setPreparing(!preparing)}>准备新工作</Button>
        <Button className="button primary" onPress={()=>setActionBrief(!actionBrief)}><Icon name="plus" />描述一个新动作</Button></div></div>
    {actionBrief&&<form className="art-panel stacked-form" onSubmit={event=>{event.preventDefault();void newAction.run(async()=>{
      const work=await write<{id:string}>(`/projects/${snapshot.project.id}/first-action`,{goal:actionGoal});
      setActionGoal('');setActionBrief(false);await refresh();navigate({project:snapshot.project.id,view:'work',work:work.id});
    });}}>
      <label>动作描述<textarea className="input" value={actionGoal} onChange={e=>setActionGoal(e.target.value)} maxLength={2000}
        placeholder="例如 做一个非像素长剑角色向右挥剑的攻击动作" required /></label>
      <p className="muted">使用当前项目风格和帧率，通过图像连接生成八格精灵表。格子和去底检查通过后，直接进入动作播放。</p>
      <Alert value={newAction.error} />
      {registry.data?.methods.find(item=>item.id==='provider.generate@1')?.available===false&&<a className="button secondary"
        href={href({project:snapshot.project.id,view:'settings',from:href(route).slice(1)})}>配置图像连接</a>}
      <button className="button primary" disabled={newAction.busy||!actionGoal.trim()} type="submit">准备生成</button>
    </form>}
    {registry.isError && <Alert value={readable(registry.error)} />}
    {preparing && <section className="inline-form work-preparation">
      <h2>选择方法和输入</h2><p className="muted">先看清将使用的原件、范围和方法，再提交制作。</p>
      <label className="field-label">制作方法<select className="input" value={method} onChange={(e) => setMethod(e.target.value)}>
        {!chosen && <option value={method}>正在读取方法…</option>}
        {known?.map((m) => <option key={m.id} value={m.id}>{m.name ?? m.id}{m.available === false ? '（缺少依赖）' : ''}</option>)}
      </select></label>
      {chosen && <PrepareMethod key={chosen.id} snapshot={snapshot} method={chosen} initialBase={route.version} onSent={async () => {
        await refresh(); setPreparing(false); navigate({ project: snapshot.project.id, view: 'work' });
      }} />}
    </section>}
    {records.length ? <div className="records work-records">{records.map((work) =>
      <WorkRecord key={work.id} snapshot={snapshot} work={work} methods={known} refresh={refresh} />)}</div>
      : <div className="empty"><Icon name="work" /><h2>还没有制作记录</h2><p>选择已有作品直接加工，或准备一项新的制作。</p></div>}
  </section>;
}

function PrepareMethod({ snapshot, method, initialBase, onSent }: { snapshot: Snapshot; method: Method; initialBase?: string; onSent: () => Promise<void> }) {
  const key = 'workbench:method-draft:' + snapshot.cursor.store_epoch + ':' + snapshot.project.id + ':' + method.id;
  const [base, setBase] = useState(initialBase ?? '');
  const [title, setTitle] = useState(() => stored(key + ':title') ?? '');
  const [refs, setRefs] = useState<{ role: string; version_id: string }[]>([]);
  const [params, setParams] = useState<Record<string, unknown>>(() => {
    try {
      const source = snapshot.assets.flatMap(asset=>asset.versions).find(version=>version.id===initialBase);
      if (source && method.id==='sequence.sheet@1' && snapshot.project.kind==='experiment' && snapshot.project.title.startsWith('Moss Signal · 拆帧练习')) {
        return {cell_width:32,cell_height:32,count:4,columns:4,durations_ms:[80,100,80,120],loop:true,anchor:[16,29]};
      }
      return JSON.parse(stored(key) ?? 'null') ?? defaults[method.id] ?? {};
    } catch { return defaults[method.id] ?? {}; }
  });
  const [json, setJson] = useState('');
  const [jsonError, setJsonError] = useState('');
  const action = useAction();
  const schema = (method.params_schema ?? { properties: {} }) as Schema;
  const propertyList = Object.entries(schema.properties ?? {});
  const roles = Array.isArray(method.input_roles) ? method.input_roles as string[] : [];
  const provider = method.id.startsWith('provider.');
  const connections = useQuery({ queryKey: ['connections'], queryFn: ({ signal }) => studio.connections(signal), enabled: provider });
  const eligible = connections.data?.connections.filter((c) => c.kind === (method.id === 'provider.video@1' ? 'video' : 'image') &&
    (method.id !== 'provider.edit@1' || c.defaults?.image_edit !== false)) ?? [];
  const [connection, setConnection] = useState('');
  const defaultConnection = eligible.find((c) => c.is_default)?.id ?? eligible[0]?.id;
  const update = (name: string, value: unknown) => setParams((previous) => {
    const next = { ...previous, [name]: value }; save(key, JSON.stringify(next)); return next;
  });
  const versionSelect = (value: string, change: (v: string) => void, label: string, optional = true) => <label className="field-label">{label}
    <select className="input" value={value} onChange={(e) => change(e.target.value)} required={!optional}>
      <option value="">{optional ? '不使用已有作品作为起点' : '选择确切版本'}</option>
      {snapshot.assets.flatMap((a) => a.versions.map((v) => <option value={v.id} key={v.id}>{a.name} · {v.parent_id ? '候选' : '原图'} · {v.id.slice(-6)}</option>))}
    </select></label>;
  return <form onSubmit={(e) => {
    e.preventDefault();
    void action.run(async () => {
      let actual = params;
      if (json.trim()) {
        try {
          const parsed = JSON.parse(json);
          if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) { setJsonError('高级参数需要 JSON 对象。'); return; }
          actual = { ...params, ...parsed };
        }
        catch { setJsonError('高级参数需要 JSON 对象。'); return; }
        if (!actual || Array.isArray(actual)) { setJsonError('高级参数需要 JSON 对象。'); return; }
      }
      const connectionId = connection || defaultConnection;
      await api.work({ project_id: snapshot.project.id, method: method.id, base_version_id: base || null,
        ...(title.trim() ? { title: title.trim() } : {}),
        params: provider && connectionId ? { ...actual, connection_id: connectionId } : actual, refs });
      save(key, null); save(key + ':title', null); await onSent();
    });
  }}>
    {method.description && <p>{method.description}</p>}{method.reason && <Alert value={method.reason} />}
    <label className="field-label">作品短名称（可选）<input className="input" aria-label="作品短名称" maxLength={60}
      placeholder="例如：苔铃 · 行走动画" value={title} onChange={(e) => {
        setTitle(e.target.value); save(key + ':title', e.target.value);
      }} /></label>
    {method.available === false && <a className="button secondary" href={href({ project: snapshot.project.id, view: 'settings',
      from: 'view=work&project=' + snapshot.project.id + '&query=' + encodeURIComponent(method.id) })}>查看连接与依赖</a>}
    {provider && eligible.length > 0 && <label className="field-label">本次使用的连接<select className="input"
      value={connection || defaultConnection} onChange={(e) => setConnection(e.target.value)}>
      {eligible.map((c) => <option key={c.id} value={c.id}>{c.name} · {c.model}</option>)}
    </select></label>}
    <div className="method-inputs">
      {versionSelect(base, setBase, '修改起点', !(roles.includes('source') || method.id === 'provider.edit@1'))}
      {roles.filter((r) => !r.startsWith('source')).filter((r) => !r.includes('...')).map((role) => {
        const plain = role.replace('?', '');
        const names: Record<string, string> = { edited: '已重绘的图像', mask: '可写区域蒙版', protect: '真实同色保护蒙版', last_frame: '末帧参考' };
        return <div key={role}>{versionSelect(refs.find((r) => r.role === plain)?.version_id ?? '', (version_id) =>
          setRefs((old) => [...old.filter((r) => r.role !== plain), ...(version_id ? [{ role: plain, version_id }] : [])]),
        names[plain] ?? plain, role.endsWith('?') && !(plain === 'mask' && params.hard_preserve))}</div>;
      })}
      <details><summary>更多帧、图层或部件输入</summary><p className="muted">输入名称与配方中的帧／图层／部件名称对应，使用确切版本。</p>
        {refs.filter((r) => !roles.some((role) => role.replace('?', '') === r.role)).map((r, i) => <div className="input-row" key={i}>
          <input className="input" aria-label={'第 ' + (i + 1) + ' 项输入名称'} value={r.role} onChange={(e) =>
            setRefs((old) => old.map((entry) => entry === r ? { ...entry, role: e.target.value } : entry))} />
          {versionSelect(r.version_id, (v) => setRefs((old) => old.map((entry) => entry === r ? { ...entry, version_id: v } : entry)), '输入版本', false)}
          <Button className="button icon" aria-label={'移除输入 ' + r.role} onPress={() => setRefs((old) => old.filter((entry) => entry !== r))}><Icon name="close" /></Button>
        </div>)}
        <Button className="button secondary" onPress={() => setRefs((old) => [...old, { role: 'frame_' + String(old.length + 1).padStart(3, '0'), version_id: '' }])}>添加输入</Button>
      </details>
    </div>
    <div className="form-grid method-fields">{propertyList.filter(([, p]) => p.type !== 'object' && p.type !== 'array').map(([field, definition]) => {
      const title = labels[field] ?? field;
      if (definition.enum) return <label className="field-label" key={field}>{title}<select className="input" value={String(params[field] ?? '')}
        onChange={(e) => update(field, e.target.value)}><option value="">使用方法默认值</option>{definition.enum.map((value) => <option key={value}>{value}</option>)}</select></label>;
      if (definition.type === 'boolean') return <label className="checkbox-label" key={field}><input type="checkbox"
        checked={Boolean(params[field])} onChange={(e) => update(field, e.target.checked)} />{title}</label>;
      return <TextField key={field} isRequired={schema.required?.includes(field)} value={String(params[field] ?? '')}
        onChange={(value) => update(field, definition.type === 'integer' || definition.type === 'number' ? Number(value) : value)}>
        <Label className="field-label">{title}</Label>{field === 'prompt' ? <TextArea className="input" rows={3} /> : <Input className="input"
          type={['integer', 'number'].includes(definition.type ?? '') ? 'number' : 'text'}
          min={definition.minimum} max={definition.maximum} step={definition.type === 'integer' ? 1 : 'any'} />}
      </TextField>;
    })}</div>
    {propertyList.filter(([, p]) => p.type === 'array' || p.type === 'object').map(([field, definition]) =>
      <StructuredField key={field} title={labels[field] ?? field} value={params[field]} required={schema.required?.includes(field)}
        onChange={(value) => update(field, value)} />)}
    <details className="advanced"><summary>高级配方参数</summary><p className="muted">只为本次工作覆盖参数，不改项目默认或已经执行的版本。</p>
      <textarea className="input" aria-label="高级配方参数" rows={5} value={json} onChange={(e) => { setJson(e.target.value); setJsonError(''); }} placeholder='{}' />
    </details>
    <Alert value={jsonError || action.error} />
    <Button className="button primary" type="submit" isDisabled={action.busy || method.available === false}>
      {action.busy ? '核对回执…' : method.id.startsWith('provider.') ? '查看生成提案' : '提交制作'}</Button>
  </form>;
}

function StructuredField({ title, value, required, onChange }: { title: string; value: unknown; required?: boolean; onChange: (v: unknown) => void }) {
  const [text, setText] = useState(() => value === undefined ? '' : JSON.stringify(value, null, 2));
  const [error, setError] = useState('');
  return <details className="structured-field" open={required || value !== undefined}><summary>{title}{required ? '（必需）' : '（按需）'}</summary>
    <textarea className="input" aria-label={title} rows={4} value={text} required={required} onChange={(e) => {
      setText(e.target.value);
      try {
        onChange(e.target.value.trim() ? JSON.parse(e.target.value) : undefined);
        e.currentTarget.setCustomValidity(''); setError('');
      }
      catch {
        e.currentTarget.setCustomValidity('请填写有效的列表或对象。');
        setError('请填写有效的列表或对象，未替换之前保存的参数。');
      }
    }} />
    {error && <p className="field-error">{error}</p>}
  </details>;
}

function WorkRecord({ snapshot, work, methods, refresh }: { snapshot: Snapshot; work: Work; methods?: Method[]; refresh: () => Promise<unknown> }) {
  const action = useAction();
  const method = methods?.find((m) => m.id === work.method);
  const asset = snapshot.assets.find((a) => a.versions.some((v) => v.id === (work.version_id ?? work.base_version_id)));
  const candidate = asset?.versions.find((v) => v.id === work.version_id);
  const active = ['queued', 'running', 'waiting', 'waiting_approval'].includes(work.state);
  const control = (body: object) => void action.run(async () => { await api.control(work.id, body); await refresh(); });
  return <article className="work-record" id={'work-' + work.id}>
    <div className="work-summary"><strong>{work.title ?? asset?.name ?? method?.name ?? '素材制作'}</strong>
      <p className="muted">{method?.name ?? work.method}</p></div>
    <span className={'badge ' + work.state} role="status">{workNames[work.state] ?? work.state}</span>
    {work.context?.handoff&&<p className="muted">工作说明已提交 · {work.context.handoff.transport.toUpperCase()}
      {work.context.handoff.host ? ` · 绑定 ${work.context.handoff.host==='claude'?'Claude Code':'Codex'}` : ''}</p>}
    {Boolean(work.params.action_sheet)&&candidate&&<p className="muted">{candidate.manifest?.kind==='sequence'?'整段动作已可播放':
      (candidate.manifest?.action_sheet as {message?:string}|undefined)?.message??'精灵表已保存，需检查帧位。'}</p>}
    {Boolean(work.params.action_sheet)&&candidate&&candidate.manifest?.kind!=='sequence'&&<a className="button secondary"
      href={href({project:snapshot.project.id,view:'work',query:'sequence.action_sheet@1',version:candidate.id})}>重新整理原精灵表</a>}
    {candidate && asset && <a className="button secondary" href={href({ project: snapshot.project.id, view: 'review',
      asset: asset.id, version: candidate.id, from: 'view=work&project=' + snapshot.project.id })}>查看候选</a>}
    {work.state === 'waiting_approval' && <div className="work-decision">
      <h3>批准这次{work.method === 'provider.video@1' ? '视频' : '图像'}请求</h3><p>接收方：{work.connection?.name ?? '已冻结的连接'} · {work.connection?.model}</p>
      <p className="muted connection-address">{work.connection?.base_url}</p>
      <p>{String(work.params.prompt ?? '')}</p>
      {!!work.refs?.length && <p className="muted">包含 {work.refs.length} 份指定参考，引用固定版本；修改起点另计。</p>}
      <p className="muted">请求 1 次。费用由该服务结算，当前无法可靠估价；批准后记录实际请求用量。</p>
      <Button className="button primary" isDisabled={action.busy} onPress={() => control({ action: 'approve', proposal_hash: work.proposal_hash })}>批准这次请求</Button>
    </div>}
    {(work.error || action.error) && <div className="work-error"><Alert value={action.error || work.error?.message || ''} /></div>}
    <details className="work-details"><summary>制作依据与已有记录</summary>
      <p>固定起点：{work.base_version_id ? work.base_version_id.slice(-8) : '新作品'}</p>
      <p>方法版本：{work.method}</p><p>计划修订：{work.plan_rev ?? 1}</p>
      {work.context?.spec?.rev ? <p>使用项目约定 v{work.context.spec.rev}：{work.context.spec.text}</p> : null}
      <pre>{JSON.stringify(work.params, null, 2)}</pre>
      {!!work.refs?.length && <ul>{work.refs.map((r) => <li key={r.version_id + r.role}>{r.role} · {r.version_id.slice(-8)}</li>)}</ul>}
    </details>
    <div className="actions compact work-actions">
      {active && <Button className="button subtle" isDisabled={action.busy} onPress={() => control({ action: 'stop' })}>停止后续步骤</Button>}
      {['stopped', 'failed', 'paused', 'interrupted'].includes(work.state) && <Button className="button secondary" isDisabled={action.busy}
        onPress={() => control({ action: 'resume' })}>{work.method === 'provider.video@1' ? '查询原任务并继续' : '从检查点继续'}</Button>}
      {work.state === 'acceptance_unknown' && <p className="muted">保留原请求等待核对，请勿重新发起生成。已有作品仍可审阅和导出。</p>}
    </div>
    <WorkNotes workId={work.id} />
  </article>;
}

type WorkNote = { rev: number; notes: string; verified: boolean; result_version_id: string | null };
function WorkNotes({ workId }: { workId: string }) {
  const [opened, open] = useState(false);
  const [text, setText] = useState('');
  const action = useAction();
  const path = '/work-orders/' + workId + '/notes';
  const notes = useQuery({ queryKey: ['work-notes', workId], enabled: opened,
    queryFn: ({ signal }) => request<{ notes: WorkNote[] }>(path, { signal }) });
  return <details className="work-details" onToggle={(event) => open(event.currentTarget.open)}>
    <summary>制作复盘</summary>
    {opened && <>
      <label className="field-label">本次做法、证据与问题
        <textarea className="input" rows={3} value={text} onChange={(e) => setText(e.target.value)} /></label>
      <Button className="button secondary" isDisabled={!text.trim() || action.busy} onPress={() => void action.run(async () => {
        await write(path, { text }); setText(''); await notes.refetch();
      })}>保存复盘草稿</Button>
      {notes.data?.notes.map((note) => <div className="experience-example" key={note.rev}>
        <strong>{note.verified ? '已复核' : '草稿'} · v{note.rev}</strong><p>{note.notes}</p>
        {!note.verified && note.result_version_id && <Button className="button subtle" isDisabled={action.busy}
          onPress={() => void action.run(async () => { await write(path, { rev: note.rev, publish: true }); await notes.refetch(); })}>
          复核后发布到本机方法说明
        </Button>}
      </div>)}
      <Alert value={action.error || (notes.isError ? readable(notes.error) : '')} />
    </>}
  </details>;
}
