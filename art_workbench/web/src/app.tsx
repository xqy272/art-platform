import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useProjectEvents } from './events';
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import type { CSSProperties, FormEvent } from 'react';
import { Button, Checkbox, Dialog, GridList, GridListItem, Input, Label, Menu, MenuItem, MenuTrigger, Modal, ModalOverlay, Popover, TextArea, TextField } from 'react-aria-components';
import { ApiError, api, readable, request, save, stored, write } from './api';
import type { Asset, Crop, Project, Snapshot, Version } from './api';
import { href, navigate, useRoute } from './navigation';
import type { View } from './navigation';
import { Alert, Icon, useAction } from './ui';
import { Continuation, References, Search } from './project-pages';
import { Settings } from './settings';
import { ProductionWorkspace } from './production';
import { ComparisonSettings, MediaStage } from './media-stage';
import { Refinement } from './refinement';
import { ProjectArt, useProjectArt } from './project-art';
import { Pipeline } from './pipeline';
import { ClassifySelection, ImportDialog } from './import-dialog';
import { VersionAnnotations } from './annotations';
import { GameDelivery } from './game-delivery';
import { IntegrationStatus } from './integrations';
import type { AnnotationLocation } from './annotations';
const ConversationWorkspace = lazy(() => import('./conversation').then((module) => ({ default: module.ConversationWorkspace })));

function versionLabel(asset: Asset, version: Version) {
  if (!version.parent_id && !version.work_id) return '原图';
  return '候选 ' + (asset.versions.filter((v) => v.parent_id || v.work_id).findIndex((v) => v.id === version.id) + 1);
}

function preferred(asset: Asset) {
  return asset.versions.find((v) => v.id === asset.adoption.version_id) ?? asset.versions.at(-1)!;
}

function openVersion(snapshot: Snapshot, asset: Asset, version: Version, view: View) {
  return { project: snapshot.project.id, asset: asset.id, version: version.id, view };
}

export function App() {
  const route = useRoute();
  const client = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [dark, setDark] = useState(stored('workbench:theme') !== 'light');
  const heartbeat = useQuery({ queryKey: ['heartbeat'], queryFn: ({ signal }) => api.bootstrap(signal),
    refetchInterval: 10_000, refetchIntervalInBackground: false });
  const observedEpoch = useRef<string | null>(null);
  const projects = useQuery({ queryKey: ['projects'], queryFn: ({ signal }) => api.projects(signal) });
  const snapshot = useQuery({
    queryKey: ['workbench', route.project],
    queryFn: ({ signal }) => api.snapshot(route.project!, signal),
    enabled: !!route.project,
    refetchInterval: (query) => query.state.data?.work.some((w) => w.state === 'queued' || w.state === 'running') ? 400
      : route.view === 'chat' ? 1000 : false,
  });
  const data = snapshot.data;
  const missing = snapshot.error instanceof ApiError && snapshot.error.code === 'project_not_found';
  const objectKeys = ['asset','version','conversation','message','work'] as const;
  const importQuery = new URLSearchParams();
  for (const name of objectKeys) if (route[name]) importQuery.set(name,route[name]!);
  const aliases = useQuery({queryKey:['imported-link',route.project,importQuery.toString()], enabled:missing&&!!route.project,
    queryFn:({signal})=>request<{matches:{project:string;objects:Record<string,string>}[]}>(`/imported-links/${route.project}?${importQuery}`,{signal})});
  const importedMatches = aliases.data?.matches ?? [];
  const importedRoute = (match:{project:string;objects:Record<string,string>}) => ({...route,project:match.project,
    ...Object.fromEntries(objectKeys.map(name=>[name,route[name]?match.objects[route[name]!]:undefined]))});
  useEffect(()=>{
    if (aliases.data?.matches.length===1) location.replace(href(importedRoute(aliases.data.matches[0])));
  },[aliases.data]);
  useProjectEvents(data);
  const asset = data?.assets.find((a) => a.id === route.asset);
  const version = asset?.versions.find((v) => v.id === route.version);
  const focused = !!(data && asset && version && !adding && (route.view === 'edit' || route.view === 'review'));
  const refresh = () => client.invalidateQueries({ queryKey: ['workbench', route.project] });

  useEffect(() => {
    document.documentElement.dataset.theme = dark ? 'dark' : 'light';
    save('workbench:theme', dark ? 'dark' : 'light');
  }, [dark]);
  useEffect(() => {
    if (location.hash || adding || projects.isFetching || !projects.data?.length) return;
    const recent = stored('workbench:position');
    const recentProject = recent && new URLSearchParams(recent).get('project');
    if (recent && projects.data.some((p) => p.id === recentProject && !p.archived)) location.hash = recent;
  }, [route.project, adding, projects.isFetching, projects.data]);
  useEffect(() => {
    if (data && data.project.id === route.project && route.view !== 'projects') save('workbench:position', href(route).slice(1));
  }, [route, data]);
  useEffect(() => {
    const shortcut = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k' && route.project) {
        event.preventDefault();
        navigate({ project: route.project, view: 'search' });
      }
    };
    window.addEventListener('keydown', shortcut);
    return () => window.removeEventListener('keydown', shortcut);
  }, [route.project]);
  useEffect(() => {
    if (!heartbeat.data) return;
    if (observedEpoch.current && observedEpoch.current !== heartbeat.data.store_epoch) {
      client.removeQueries({ predicate: (q) => !['heartbeat'].includes(String(q.queryKey[0])) });
      client.invalidateQueries();
    }
    observedEpoch.current = heartbeat.data.store_epoch;
  }, [heartbeat.data?.store_epoch]);

  return <div className={focused ? 'app focused' : 'app'}>
    <header className="topbar">
      {focused && data && <a className="top-link" href={route.from ? '#' + route.from : href({ project: data.project.id, view: 'library' })}>
        <Icon name="back" /> {route.from?.includes('view=chat') ? '返回对话' : route.from?.includes('view=work') ? '返回制作' : '返回作品'}
      </a>}
      {!focused && <div className="wordmark"><span className="mark"><Icon name="library" /></span>美术工作台</div>}
      <div className="top-context">{focused && asset ? asset.name : data?.project.title
        ? <select aria-label="切换项目" value={data.project.id} className="project-switch" onChange={e=>navigate({project:e.target.value,
          view:['library','reference','work','pipeline'].includes(route.view)?route.view:'home'})}>
          {projects.data?.filter(p=>!p.archived||p.id===route.project).map(project=><option key={project.id} value={project.id}>{project.title}</option>)}
        </select> : '本地工作区'}</div>
      <div className="top-actions">{route.project && !focused && <a className="button icon" aria-label="查找当前项目"
        href={href({ project: route.project, view: 'search' })}><Icon name="search" /></a>}
        <Button className="button icon theme" aria-label={dark ? '切换浅色' : '切换深色'}
          onPress={() => setDark(!dark)}><Icon name="half" /></Button></div>
    </header>
    {!focused && <nav className="module-rail" aria-label="工作区">
      <a aria-label="项目" title="项目" href={href({view:'projects'})} aria-current={['projects','home','continuation'].includes(route.view)?'page':undefined} onClick={()=>setAdding(false)}><Icon name="home" /></a>
      {!adding && route.project && ([['library','library','作品'],['pipeline','branch','美术管线'],['reference','reference','参考'],
        ['work','work','制作'],['chat','chat','对话']] as const).map(([view,icon,name])=><a key={view} href={href({project:route.project,view})}
          title={name} aria-label={name} aria-current={route.view===view?'page':undefined}><Icon name={icon} /></a>)}
      {route.project&&<a className="module-settings" href={href({project:route.project,view:'settings',from:href(route).slice(1)})}
        title="设置与维护" aria-label="设置与维护" aria-current={route.view==='settings'?'page':undefined}><Icon name="settings" /></a>}
    </nav>}
    {!focused && <aside className="rail">
      <div className="rail-heading"><span>项目</span><Button className="button icon" aria-label="新建项目"
        onPress={() => setAdding(true)}><Icon name="plus" /></Button></div>
      <div className="project-list">{projects.data?.map((p) => <a key={p.id}
        className={p.id === route.project && !adding ? 'project active' : 'project'}
        href={href({ project: p.id, view: 'home' })} onClick={() => setAdding(false)}>{p.title}{p.archived ? '（已归档）' : ''}</a>)}</div>
      {!adding && route.project && <a className="continue-link" aria-current={route.view === 'continuation' ? 'page' : undefined}
        href={href({ project: route.project, view: 'continuation' })}><Icon name="work" />继续工作</a>}
      <div className="rail-foot"><IntegrationStatus online={!heartbeat.isError} compact /></div>
    </aside>}
    <main id="workspace">
      {heartbeat.isError && <div className="connection-banner" role="status">本地服务连接中断。已读作品和草稿保留，恢复连接后核对记录，不会自动重发制作。
        <Button className="button subtle" onPress={() => void heartbeat.refetch()}>重新连接</Button></div>}
      {adding || (projects.isSuccess && !projects.data.length) ? <ProjectForm
        cancel={projects.data?.length ? () => setAdding(false) : undefined}
        onCreated={async (id) => {
          await client.invalidateQueries({ queryKey: ['projects'] });
          navigate({ project: id, view: 'home' });
          setAdding(false);
        }} />
      : (projects.isError && !route.project) || (snapshot.isError && !data) ? <section className="page narrow">
        <h1>{aliases.data?.matches.length?'找到已迁移的项目':'工作区暂时不可用'}</h1>
        {aliases.isFetching ? <p role="status">正在查找迁移后的对象…</p> : !aliases.data?.matches.length && <Alert value={readable(snapshot.error ?? projects.error)} />}
        {importedMatches.length>1&&importedMatches.map(match=><a className="button secondary" key={match.project} href={href(importedRoute(match))}>{projects.data?.find(p=>p.id===match.project)?.title??match.project}</a>)}
        <Button className="button secondary" onPress={() => route.project ? void snapshot.refetch() : void projects.refetch()}>重新读取</Button>
      </section>
      : route.view === 'projects' && projects.data ? <ProjectsPage projects={projects.data} create={()=>setAdding(true)} refresh={()=>client.invalidateQueries({queryKey:['projects']})} />
      : !data ? <div className="page muted" role="status">正在读取工作区…</div>
      : <>
        {snapshot.isError && <Alert value={readable(snapshot.error)} />}
        {route.view === 'home' ? <ProjectArt key={data.project.id} snapshot={data} />
        : route.view === 'continuation' ? <Continuation snapshot={data} />
        : route.view === 'pipeline' ? <Pipeline key={`${data.project.id}:${route.query??''}`} snapshot={data} query={route.query} version={route.version} />
        : route.view === 'chat' ? <Suspense fallback={<p className="page muted" role="status">正在打开对话…</p>}>
          <ConversationWorkspace key={data.project.id} snapshot={data} route={route} /></Suspense>
        : route.view === 'reference' ? <References key={`${data.project.id}:${route.version??''}`} snapshot={data} initialVersion={route.version} />
        : route.view === 'settings' ? <Settings key={data.project.id} snapshot={data} route={route} dark={dark} setDark={setDark} />
        : route.view === 'search' ? <Search key={data.project.id} snapshot={data} route={route} />
        : route.view === 'work' ? <ProductionWorkspace snapshot={data} route={route} refresh={refresh} />
        : route.view === 'delivery' ? <DeliveryList snapshot={data} />
        : route.view === 'edit' && focused && asset && version ? <Editor key={version.id}
          snapshot={data} asset={asset} version={version} refresh={refresh} />
        : route.view === 'review' && focused && asset && version ? <Review key={version.id}
          snapshot={data} asset={asset} version={version} refresh={refresh} />
        : ['edit', 'review'].includes(route.view) ? <section className="page"><h1>没有找到这个作品版本</h1>
          <p className="muted">原链接的对象或版本不在当前项目中，不会自动改成最新作品。</p>
          <a className="button secondary" href={href({ project: data.project.id, view: 'library' })}>回到项目作品</a></section>
        : <Library key={data.project.id} snapshot={data} refresh={refresh} query={route.query} />}
      </>}
    </main>
  </div>;
}

