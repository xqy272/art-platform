import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { Button, Input, Label, TextArea, TextField } from 'react-aria-components';
import { ApiError, readable, request, save, stored, studio, write } from './api';
import type { Project } from './api';
import type { Asset, Crop, Method, Reference, Snapshot } from './api';
import { href, navigate } from './navigation';
import type { Route } from './navigation';
import { Alert, Icon, useAction } from './ui';
import { MediaStage } from './media-stage';

const purposeNames = ['身份', '风格', '姿势', '构图', '材质', '节奏', '修改起点'];
function selected(asset: Asset) {
  return asset.versions.find((v) => v.id === asset.adoption.version_id) ?? asset.versions.at(-1)!;
}

export function Continuation({ snapshot }: { snapshot: Snapshot }) {
  const project = snapshot.project.id;
  const query = useQuery({ queryKey: ['continuation', project], queryFn: ({ signal }) => studio.continuation(project, signal) });
  const current = query.data?.snapshot ?? snapshot;
  const pending = current.assets.flatMap((a) => a.versions.filter((v) => v.work_id && v.id !== a.adoption.version_id)
    .map((v) => ({ asset: a, version: v }))).slice(-6).reverse();
  return <section className="page continuation">
    <div className="project-intro">
      <div className="project-visual">{current.assets.slice(0, 3).map((a) => <img src={selected(a).media_url} alt={a.name} key={a.id} />)}
        {!current.assets.length && <Icon name="library" />}</div>
      <div><span className="eyebrow">继续工作</span><h1>{snapshot.project.title}</h1><p className="muted">接续已有作品，或开始新的讨论。</p>
        <div className="actions"><a className="button primary" href={href({ project, view: 'chat' })}><Icon name="chat" />开始对话</a>
          <a className="button secondary" href={href({ project, view: 'library' })}><Icon name="plus" />导入素材</a></div>
      </div>
    </div>
    {query.isError && <Alert value={readable(query.error)} />}
    {!!query.data?.decisions.length && <div className="section-block"><h2>需要处理</h2>
      {query.data.decisions.map((d) => <a className="continue-row" key={d.id} href={href({ project, view: 'work', message: d.id })}>
        <Icon name="work" /><span>{d.title ?? d.message ?? '查看工作中的决定'}</span><span>查看</span></a>)}</div>}
    {pending.length > 0 && <div className="section-block"><div className="between"><h2>待审作品</h2>
      <a href={href({ project, view: 'library' })}>全部作品</a></div><div className="continue-grid">
        {pending.map(({ asset, version }) => <a className="continue-card" key={version.id} href={href({
          project, view: 'review', asset: asset.id, version: version.id, from: 'view=home&project=' + project,
        })}><img src={version.media_url} alt="" /><div><strong>{asset.name}</strong><span>继续审阅 · {version.width} × {version.height}</span></div></a>)}
      </div></div>}
    {!!query.data?.conversations.length && <div className="section-block"><h2>最近讨论</h2>
      {query.data.conversations.slice(0, 5).map((c) => <a className="continue-row" key={c.id} href={href({
        project, view: 'chat', conversation: c.id,
      })}><Icon name="chat" /><span>{c.title}</span><span>继续</span></a>)}</div>}
    {!!current.work.some((w) => ['queued', 'running', 'failed', 'waiting', 'stopped'].includes(w.state)) &&
      <div className="section-block"><h2>进行中与需恢复</h2>{current.work.filter((w) => ['queued', 'running', 'failed', 'waiting', 'stopped'].includes(w.state))
        .slice(0, 5).map((w) => <a className="continue-row" key={w.id} href={href({ project, view: 'work', message: w.id })}>
          <Icon name="work" /><span>{w.error?.message ?? (w.state === 'running' ? '正在制作，已有作品仍可查看' : '查看制作记录和下一步')}</span>
          <span>{w.state === 'failed' ? '处理失败项' : '打开制作'}</span></a>)}</div>}
    {!current.assets.length && !query.data?.conversations.length && <div className="empty">
      <Icon name="reference" /><h2>从一张参考图或一句需求开始</h2><p>项目尚无作品。导入素材无需先配置模型。</p>
    </div>}
  </section>;
}