function ProjectsPage({projects,create,refresh}: {projects:Project[];create:()=>void;refresh:()=>Promise<unknown>}) {
  return <section className="page"><header className="page-heading"><h1>项目</h1><div className="actions"><button className="button primary" onClick={create}>新建项目</button></div></header>
    <div className="art-panel project-directory">{projects.map(project=><a className="project-directory-row" href={href({project:project.id,view:'home'})} key={project.id}>
      <span className="character-avatar"><Icon name="home" /></span><strong>{project.title}</strong><span className="muted">{project.archived?'已归档':project.kind==='experiment'?'试验':'打开项目'}</span></a>)}</div>
    <ProjectImport onImported={async id=>{await refresh();navigate({project:id,view:'home'});}} />
    <SampleButton refresh={refresh} />
  </section>;
}

function SampleButton({refresh}: {refresh:()=>Promise<unknown>}) {
  const action=useAction();
  return <div className="actions"><button type="button" className="button secondary" disabled={action.busy} onClick={()=>void action.run(async()=>{
    const sample=await write<{project_id:string;asset_id:string;version_id:string}>('/open-sample',{});
    await refresh();navigate({project:sample.project_id,view:'work',query:'sequence.sheet@1',version:sample.version_id});
  })}>打开离线样例</button><Alert value={action.error} /></div>;
}

function ProjectImport({onImported}: {onImported:(id:string)=>Promise<void>}) {
  const [incoming,setIncoming]=useState<{package_id:string;preview:Record<string,unknown>}|null>(null);
  const action=useAction();
  return <details className="art-panel art-details"><summary>导入项目</summary><div className="stacked-form">
    <label>选择工作台项目包<input className="input" type="file" accept=".zip" onChange={e=>{
      const file=e.target.files?.[0]; if(file)void action.run(async()=>{setIncoming(null);setIncoming(await api.package(file));});
    }} /></label>
    {incoming&&<><pre className="safe-details">{JSON.stringify(incoming.preview,null,2)}</pre>
      <button className="button primary" disabled={action.busy||incoming.preview.kind!=='art-project'} onClick={()=>void action.run(async()=>{
        const result=await write<{project_id:string}>('/maintenance/import-project',{package_id:incoming.package_id});
        await onImported(result.project_id);
      })}>确认导入项目</button></>}
    <Alert value={action.error} />
  </div></details>;
}

function ProjectForm({ onCreated, cancel }: { onCreated: (id: string) => Promise<void>; cancel?: () => void }) {
  const [title, setTitle] = useState('');
  const action = useAction();
  const client = useQueryClient();
  return <section className="page narrow create">
    <span className="eyebrow">美术项目</span>
    <h1>新建项目</h1>
    <p className="muted">把原图、候选和交付放在同一个项目里。</p>
    <form onSubmit={(e: FormEvent) => {
      e.preventDefault();
      if (title.trim()) void action.run(async () => { await onCreated((await api.project(title)).id); });
    }}>
      <TextField value={title} onChange={setTitle} isRequired>
        <Label className="field-label">项目名称</Label>
        <Input className="input" autoFocus maxLength={80} placeholder="例如：森林提灯" />
      </TextField>
      <Alert value={action.error} />
      <div className="actions">
        <Button type="submit" className="button primary" isDisabled={!title.trim() || action.busy}>创建项目</Button>
        {cancel && <Button className="button secondary" onPress={cancel}>取消</Button>}
      </div>
    </form>
    {!cancel && <><ProjectImport onImported={onCreated} /><SampleButton refresh={async()=>{await client.invalidateQueries({queryKey:['projects']});}} /></>}
  </section>;
}

type ProjectProps = { snapshot: Snapshot; refresh: () => Promise<unknown> };
type VersionProps = ProjectProps & { asset: Asset; version: Version };