export function References({ snapshot, initialVersion }: { snapshot: Snapshot; initialVersion?:string }) {
  const project = snapshot.project.id;
  const client = useQueryClient();
  const query = useQuery({ queryKey: ['references', project], queryFn: ({ signal }) => studio.references(project, signal) });
  const action = useAction();
  const draftKey = 'workbench:spec:' + snapshot.cursor.store_epoch + ':' + project;
  const [spec, setSpec] = useState(stored(draftKey) ?? '');
  const [loaded, setLoaded] = useState(false);
  const [adding, setAdding] = useState(!!initialVersion);
  const [version, setVersion] = useState(initialVersion??'');
  const [mark,setMark] = useState(false);
  const [region,setRegion] = useState<Crop>();
  const [purpose, setPurpose] = useState('身份');
  const [note, setNote] = useState('');
  useEffect(() => {
    if (!loaded && query.data) {
      if (stored(draftKey) === null) setSpec(query.data.spec.text);
      setLoaded(true);
    }
  }, [query.data, loaded, draftKey]);
  const refs = query.data?.references ?? [];
  const selectedVersion = snapshot.assets.flatMap(asset=>asset.versions).find(item=>item.id===version);
  return <section className="page reference-page">
    <div className="page-heading"><div><span className="eyebrow">{snapshot.project.title}</span><h1>参考</h1></div>
      <Button className="button primary" onPress={() => setAdding(!adding)}><Icon name="plus" />加入参考</Button></div>
    <Alert value={action.error || (query.isError ? readable(query.error) : '')} />
    {adding && <form className="inline-form" onSubmit={(e) => {
      e.preventDefault();
      if (version) void action.run(async () => {
        await studio.addReference(project, version, purpose, note, region?{region}:undefined);
        await client.invalidateQueries({ queryKey: ['references', project] });
        setAdding(false); setNote(''); setRegion(undefined); setMark(false);
      });
    }}>
      <label>作品的确切版本<select className="input" value={version} onChange={(e) => {setVersion(e.target.value);setRegion(undefined);}} required>
        <option value="">选择作品版本</option>
        {snapshot.assets.flatMap((a) => a.versions.map((v) => <option value={v.id} key={v.id}>
          {a.name} · {v.parent_id ? '候选' : '原图'} · {v.id.slice(-6)}</option>))}
      </select></label>
      <label>参考用途<select className="input" value={purpose} onChange={(e) => setPurpose(e.target.value)}>
        {purposeNames.map((p) => <option key={p}>{p}</option>)}</select></label>
      <TextField value={note} onChange={setNote}><Label className="field-label">学什么／不要改什么</Label>
        <TextArea className="input" rows={2} placeholder="例如：保留提灯轮廓，只参考铜色材质" /></TextField>
      {selectedVersion&&<><Button className="button secondary" onPress={()=>setMark(!mark)}>{mark?'收起选区':'标记参考部位'}</Button>
        {mark&&<MediaStage key={selectedVersion.id} version={selectedVersion} alt="参考部位" onSelection={setRegion}/>}
        {region&&<div className="actions"><p>选区 {region.x}, {region.y} · {region.width} × {region.height}</p><Button className="button subtle" onPress={()=>{setRegion(undefined);setMark(false);}}>清除选区</Button></div>}</>}
      <div className="actions"><Button className="button primary" type="submit" isDisabled={!version || action.busy}>保存参考</Button>
        <Button className="button secondary" onPress={() => setAdding(false)}>取消</Button></div>
      {!snapshot.assets.length && <p className="muted">请先从作品页导入原图。</p>}
    </form>}
    {['身份', '风格', '其它用途'].map((group) => {
      const items = refs.filter((r) => group === '其它用途' ? !['身份', '风格'].includes(r.purpose) : r.purpose === group);
      return <div className="section-block" key={group}><h2>{group === '其它用途' ? '姿势、构图与材质' : group + '参考'}</h2>
        {items.length ? <div className="reference-grid">{items.map((r) => <ReferenceCard key={r.id} reference={r} project={project} />)}</div>
          : <p className="muted section-empty">还没有{group === '其它用途' ? '其它用途的' : group}参考。</p>}
      </div>;
    })}
    <div className="section-block"><div className="between"><h2>项目约定</h2><span className="muted">
      {query.data?.spec.rev ? '已发布 v' + query.data.spec.rev : '尚未发布'}</span></div>
      <p className="muted">发布新版本只影响新工作，旧任务使用的约定保留。</p>
      <form onSubmit={(e) => {
        e.preventDefault();
        if (query.data) void action.run(async () => {
          try { await studio.publishSpec(project, spec, query.data!.spec.rev); }
          catch (error) { if (error instanceof ApiError && error.status === 409) await query.refetch(); throw error; }
          save(draftKey, null); await query.refetch();
        });
      }}>
        <TextField value={spec} onChange={(text) => { setSpec(text); save(draftKey, text); }}>
          <Label className="sr-only">项目约定内容</Label><TextArea rows={5} className="input spec-text"
            placeholder="描述画风、尺寸、角色身份、保留项和交付用途…" />
        </TextField><Button className="button secondary" type="submit" isDisabled={action.busy || !query.data}>发布约定新版本</Button>
      </form>
    </div>
    <MethodLibrary project={project} methods={query.data?.methods} />
  </section>;
}