function Library({ snapshot, refresh, query }: ProjectProps & {query?:string}) {
  const picker = useRef<HTMLInputElement>(null);
  const [note, setNote] = useState('');
  const [imports, setImports] = useState<{ file: File; state: 'ready' | 'failed'; message?: string }[]>([]);
  const [filter, setFilter] = useState(() => stored('workbench:asset-filter:' + snapshot.project.id) ?? '');
  const [sort, setSort] = useState('created');
  const pageKey = 'workbench:asset-page:' + snapshot.cursor.store_epoch + ':' + snapshot.project.id;
  const [page, setPage] = useState(() => Math.max(0, Number(stored(pageKey) ?? '0') || 0));
  const selectionKey = 'workbench:asset-selection:' + snapshot.cursor.store_epoch + ':' + snapshot.project.id;
  const [selection, setSelection] = useState<Set<string>>(() => {
    try {
      const value = JSON.parse(stored(selectionKey) ?? '[]');
      return new Set(Array.isArray(value) ? value.filter((id) => typeof id === 'string') : []);
    } catch { return new Set(); }
  });
  const [preview, setPreview] = useState<Asset | null>(null);
  const [batch, setBatch] = useState(false);
  const [menuTarget, setMenuTarget] = useState<string | null>(null);
  const [metadataTarget, setMetadataTarget] = useState<{ asset: Asset; mode: 'rename' | 'tags' } | null>(null);
  const [protectedBy, setProtectedBy] = useState<string[]>([]);
  const [importDialog, setImportDialog] = useState(query === 'import');
  const [category, setCategory] = useState('');
  const [character, setCharacter] = useState(query?.startsWith('character_') ? query : '');
  const [batchId, setBatchId] = useState('');
  const action = useAction();
  const { project, assets } = snapshot;
  const info = useProjectArt(project.id);
  const art = info.data;
  const refreshArt = async () => {await refresh(); await info.refetch();};
  const importedBatch = art?.batches.find(item=>item.id===batchId);
  const scrollKey = 'workbench:asset-scroll:' + snapshot.cursor.store_epoch + ':' + snapshot.project.id;
  useEffect(() => { save(selectionKey, JSON.stringify([...selection])); }, [selectionKey, selection]);
  useEffect(() => {
    window.scrollTo(0, Number(stored(scrollKey) ?? '0'));
    const preserve = () => save(scrollKey, String(window.scrollY));
    window.addEventListener('scroll', preserve, { passive: true });
    return () => { window.removeEventListener('scroll', preserve); preserve(); };
  }, [scrollKey]);
  const shown = assets.filter(a=>(!category||(art?.classifications[a.id]?.category??'uncategorized')===category)
    && (!character||art?.classifications[a.id]?.character_id===character)
    && (!importedBatch||importedBatch.items.some(item=>item.asset_id===a.id))).filter((a) => [a.name, a.group_name, a.slot, ...(a.tags ?? [])]
    .filter(Boolean).join(' ').toLocaleLowerCase().includes(filter.toLocaleLowerCase())).sort(
    (a, b) => sort === 'name' ? a.name.localeCompare(b.name, 'zh-CN') : 0);
  const pageSize = 60;
  const pages = Math.max(1, Math.ceil(shown.length / pageSize));
  const currentPage = Math.min(page, pages - 1);
  const pageItems = shown.slice(currentPage * pageSize, (currentPage + 1) * pageSize);
  const goPage = (next: number) => { setPage(next); save(pageKey, String(next)); };
  const chosen = shown.filter((a) => selection.has(a.id));
  const single = chosen.length === 1 ? chosen[0] : null;
  return <section className="page">
    <div className="page-heading"><div><span className="eyebrow">{project.title}</span><h1>作品</h1></div>
      <Button className="button primary" isDisabled={action.busy||!art} onPress={() => setImportDialog(true)}>
        <Icon name="plus" />{action.busy ? '正在导入…' : '导入素材'}
      </Button>
      <input hidden multiple ref={picker} type="file" accept=".png,.jpg,.jpeg,.webp,.mp4,.zip" aria-label="导入素材文件" onChange={(e) => {
        const files = Array.from(e.target.files ?? []);
        e.target.value = '';
        if (!files.length) return;
        setNote('');
        void action.run(async () => {
          const results: { file: File; state: 'ready' | 'failed'; message?: string }[] = [];
          for (const file of files) {
            try {
              const added = await api.upload(project.id, file);
              results.push({ file, state: 'ready', ...(added.same_content_asset_id ? { message: '内容相同，已保留独立名称' } : {}) });
            } catch (error) { results.push({ file, state: 'failed', message: readable(error) }); }
            setImports([...results]);
          }
          await refresh();
          setNote('已导入 ' + results.filter((r) => r.state === 'ready').length + ' 项' +
            (results.some((r) => r.state === 'failed') ? '，未完成项保留在下方。' : '。'));
        });
      }} />
    </div>
    {importDialog&&art&&<ImportDialog project={project.id} info={art} assets={assets} close={()=>setImportDialog(false)} saved={refreshArt} />}
    <Alert value={action.error} />
    {!!protectedBy.length && <p className="hint">引用保护：{protectedBy.join('、')}。原文件没有移动。</p>}
    {note && <p className="hint" role="status">{note}</p>}
    {imports.some((r) => r.state === 'failed') && <div className="import-results">
      {imports.map((r) => <p key={r.file.name + r.file.size} className={r.state === 'failed' ? 'field-error' : 'muted'}>
        {r.file.name} · {r.state === 'ready' ? '已导入' : r.message}
      </p>)}
      <Button className="button secondary" isDisabled={action.busy} onPress={() => void action.run(async () => {
        const results = [...imports];
        for (let index = 0; index < results.length; index++) {
          if (results[index].state !== 'failed') continue;
          try { await api.upload(project.id, results[index].file); results[index] = { file: results[index].file, state: 'ready' }; }
          catch (error) { results[index] = { ...results[index], message: readable(error) }; }
          setImports([...results]);
        }
        await refresh();
      })}>只重试未导入项</Button>
    </div>}
    {!!assets.length && <div className="collection-toolbar"><TextField value={filter} onChange={(value) => {
      setFilter(value); setSelection(new Set()); goPage(0); save('workbench:asset-filter:' + project.id, value);
    }}><Label className="sr-only">筛选作品</Label><Input className="input" placeholder="查找作品…" /></TextField>
      <label className="sr-only" htmlFor="asset-sort">作品排序</label><select id="asset-sort" className="input" value={sort} onChange={(e) => { setSort(e.target.value); goPage(0); }}>
        <option value="created">导入顺序</option><option value="name">名称</option></select>
      {art&&<><select className="input" aria-label="按类别筛选作品" value={category} onChange={e=>{setCategory(e.target.value);goPage(0);}}>
        <option value="">全部类别</option>{Object.entries(art.categories).map(([id,name])=><option key={id} value={id}>{name}</option>)}</select>
        <select className="input" aria-label="按角色筛选作品" value={character} onChange={e=>{setCharacter(e.target.value);goPage(0);}}>
          <option value="">全部角色</option>{art.characters.map(role=><option key={role.id} value={role.id}>{role.name}</option>)}</select>
        {!!art.batches.length&&<select className="input" aria-label="按导入批次筛选作品" value={batchId} onChange={e=>{setBatchId(e.target.value);goPage(0);}}>
          <option value="">所有批次</option>{art.batches.map(item=><option key={item.id} value={item.id}>{new Date(item.created_at).toLocaleString()} · {item.count} 件</option>)}</select>}</>}
      {single && <div className="actions compact">
        <a className="button secondary" href={href(openVersion(snapshot, single, preferred(single), 'edit'))}>打开作品</a>
        <Button className="button secondary" onPress={() => setPreview(single)}>快速预览</Button>
        <a className="button secondary" href={href(openVersion(snapshot, single, preferred(single), 'review'))}>审阅</a>
      </div>}
      {!!chosen.length && <span className="muted">{chosen.length} 项已选</span>}
      {chosen.length > 1 && <Button className="button secondary" onPress={() => setBatch(!batch)}>批量处理所选</Button>}
    </div>}
    {shown.length > pageSize && <div className="collection-pagination" aria-label="作品分页">
      <Button className="button secondary" isDisabled={currentPage === 0} onPress={() => goPage(currentPage - 1)}>上一页</Button>
      <span role="status">第 {currentPage + 1} / {pages} 页 · {shown.length} 项</span>
      <Button className="button secondary" isDisabled={currentPage + 1 >= pages} onPress={() => goPage(currentPage + 1)}>下一页</Button>
    </div>}
    {batch && chosen.length > 1 && <BatchAssets snapshot={snapshot} assets={chosen} refresh={refresh} />}
    {art&&chosen.length>0&&chosen.length<=128&&<ClassifySelection project={project.id} info={art} assets={chosen} saved={refreshArt} />}
    {shown.length ? <div onContextMenu={(event) => {
      const element = (event.target as HTMLElement).closest<HTMLElement>('[data-asset-id]');
      const id = element?.dataset.assetId;
      if (!id) return;
      event.preventDefault(); setSelection(new Set([id])); setMenuTarget(id);
    }}
      onKeyDownCapture={(e) => {
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a' &&
          !['INPUT', 'TEXTAREA'].includes((e.target as HTMLElement).tagName)) {
          e.preventDefault(); e.stopPropagation();
          setSelection(new Set(shown.map((asset) => asset.id)));
          setNote('已选中当前筛选的 ' + shown.length + ' 项；之后新增的作品不会加入本次选择。');
          return;
        }
        if (e.key === 'F2' && single) {
          e.preventDefault(); setMetadataTarget({ asset: single, mode: 'rename' }); return;
        }
        if (e.code === 'Space' && !['INPUT', 'BUTTON'].includes((e.target as HTMLElement).tagName) && single) {
          e.preventDefault(); e.stopPropagation(); setPreview(single);
        }
      }}><GridList className="asset-grid" aria-label="项目作品" items={pageItems} dependencies={[menuTarget]}
      selectionMode="multiple" selectionBehavior="replace" selectedKeys={new Set(pageItems.filter((a) => selection.has(a.id)).map((a) => a.id))}
      onSelectionChange={(keys) => {
        const visible = new Set(pageItems.map((asset) => asset.id));
        const selected = keys === 'all' ? shown.map((asset) => asset.id) : [...keys].map(String);
        setSelection((before) => new Set([...before].filter((id) => !visible.has(id)).concat(selected)));
      }}
      onAction={(key) => {
        const item = shown.find((a) => a.id === key);
        if (item) navigate(openVersion(snapshot, item, preferred(item), 'edit'));
      }}>{(asset) => {
      const v = preferred(asset);
      return <GridListItem className="asset-card" key={asset.id} id={asset.id} data-asset-id={asset.id} textValue={asset.name + (asset.slot ? ' ' + asset.slot : '')}>
        <Checkbox slot="selection" aria-label={'选择 ' + asset.name} className="asset-checkbox"><span aria-hidden="true" /></Checkbox>
        <MenuTrigger isOpen={menuTarget === asset.id} onOpenChange={(open) => {
          if (open) { setSelection(new Set([asset.id])); setMenuTarget(asset.id); } else setMenuTarget(null);
        }}>
          <Button className="button icon asset-menu-trigger" aria-label={'作品操作 ' + asset.name}>⋯</Button>
          <Popover className="asset-menu-popover" placement="bottom end"><Menu className="asset-menu" aria-label={'操作 ' + asset.name}
            onAction={(key) => {
              setMenuTarget(null);
              if (key === 'open') navigate(openVersion(snapshot, asset, v, 'edit'));
              if (key === 'rename' || key === 'tags') setMetadataTarget({ asset, mode: key });
              if (key === 'trash') void action.run(async () => {
                setProtectedBy([]);
                try { await api.trash(asset, true); setSelection(new Set()); await refresh(); }
                catch (error) {
                  if (error instanceof ApiError && Array.isArray(error.details.references)) setProtectedBy(error.details.references.filter((v) => typeof v === 'string') as string[]);
                  if (error instanceof ApiError && error.code === 'asset_changed') await refresh();
                  throw error;
                }
              });
            }}>
            <MenuItem id="open">打开作品</MenuItem><MenuItem id="rename">重命名</MenuItem>
            <MenuItem id="tags">编辑标签</MenuItem><MenuItem id="trash">移到回收站</MenuItem>
          </Menu></Popover>
        </MenuTrigger>
        <div className="asset-thumb"><img src={v.media_url + '?preview=320'} alt="" loading="lazy" /></div>
        <div className="asset-cap"><strong>{asset.group_name ?? asset.name}</strong>
          {asset.slot && <span className="slot-label">{asset.slot.replaceAll('/', ' › ')}</span>}
          <span>{versionLabel(asset, v)} · {v.width} × {v.height}</span></div>
      </GridListItem>;
    }}</GridList></div>
      : <div className="empty"><Icon name="library" /><h2>{assets.length ? '没有符合条件的作品' : '这里还没有作品'}</h2>
        <p>{assets.length ? '试试其它名称，或清除筛选。' : '从原图、视频或可编辑媒体包开始；原件会保留。'}</p>
        {assets.length > 0 && <Button className="button secondary" onPress={() => { setFilter(''); setSelection(new Set()); }}>清除筛选</Button>}</div>}
    <ModalOverlay className="modal-overlay" isOpen={!!preview} onOpenChange={(open) => { if (!open) setPreview(null); }} isDismissable>
      <Modal className="preview-modal"><Dialog aria-label="作品快速预览">{preview && <>
        <div className="between"><strong>{preview.name}</strong><Button className="button icon" slot="close" aria-label="关闭快速预览"><Icon name="close" /></Button></div>
        <Stage version={preferred(preview)} alt={preview.name} /><a className="button secondary"
          href={href(openVersion(snapshot, preview, preferred(preview), 'edit'))}>打开作品详情</a>
      </>}</Dialog></Modal>
    </ModalOverlay>
    <ModalOverlay className="modal-overlay" isOpen={!!metadataTarget} onOpenChange={(open) => { if (!open) setMetadataTarget(null); }} isDismissable>
      <Modal className="metadata-modal"><Dialog aria-label={metadataTarget?.mode === 'tags' ? '编辑作品标签' : '重命名作品'}>
        {metadataTarget && <AssetMetadataForm key={metadataTarget.asset.id + metadataTarget.mode}
          original={metadataTarget.asset} current={snapshot.assets.find((a) => a.id === metadataTarget.asset.id) ?? metadataTarget.asset}
          mode={metadataTarget.mode} epoch={snapshot.cursor.store_epoch} onClose={() => setMetadataTarget(null)} refresh={refresh} />}
      </Dialog></Modal>
    </ModalOverlay>
  </section>;
}