function ReferenceCard({ reference: r, project }: { reference: Reference; project: string }) {
  const [editing,setEditing]=useState(false);
  const [purpose,setPurpose]=useState(r.purpose);
  const [note,setNote]=useState(r.note);
  const client=useQueryClient();
  const action=useAction();
  const apply=(body:object)=>action.run(async()=>{
    await write(`/projects/${project}/references/${r.id}`,body);
    await client.invalidateQueries({queryKey:['references',project]});setEditing(false);
  });
  return <article className="reference-card"><img src={r.media_url} alt={r.asset_name} />
    <div><strong>{r.asset_name}</strong><p className="muted">{r.purpose} · {r.width} × {r.height}</p>
      {r.note && <p>{r.note}</p>}
      {r.region&&<p className="muted">区域 {r.region.x}, {r.region.y} · {r.region.width} × {r.region.height}</p>}
      <div className="actions"><a className="button secondary" href={href({ project, view: 'chat', version: r.version_id, region:r.region?JSON.stringify(r.region):undefined })}>引用到对话</a>
        <button className="button subtle" type="button" onClick={()=>setEditing(!editing)}>编辑用途</button></div>
      {editing&&<form className="stacked-form" onSubmit={event=>{event.preventDefault();void apply({purpose,note});}}>
        <label>参考用途<select className="input" value={purpose} onChange={event=>setPurpose(event.target.value)}>{purposeNames.map(item=><option key={item}>{item}</option>)}</select></label>
        <label>说明<textarea className="input" value={note} onChange={event=>setNote(event.target.value)} /></label>
        <div className="actions"><button className="button secondary" disabled={action.busy} type="submit">保存用途</button>
          <button className="button subtle" disabled={action.busy} type="button" onClick={()=>void apply({action:'remove'})}>解除这个用途</button></div>
      </form>}
      <Alert value={action.error}/>
    </div></article>;
}

export function MethodLibrary({ project, methods }: { project: string; methods?: Method[] }) {
  const [selected, setSelected] = useState<string | null>(null);
  const client = useQueryClient();
  const action = useAction();
  return <div className="section-block"><h2>方法与经验</h2>
    {!methods ? <p className="muted section-empty">正在读取已登记的方法…</p> : !methods.length ? <p className="muted section-empty">当前工作区尚未登记方法。</p>
      : <div className="method-list">{methods.map((m) => <article key={m.id} className="method-item">
        <div className="between"><strong>{m.name ?? m.id}</strong><span className="badge">{m.available === false ? '缺少条件' : m.status ?? '已登记'}</span></div>
        {m.description && <p>{m.description}</p>}{m.reason && <p className="muted">{m.reason}</p>}
        <div className="actions"><Button className="button subtle" onPress={() => setSelected(selected === m.id ? null : m.id)}>查看适用条件</Button>
          <a className="button secondary" href={href({ project, view: 'work', query: m.id })}>准备制作</a></div>
        {selected === m.id && <div className="method-experience">
          <StageGuide project={project} method={m.id} />
          {m.experience && <>
            <p className="muted">{m.experience.status === 'published' ? '已发布方法说明' : '试验方法'} · {m.experience.version}</p>
            {m.experience.local_review && <div className="experience-example"><strong>本机复盘 v{m.experience.local_review.revision}</strong>
              <p>{m.experience.local_review.notes}</p></div>}
            {!!m.experience.steps.length && <><h3>制作步骤</h3><ol>{m.experience.steps.map((step) => <li key={step}>{step}</li>)}</ol></>}
            {!!m.experience.checks.length && <><h3>怎样验片</h3><ul>{m.experience.checks.map((check) => <li key={check}>{check}</li>)}</ul></>}
            {!!m.experience.limits.length && <><h3>适用边界</h3><ul>{m.experience.limits.map((limit) => <li key={limit}>{limit}</li>)}</ul></>}
            {!!m.experience.examples.length && <><h3>样例与反例</h3>{m.experience.examples.map((example) => <div className="experience-example" key={example.label}>
              <strong>{example.label}</strong><p>{example.expectation}</p>{example.url && <a href={example.url}>打开实例</a>}
              {example.preview_url && <img className="method-example-preview" src={example.preview_url} alt={example.label} loading="lazy" />}
              {example.revision && <p>局部返工：{example.revision}</p>}
              {example.negative && <p className="muted">反例：{example.negative}</p>}
              {example.id && <Button className="button secondary" isDisabled={action.busy} onPress={() => void action.run(async () => {
                const experiment = await write<Project>('/projects', { title: example.label + ' · 练习', kind: 'experiment' });
                await write('/projects/' + experiment.id + '/examples', { example_id: example.id, variant: 'normal' });
                await client.invalidateQueries({ queryKey: ['projects'] });
                navigate({ project: experiment.id, view: 'work' });
              })}>载入独立试验项目</Button>}</div>)}</>}
            {!!m.experience.sources.length && <details><summary>方法来源</summary><ul>{m.experience.sources.map((source, i) =>
              <li key={i}>{typeof source === 'string' ? source : source.url
                ? <a href={source.url} target="_blank" rel="noreferrer">{source.title ?? source.url}</a> : source.title}</li>)}</ul></details>}
          </>}
          <Button className="button secondary" isDisabled={action.busy} onPress={() => void action.run(async () => {
            const experiment = await write<Project>('/projects', { title: '试验 · ' + (m.name ?? m.id), kind: 'experiment' });
            await client.invalidateQueries({ queryKey: ['projects'] });
            navigate({ project: experiment.id, view: 'work', query: m.id });
          })}>在独立试验项目使用</Button>
          <details><summary>输入和参数合同</summary><dl className="method-spec"><dt>方法版本</dt><dd>{m.id}</dd><dt>输入</dt>
            <dd><pre>{JSON.stringify(m.input_roles ?? m.inputs ?? {}, null, 2)}</pre></dd><dt>参数</dt>
            <dd><pre>{JSON.stringify(m.params_schema ?? m.params ?? {}, null, 2)}</pre></dd></dl></details>
        </div>}
      </article>)}</div>}
    <Alert value={action.error} />
  </div>;
}