function AssetMetadataForm({ original, current, mode, epoch, onClose, refresh }: {
  original: Asset; current: Asset; mode: 'rename' | 'tags'; epoch: string; onClose: () => void; refresh: () => Promise<unknown>;
}) {
  const key = 'workbench:metadata-draft:' + epoch + ':' + original.id;
  const [baseline, setBaseline] = useState(original);
  const [name, setName] = useState(() => {
    try { return JSON.parse(stored(key) ?? 'null')?.name ?? original.name; } catch { return original.name; }
  });
  const [tags, setTags] = useState(() => {
    try { return JSON.parse(stored(key) ?? 'null')?.tags ?? original.tags?.join('，') ?? ''; } catch { return original.tags?.join('，') ?? ''; }
  });
  const [conflicted, setConflicted] = useState(false);
  const action = useAction();
  useEffect(() => { save(key, JSON.stringify({ name, tags })); }, [name, tags, key]);
  return <form onSubmit={(event) => {
    event.preventDefault();
    void action.run(async () => {
      try { await api.metadata(baseline, name, tags.split(/[,，]/).map((s: string) => s.trim()).filter(Boolean)); }
      catch (error) {
        if (error instanceof ApiError && error.code === 'asset_changed') { setConflicted(true); await refresh(); }
        throw error;
      }
      save(key, null); await refresh(); onClose();
    });
  }}>
    <div className="between"><h2>{mode === 'tags' ? '编辑作品标签' : '重命名作品'}</h2>
      <Button className="button icon" aria-label="关闭并保留作品草稿" onPress={onClose}><Icon name="close" /></Button></div>
    <TextField value={name} onChange={setName} isRequired><Label className="field-label">作品名称</Label>
      <Input className="input" autoFocus={mode === 'rename'} maxLength={120} onKeyDown={(e) => {
        if (e.key === 'Escape') { e.preventDefault(); save(key, null); onClose(); }
      }} /></TextField>
    <TextField value={tags} onChange={setTags}><Label className="field-label">标签（逗号分隔）</Label><Input className="input" autoFocus={mode === 'tags'} /></TextField>
    <Alert value={action.error} />
    {conflicted && <div className="metadata-conflict"><p>当前名称：{current.name}</p><p>当前标签：{current.tags?.join('，') || '无'}</p>
      <Button className="button secondary" onPress={() => { setBaseline(current); setConflicted(false); action.setError(''); }}>以当前版本继续应用草稿</Button></div>}
    <div className="actions"><Button className="button primary" type="submit" isDisabled={action.busy || conflicted || !name.trim()}>保存作品信息</Button>
      <Button className="button secondary" onPress={() => { save(key, null); onClose(); }}>取消修改</Button></div>
  </form>;
}

function BatchAssets({ snapshot, assets, refresh }: ProjectProps & { assets: Asset[] }) {
  const [width, setWidth] = useState(64);
  const [height, setHeight] = useState(64);
  const [note, setNote] = useState('');
  const [failed, setFailed] = useState<{ asset: Asset; version: Version }[]>([]);
  const action = useAction();
  const targets = useRef(assets.map((asset) => ({ asset, version: preferred(asset), expected: asset.adoption.adoption_rev })));
  useEffect(() => { targets.current = assets.map((asset) => ({ asset, version: preferred(asset), expected: asset.adoption.adoption_rev })); }, [assets.map((a) => a.id).join(':')]);
  const submit = (items: { asset: Asset; version: Version }[]) => void action.run(async () => {
    const result = await write<{ items: { index: number; result?: unknown; error?: { message: string } }[] }>('/work-orders/batch', {
      project_id: snapshot.project.id, method: 'local.resize@1', params: { width, height, sampling: 'nearest' },
      items: items.map(({ version }) => ({ base_version_id: version.id, params: { width, height, sampling: 'nearest' }, refs: [] })),
    });
    const entries = result.items ?? [];
    const bad = entries.filter((item) => item.error);
    setFailed(bad.map((item) => items[item.index]).filter(Boolean));
    setNote('已接收 ' + (entries.length - bad.length) + ' 项；未接收 ' + bad.length + ' 项。只会对未接收项重试。');
    await refresh();
  });
  return <section className="inline-form"><h2>批量处理 {targets.current.length} 项</h2>
    <p className="muted">已固定所选作品和当前版本。缩放生成新候选，不改原图或采用。</p>
    <ul className="batch-targets">{targets.current.map(({ asset, version }) => <li key={asset.id}>{asset.name} · {versionLabel(asset, version)} · {version.id.slice(-6)}</li>)}</ul>
    <div className="fields"><label className="field-label">批量宽度（px）<input className="input" type="number" min={1} max={4096}
      value={width} onChange={(e) => setWidth(e.target.valueAsNumber)} /></label>
      <label className="field-label">批量高度（px）<input className="input" type="number" min={1} max={4096}
        value={height} onChange={(e) => setHeight(e.target.valueAsNumber)} /></label></div>
    <div className="actions"><Button className="button primary" isDisabled={action.busy || !Number.isInteger(width) || !Number.isInteger(height) || width < 1 || height < 1}
      onPress={() => submit(targets.current)}>为所选生成缩放候选</Button>
      {!!failed.length && <Button className="button secondary" isDisabled={action.busy} onPress={() => submit(failed)}>只重试未接收项</Button>}
      <Button className="button secondary" isDisabled={action.busy} onPress={() => void action.run(async () => {
        await write('/adoptions/batch', { items: targets.current.map(({ asset, version, expected }) => ({
          asset_id: asset.id, version_id: version.id, expected_rev: expected,
        })) });
        setNote('所有指定版本已一起采用，历史交付未改变。'); await refresh();
      })}>一起采用所选版本</Button></div>
    <Alert value={action.error} />{note && <p className="hint" role="status">{note}</p>}
  </section>;
}

const cropFields = [['x', '左侧'], ['y', '顶部'], ['width', '宽度'], ['height', '高度']] as const;

function Editor({ snapshot, asset, version, refresh }: VersionProps) {
  const draftKey = 'workbench:crop:' + snapshot.cursor.store_epoch + ':' + version.id;
  const [rect, setRect] = useState<Crop>(() => {
    try {
      const value = JSON.parse(stored(draftKey) ?? 'null');
      if (value && cropFields.every(([key]) => typeof value[key] === 'number')) return value;
    } catch { /* Fall back to the full source grid. */ }
    return { x: 0, y: 0, width: version.width, height: version.height };
  });
  const action = useAction();
  const [frameSpan, setFrameSpan] = useState<{ first: number; last: number } | undefined>(() => {
    try { return JSON.parse(stored(draftKey + ':frames') ?? 'null') ?? undefined; } catch { return undefined; }
  });
  const changeFrameSpan = (span: { first: number; last: number }) => {
    setFrameSpan(span); save(draftKey + ':frames', JSON.stringify(span));
  };
  const past = useRef<Crop[]>([]);
  const future = useRef<Crop[]>([]);
  const [, changeHistory] = useState(0);
  const updateRect = (next: Crop) => {
    past.current.push(rect); future.current = [];
    setRect(next); save(draftKey, JSON.stringify(next)); changeHistory((v) => v + 1);
  };
  const undoRect = () => {
    const previous = past.current.pop();
    if (!previous) return;
    future.current.push(rect); setRect(previous); save(draftKey, JSON.stringify(previous)); changeHistory((v) => v + 1);
  };
  const redoRect = () => {
    const next = future.current.pop();
    if (!next) return;
    past.current.push(rect); setRect(next); save(draftKey, JSON.stringify(next)); changeHistory((v) => v + 1);
  };
  const valid = cropFields.every(([key]) => Number.isSafeInteger(rect[key])) && rect.x >= 0 && rect.y >= 0
    && rect.width > 0 && rect.height > 0 && rect.x + rect.width <= version.width && rect.y + rect.height <= version.height;
  const overlay: CSSProperties | undefined = valid ? {
    left: (rect.x / version.width * 100) + '%', top: (rect.y / version.height * 100) + '%',
    width: (rect.width / version.width * 100) + '%', height: (rect.height / version.height * 100) + '%',
  } : undefined;
  return <section className="focus-layout editor" aria-label="精修" onKeyDown={(event) => {
    const isText = ['INPUT', 'TEXTAREA'].includes((event.target as HTMLElement).tagName);
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
      event.preventDefault(); save(draftKey, JSON.stringify(rect));
    }
    if (isText) return;
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z') {
      event.preventDefault(); event.shiftKey ? redoRect() : undoRect();
    }
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'y') {
      event.preventDefault(); redoRect();
    }
  }}>
    <div className="canvas-area">
      <div className="canvas-bar">{versionLabel(asset, version)}<span>{version.width} × {version.height} px</span></div>
      <MediaStage version={version} alt={asset.name} overlay={overlay} onSelection={updateRect}
        onFrameSpan={(first, last) => changeFrameSpan({ first, last })} />
    </div>
    <aside className="tool-panel">
      <span className="eyebrow">精修 · 本地处理</span><h1><Icon name="crop" /> 裁切</h1>
      <p className="muted">以当前版本为起点，按原图像素选范围。</p>
      <form onSubmit={(e) => {
        e.preventDefault();
        if (valid) void action.run(async () => {
          await api.crop(snapshot.project.id, version.id, rect);
          await refresh();
          navigate({ project: snapshot.project.id, view: 'work' });
        });
      }}>
        <div className="fields">{cropFields.map(([key, name]) => <TextField key={key}>
          <Label className="field-label">{name}（px）</Label>
          <Input type="number" className="input" step={1} value={Number.isNaN(rect[key]) ? '' : rect[key]}
            onChange={(e) => {
              const next = { ...rect, [key]: e.target.valueAsNumber };
              if (Object.values(next).every(Number.isFinite)) updateRect(next);
              else setRect(next);
            }} />
        </TextField>)}</div>
        <div className="actions compact editor-history">
          <Button className="button subtle" isDisabled={!past.current.length} onPress={undoRect}>撤销参数</Button>
          <Button className="button subtle" isDisabled={!future.current.length} onPress={redoRect}>重做参数</Button>
          <Button className="button subtle" onPress={() => updateRect({ x: 0, y: 0, width: version.width, height: version.height })}>重置范围</Button>
        </div>
        <Alert value={action.error || (valid ? '' : '裁切范围须在原图内，宽高须大于零。')} />
        <Button className="button primary wide" type="submit" isDisabled={!valid || action.busy}>
          {action.busy ? '正在提交…' : '生成候选'}
        </Button>
      </form>
      <Refinement snapshot={snapshot} asset={asset} version={version} rect={rect} frameSpan={frameSpan}
        setFrameSpan={changeFrameSpan} refresh={refresh} />
      <VersionLinks snapshot={snapshot} asset={asset} version={version} view="edit" />
      <a className="button secondary wide" href={href(openVersion(snapshot, asset, version, 'review'))}>打开审阅</a>
      <a className="button secondary wide" href={href({ project: snapshot.project.id, view: 'work', query: 'local.resize@1', version: version.id })}>选择其它制作方法</a>
      <ExternalEdit snapshot={snapshot} asset={asset} version={version} refresh={refresh} />
      <EditorFeedback snapshot={snapshot} asset={asset} version={version} rect={rect} />
    </aside>
  </section>;
}

function Stage({ version, alt, overlay }: { version: Version; alt: string; overlay?: CSSProperties }) {
  return <MediaStage key={version.id} version={version} alt={alt} overlay={overlay} />;
}

function VersionLinks({ snapshot, asset, version, view }: { snapshot: Snapshot; asset: Asset; version: Version; view: View }) {
  return <div className="versions">
    <h2>版本</h2>
    {asset.versions.map((v) => <a key={v.id} className={v.id === version.id ? 'version selected' : 'version'}
      href={href(openVersion(snapshot, asset, v, view))} aria-current={v.id === version.id ? 'true' : undefined}>
      <span>{versionLabel(asset, v)}</span>
      {asset.adoption.version_id === v.id ? <span className="badge ready">已采用</span> : <span className="muted">{v.width} × {v.height}</span>}
    </a>)}
  </div>;
}