function StageGuide({ project, method }: { project: string; method: string }) {
  const [phase, setPhase] = useState('prepare');
  const list = useQuery({ queryKey: ['method-packages', project, method],
    queryFn: ({ signal }) => request<{ matches: { id: string; version: string }[] }>(
      '/method-packages?project_id=' + project + '&method=' + encodeURIComponent(method), { signal }) });
  const pack = list.data?.matches[0];
  const guide = useQuery({ queryKey: ['stage-guide', project, pack?.id, pack?.version, phase], enabled: !!pack,
    queryFn: ({ signal }) => request<{ guide: string[]; evidence: string; version: string; sha256: string }>(
      '/method-packages?project_id=' + project + '&id=' + encodeURIComponent(pack!.id)
      + '&version=' + pack!.version + '&phase=' + phase, { signal }) });
  if (!pack) return null;
  return <div className="stage-guide"><label>制作阶段 <select className="input" value={phase}
    onChange={(e) => setPhase(e.target.value)}>
    {Object.entries({ prepare: '准备', execute: '执行', review: '检查', revise: '返工' }).map(([id, name]) =>
      <option key={id} value={id}>{name}</option>)}
  </select></label>{guide.data && <><p className="muted">方法包 {guide.data.version} · {guide.data.evidence}</p>
    <ol>{guide.data.guide.map((line) => <li key={line}>{line}</li>)}</ol></>}
    <Alert value={guide.isError ? readable(guide.error) : ''} />
  </div>;
}

export function Search({ snapshot, route }: { snapshot: Snapshot; route: Route }) {
  const [text, setText] = useState(route.query ?? '');
  const project = snapshot.project.id;
  const query = useQuery({ queryKey: ['search', project, route.query], queryFn: ({ signal }) => studio.search(project, route.query!, signal),
    enabled: !!route.query?.trim(), placeholderData: (old) => old });
  return <section className="page search-page"><h1>查找</h1>
    <form className="search-form" onSubmit={(e) => { e.preventDefault(); navigate({ project, view: 'search', query: text.trim() }); }}>
      <TextField className="grow" value={text} onChange={setText}><Label className="sr-only">查找当前项目</Label>
        <Input className="input" autoFocus placeholder="作品、消息、参考或制作…" /></TextField>
      <Button className="button primary" type="submit">查找</Button>
    </form>
    <Alert value={query.isError ? readable(query.error) : ''} />
    {query.isFetching && <p className="muted" role="status">正在查找，已读结果保留…</p>}
    {!route.query ? <p className="muted">输入作品名或讨论里的关键词。</p> : query.data && <>
      <SearchGroup title="作品" empty={!query.data.assets.length}>{query.data.assets.map((a) => {
        const v = selected(a);
        return <a className="search-result" key={a.id} href={href({ project, view: 'edit', asset: a.id, version: v.id, from: href(route).slice(1) })}>
          <img src={v.media_url} alt="" /><span>{a.name}<small>{v.id.slice(-6)}</small></span></a>;
      })}</SearchGroup>
      <SearchGroup title="消息" empty={!query.data.messages.length}>{query.data.messages.map((m) =>
        <a className="search-result" key={m.id} href={href({ project, view: 'chat', conversation: m.conversation_id, message: m.id })}>
          <Icon name="chat" /><span>{m.text.slice(0, 180)}<small>{m.role === 'user' ? '你的消息' : '助手消息'}</small></span></a>)}</SearchGroup>
      <SearchGroup title="参考" empty={!query.data.references.length}>{query.data.references.map((r) => <a
        className="search-result" key={r.id} href={href({ project, view: 'reference', version: r.version_id })}>
        <img src={r.media_url} alt="" /><span>{r.asset_name}<small>{r.purpose} · {r.note}</small></span></a>)}</SearchGroup>
      <SearchGroup title="制作" empty={!query.data.work.length}>{query.data.work.map((w) => <a className="search-result" key={w.id}
        href={href({ project, view: 'work', message: w.id })}><Icon name="work" /><span>{w.method}<small>{w.state}</small></span></a>)}</SearchGroup>
    </>}
  </section>;
}

function SearchGroup({ title, empty, children }: { title: string; empty: boolean; children: React.ReactNode }) {
  return <div className="section-block"><h2>{title}</h2>{empty ? <p className="muted section-empty">没有相关{title}。</p> : children}</div>;
}