function Review({ snapshot, asset, version, refresh }: VersionProps) {
  const comparisonKey = 'workbench:comparison:' + snapshot.cursor.store_epoch + ':' + version.id;
  const [baseline, setBaseline] = useState(() => stored(comparisonKey) ?? (asset.adoption.version_id !== version.id
    ? asset.adoption.version_id ?? version.parent_id ?? '' : version.parent_id ?? ''));
  const source = asset.versions.find((v) => v.id === baseline);
  const action = useAction();
  const [download, setDownload] = useState<string | null>(null);
  const [undo, setUndo] = useState<{ version: string; expected: number } | null>(null);
  const [side, setSide] = useState<'source' | 'candidate'>('candidate');
  const [noteSelection,setNoteSelection]=useState<AnnotationLocation>();
  const [locate,setLocate]=useState<AnnotationLocation>();
  const adopted = asset.adoption.version_id === version.id;
  const adoptedVersion = asset.versions.find((v) => v.id === asset.adoption.version_id);
  const panes = source ? [source, version] : [version];
  return <section className="focus-layout review" aria-label="审阅">
    <ComparisonSettings playable={panes.some((v) => Array.isArray(v.manifest?.frames) || Array.isArray(v.manifest?.clips) || Array.isArray(v.manifest?.native_clips))}><div className={source ? 'comparison dual' : 'comparison'} data-side={side}>
      {source && <div className="compact-tabs" aria-label="切换审阅画面">
        <Button className="button secondary" aria-pressed={side === 'source'}
          onPress={() => setSide('source')}>{versionLabel(asset, source)}</Button>
        <Button className="button secondary" aria-pressed={side === 'candidate'}
          onPress={() => setSide('candidate')}>{versionLabel(asset, version)}</Button>
      </div>}
      {panes.map((v) => <div className="canvas-area" key={v.id} data-pane={v.id === version.id ? 'candidate' : 'source'}>
        <div className={version.id === v.id ? 'canvas-bar active' : 'canvas-bar'}>{versionLabel(asset, v)}
          <span>{v.width} × {v.height} px</span></div>
        <MediaStage version={v} alt={versionLabel(asset, v) + ' · ' + asset.name} locate={v.id===version.id?locate:undefined}
          onSelection={v.id===version.id?rect=>setNoteSelection({kind:'region',...rect}):undefined}
          onFrameSpan={v.id===version.id?(first,last,clip)=>setNoteSelection({kind:'frames',clip_id:clip??null,first,last}):undefined} />
      </div>)}
    </div></ComparisonSettings>
    <aside className="tool-panel">
      <span className="eyebrow">版本审阅</span><h1>{versionLabel(asset, version)}</h1>
      {asset.slot && <p className="slot-label">采用范围：{asset.group_name ?? asset.name} › {asset.slot.replaceAll('/', ' › ')}</p>}
      <label className="field-label baseline-picker">比较基准<select className="input" value={baseline} onChange={(e) => {
        setBaseline(e.target.value); save(comparisonKey, e.target.value);
      }}><option value="">选择比较基准</option>{asset.versions.filter((v) => v.id !== version.id).map((v) =>
        <option key={v.id} value={v.id}>{versionLabel(asset, v)} · {v.width} × {v.height}</option>)}</select></label>
      <p className="muted">当前采用：{adoptedVersion ? versionLabel(asset, adoptedVersion) : '尚未采用'}</p>
      <Button className={adopted ? 'button secondary wide' : 'button primary wide'} isDisabled={action.busy || adopted}
        onPress={() => void action.run(async () => {
          try {
            const before = asset.adoption.version_id;
            const adopted = await api.adopt(asset.id, version.id, asset.adoption.adoption_rev);
            if (before) setUndo({ version: before, expected: adopted.adoption_rev });
          }
          catch (e) { if (e instanceof ApiError && e.code === 'adoption_changed') await refresh(); throw e; }
          await refresh();
        })}>{adopted ? '已采用当前版本' : '采用当前版本'}</Button>
      {undo && <Button className="button subtle wide" isDisabled={action.busy} onPress={() => void action.run(async () => {
        try { await api.adopt(asset.id, undo.version, undo.expected); }
        catch (error) { if (error instanceof ApiError && error.code === 'adoption_changed') await refresh(); throw error; }
        setUndo(null); await refresh();
      })}>撤回这次采用，恢复之前版本</Button>}
      <Button className="button secondary wide" isDisabled={action.busy} onPress={() => void action.run(async () => {
        const delivery = await api.deliver(snapshot.project.id, version.id);
        setDownload(delivery.download_url);
        await refresh();
      })}>生成交付包</Button>
      {download && <a className="button primary wide" href={download}><Icon name="delivery" /> 下载 ZIP</a>}
      {download && <a className="button secondary wide" href={href({project:snapshot.project.id,view:'delivery'})}>查看成套交付</a>}
      <Alert value={action.error} />
      <VersionAnnotations project={snapshot.project.id} version={version} selection={noteSelection}
        onLocate={location=>{setSide('candidate');setLocate({...location});}} />
      <ReviewFeedback snapshot={snapshot} asset={asset} version={version} />
      <a className="button secondary wide" href={href({project:snapshot.project.id,view:'reference',version:version.id})}>添加参考用途</a>
      <VersionLinks snapshot={snapshot} version={version} asset={asset} view="review" />
      <a className="button secondary wide" href={href(openVersion(snapshot, asset, version, 'edit'))}>继续精修此版本</a>
      <VersionDetails version={version} />
    </aside>
  </section>;
}

function VersionDetails({ version }: { version: Version }) {
  return <details className="version-details"><summary>源、方法与检查依据</summary>
    <p className="muted">版本：{version.id.slice(-8)} · {version.width} × {version.height}</p>
    <p className="muted">文件完整性与人工画面评审分别记录；导出成功不代表引擎实装通过。</p>
    {!!version.files?.length && <div className="source-files">{version.files.filter((f) => !/^frames\//.test(f.name)).map((f) =>
      <a href={f.url} key={f.name} download>{f.name}</a>)}</div>}
    {version.manifest && <pre className="safe-details">{JSON.stringify(version.manifest, null, 2)}</pre>}
  </details>;
}

function ExternalEdit({ snapshot, asset, version, refresh }: VersionProps) {
  const key = 'workbench:checkout:' + snapshot.cursor.store_epoch + ':' + version.id;
  const [checkout, setCheckout] = useState<{ id: string; download_url: string } | null>(() => {
    try { return JSON.parse(stored(key) ?? 'null'); } catch { return null; }
  });
  const [returned, setReturned] = useState(false);
  const action = useAction();
  const picker = useRef<HTMLInputElement>(null);
  const native = version.files?.some((f) => /\.(aseprite|ase|tmj|efkefc)$/.test(f.name));
  return <details className="external-edit"><summary>交给外部编辑器</summary>
    <p className="muted">{native
      ? '下载并解压副本，用原编辑器修改；可导回 ASE、Tiled 地图或 Effekseer 源，工作台会重建预览。含依赖或多个特效时请上传整个签出 ZIP。'
      : version.files?.some((f) => /\.(kra|ora|json|efkproj|tmx)$/.test(f.name))
        ? '签出当前版本的源与依赖，导回先检查基底和引用。' : '当前为图像副本；不把 PNG 当作已有分层工程。'}</p>
    <Button className="button secondary wide" isDisabled={action.busy} onPress={() => void action.run(async () => {
      const result = await api.checkout(version.id);
      const id = result.id ?? result.checkout_id;
      if (!id) throw new ApiError(502, 'checkout_unavailable', '服务没有返回签出标识。');
      const value = { id, download_url: result.download_url };
      setCheckout(value); save(key, JSON.stringify(value)); setReturned(false);
    })}>签出这个版本</Button>
    {checkout && <>
      <a className="button secondary wide" href={checkout.download_url}>下载工作副本</a>
      <Button className="button secondary wide" isDisabled={action.busy || returned} onPress={() => picker.current?.click()}>
        {returned ? '已导回新候选' : '导回改稿'}</Button>
      <input hidden ref={picker} type="file" accept={native ? '.ase,.aseprite,.tmj,.json,.efk,.efkefc,.zip' : '.png,.zip'} aria-label="导回外部改稿" onChange={(e) => {
        const file = e.target.files?.[0]; e.target.value = '';
        if (file) void action.run(async () => { await api.checkin(checkout.id, file); await refresh(); setReturned(true); });
      }} />
      <p className="muted">{asset.name} · {versionLabel(asset, version)}，导回生成新候选，原件保留。</p>
    </>}
    <Alert value={action.error} />
  </details>;
}

function EditorFeedback({ snapshot, asset, version, rect }: Omit<VersionProps, 'refresh'> & { rect: Crop }) {
  const key = 'workbench:feedback:' + snapshot.cursor.store_epoch + ':' + version.id;
  const [text, setText] = useState(stored(key) ?? '');
  return <details className="editor-feedback"><summary>向助手说明修改</summary><p className="muted">反馈固定到当前版本和区域。它是修改说明，尚未成为执行蒙版。</p>
    <TextField value={text} onChange={(value) => { setText(value); save(key, value); }}><Label className="sr-only">画面修改说明</Label>
      <TextArea className="input" rows={3} placeholder="只改哪里，哪些要保留…" /></TextField>
    <a className={'button secondary wide' + (!text.trim() ? ' disabled-link' : '')} aria-disabled={!text.trim()}
      href={text.trim() ? href({ project: snapshot.project.id, view: 'chat', version: version.id,
        region: JSON.stringify(rect),
        query: text + '\n\n修改起点：' + asset.name + ' · ' + versionLabel(asset, version) +
          '\n画面范围：左侧 ' + rect.x + '，顶部 ' + rect.y + '，宽 ' + rect.width + '，高 ' + rect.height + ' 像素。范围外保持。' }) : undefined}>
      带着版本与范围继续讨论</a>
  </details>;
}

function ReviewFeedback({ snapshot, asset, version }: Omit<VersionProps, 'refresh'>) {
  const key = 'workbench:review-note:' + snapshot.cursor.store_epoch + ':' + version.id;
  const [note, setNote] = useState(stored(key) ?? '');
  const [verdict, setVerdict] = useState<'adoptable' | 'revise' | 'reject'>('revise');
  const [saved, setSaved] = useState(false);
  const action = useAction();
  return <details className="review-feedback"><summary>评审与局部返工</summary>
    <select className="input" aria-label="评审结论" value={verdict} onChange={(e) => { setVerdict(e.target.value as typeof verdict); setSaved(false); }}>
      <option value="revise">需要修改</option><option value="adoptable">可用</option><option value="reject">不可用</option></select>
    <TextField value={note} onChange={(value) => { setNote(value); save(key, value); setSaved(false); }}>
      <Label className="field-label">具体反馈</Label><TextArea className="input" rows={3} placeholder="说明位置、区间和需要保留的内容" /></TextField>
    <Button className="button secondary wide" isDisabled={action.busy} onPress={() => void action.run(async () => {
      await api.review(version.id, verdict, note); setSaved(true);
    })}>保存这版评审</Button>
    {saved && <p className="hint" role="status">已保存评审；采用和重新制作由各自操作决定。</p>}
    <Alert value={action.error} />
    {note.trim() && <a className="button secondary wide" href={href({ project: snapshot.project.id, view: 'chat', version: version.id,
      query: '请按反馈修改 ' + asset.name + '：\n' + note })}>把反馈带到新工作</a>}
  </details>;
}

const workLabels: Record<string, string> = { queued: '已接收', running: '制作中', ready: '候选已就绪', failed: '未完成', stopped: '已停止', waiting: '等待处理' };

function WorkList({ snapshot }: { snapshot: Snapshot }) {
  return <section className="page">
    <span className="eyebrow">{snapshot.project.title}</span><h1>制作</h1>
    {snapshot.work.length ? <div className="records">{snapshot.work.map((work) => {
      const asset = snapshot.assets.find((a) => a.versions.some((v) => v.id === work.base_version_id));
      const version = asset?.versions.find((v) => v.id === work.version_id);
      return <article key={work.id}>
        <div><strong>{asset?.name ?? '作品'}</strong>
          <p className="muted">本地裁切 · {work.params.width} × {work.params.height} px</p>
          {work.error && <Alert value={work.error.message} />}
        </div>
        <span className={'badge ' + work.state} role="status">{workLabels[work.state]}</span>
        {asset && version && <a className="button secondary" href={href(openVersion(snapshot, asset, version, 'review'))}>查看候选</a>}
      </article>;
    })}</div> : <div className="empty"><Icon name="work" /><h2>还没有制作记录</h2><p>从作品打开一张图，生成第一个候选。</p></div>}
  </section>;
}

function DeliveryList({ snapshot }: { snapshot: Snapshot }) {
  return <section className="page">
    <span className="eyebrow">{snapshot.project.title}</span><h1>交付</h1>
    <GameDelivery snapshot={snapshot} />
    {snapshot.deliveries.length ? <div className="records">{snapshot.deliveries.map((bundle) => {
      const asset = snapshot.assets.find((a) => a.versions.some((v) => v.id === bundle.version_id));
      const version = asset?.versions.find((v) => v.id === bundle.version_id);
      return <article key={bundle.id}>
        <div><strong>{asset?.name ?? '作品'}</strong>
          <p className="muted">{asset && version ? versionLabel(asset, version) + ' · ' : ''}通用资产包 · {Math.ceil(bundle.bytes / 1024)} KiB</p>
        </div>
        <a className="button secondary" href={bundle.download_url}><Icon name="delivery" /> 下载 ZIP</a>
      </article>;
    })}</div> : <div className="empty"><Icon name="delivery" /><h2>还没有交付包</h2><p>在审阅里选择要交付的版本，生成通用 ZIP。</p></div>}
  </section>;
}
