import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useProjectEvents } from './events';
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import type { CSSProperties, FormEvent } from 'react';
import { Button, Checkbox, Dialog, GridList, GridListItem, Input, Label, Menu, MenuItem, MenuTrigger, Modal, ModalOverlay, Popover, TextArea, TextField } from 'react-aria-components';
import { ApiError, api, readable, request, save, stored, write } from './api';
import type { Asset, Crop, Snapshot, Version } from './api';
import { href, navigate, useRoute } from './navigation';
import type { Route, View } from './navigation';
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
import { ApplicationMenu, LibrarySidebar, ModuleRail, ProjectSidebar, WorkspaceHeader } from './workbench-shell';
import { ProjectsPage } from './projects-page';
import { assetSearchText, mediaName, pendingCandidate, preferred, versionLabel } from './artwork';
import type { AnnotationLocation } from './annotations';
const ConversationWorkspace = lazy(() => import('./conversation').then((module) => ({ default: module.ConversationWorkspace })));

function openVersion(snapshot: Snapshot, asset: Asset, version: Version, view: View) {
  return { project: snapshot.project.id, asset: asset.id, version: version.id, view };
}

export function App() {
  const route = useRoute();
  const client = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [dark, setDark] = useState(() => (stored('workbench:theme') ?? 'light') === 'dark');
  const [sidebar, setSidebar] = useState(() => stored('workbench:left-sidebar') !== 'closed');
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
  const directory = adding || route.view === 'projects';
  const canShowSidebar = directory || ['home', 'continuation', 'library', 'work', 'delivery'].includes(route.view);
  const showSidebar = sidebar && canShowSidebar;
  const projectList = projects.data ?? [];
  const refresh = () => client.invalidateQueries({ queryKey: ['workbench', route.project] });
  const refreshProjects = () => client.invalidateQueries({ queryKey: ['projects'] });
  const browse = (next: Route) => { setAdding(false); navigate(next); };
  const toggleSidebar = () => { setSidebar(!sidebar); save('workbench:left-sidebar', sidebar ? 'closed' : 'open'); };
  const toggleTheme = () => setDark(previous => !previous);

  useEffect(() => {
    if (directory && projects.data) void refreshProjects();
  }, [directory]);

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

  return <div className={focused ? 'workbench-shell focused' : 'workbench-shell'}>
    <ApplicationMenu route={route} dark={dark} online={heartbeat.isError ? false : heartbeat.data ? true : undefined}
      toggleTheme={toggleTheme} create={() => setAdding(true)} browse={browse} toggleSidebar={toggleSidebar} canToggleSidebar={canShowSidebar} />
    <ModuleRail route={route} onBrowse={() => setAdding(false)} />
    <div className="workspace-frame" data-sidebar={showSidebar || undefined} data-mode={route.view}>
      {showSidebar && <aside className="workspace-sidebar" aria-label="工作区侧栏">
        {!directory && route.view === 'library' && data ? <LibrarySidebar snapshot={data} route={route} />
          : <ProjectSidebar projects={projectList} route={route} create={() => setAdding(true)} onBrowse={() => setAdding(false)} />}
      </aside>}
      <main id="workspace">
        <WorkspaceHeader route={directory ? { ...route, view: 'projects' } : route} project={directory ? undefined : data?.project}
          projects={projectList} asset={focused ? asset : undefined} dark={dark} toggleTheme={toggleTheme}
          sidebar={showSidebar} toggleSidebar={canShowSidebar ? toggleSidebar : undefined} />
      {heartbeat.isError && <div className="connection-banner" role="status">本地服务连接中断。已读作品和草稿保留，恢复连接后核对记录，不会自动重发制作。
        <Button className="button subtle" onPress={() => void heartbeat.refetch()}>重新连接</Button></div>}
      {directory && (projects.data || adding) ? <ProjectsPage projects={projectList} creating={adding} create={() => setAdding(true)}
        query={route.view === 'projects' ? route.query : undefined} cancel={() => setAdding(false)} refresh={refreshProjects}
        onOpen={(id, source) => browse({ project: id, view: 'home', query: source ? 'sample' : undefined, version: source })} />
      : (projects.isError && directory) || (!directory && snapshot.isError && !data) ? <section className="page narrow">
        <h1>{aliases.data?.matches.length?'找到已迁移的项目':'工作区暂时不可用'}</h1>
        {aliases.isFetching ? <p role="status">正在查找迁移后的对象…</p> : !aliases.data?.matches.length && <Alert value={readable(snapshot.error ?? projects.error)} />}
        {importedMatches.length>1&&importedMatches.map(match=><a className="button secondary" key={match.project} href={href(importedRoute(match))}>{projects.data?.find(p=>p.id===match.project)?.title??match.project}</a>)}
        <Button className="button secondary" onPress={() => route.project ? void snapshot.refetch() : void projects.refetch()}>重新读取</Button>
      </section>
      : !data ? <div className="page muted" role="status">正在读取工作区…</div>
      : <>
        {snapshot.isError && <Alert value={readable(snapshot.error)} />}
        {route.view === 'home' ? <ProjectArt key={data.project.id} snapshot={data} sampleVersion={route.query === 'sample' ? route.version : undefined} />
        : route.view === 'continuation' ? <Continuation snapshot={data} />
        : route.view === 'pipeline' ? <Pipeline key={`${data.project.id}:${route.query??''}`} snapshot={data} query={route.query} version={route.version} />
        : route.view === 'chat' ? <Suspense fallback={<p className="page muted" role="status">正在打开对话…</p>}>
          <ConversationWorkspace key={data.project.id} snapshot={data} route={route} /></Suspense>
        : route.view === 'reference' ? <References key={`${data.project.id}:${route.version??''}`} snapshot={data} initialVersion={route.version} />
        : route.view === 'settings' ? <Settings key={data.project.id} snapshot={data} route={route} dark={dark} setDark={setDark}
          sidebar={sidebar} toggleSidebar={toggleSidebar} />
        : route.view === 'search' ? <Search key={data.project.id} snapshot={data} route={route} />
        : route.view === 'work' ? <ProductionWorkspace snapshot={data} route={route} refresh={refresh} />
        : route.view === 'delivery' ? <DeliveryList snapshot={data} />
        : route.view === 'edit' && focused && asset && version ? <Editor key={version.id}
          snapshot={data} asset={asset} version={version} refresh={refresh} from={route.from} />
        : route.view === 'review' && focused && asset && version ? <Review key={version.id}
          snapshot={data} asset={asset} version={version} refresh={refresh} from={route.from} />
        : ['edit', 'review'].includes(route.view) ? <section className="page"><h1>没有找到这个作品版本</h1>
          <p className="muted">原链接的对象或版本不在当前项目中，不会自动改成最新作品。</p>
          <a className="button secondary" href={href({ project: data.project.id, view: 'library' })}>回到项目作品</a></section>
        : <Library key={data.project.id} snapshot={data} refresh={refresh} route={route} />}
      </>}
      </main>
    </div>
  </div>;
}

type ProjectProps = { snapshot: Snapshot; refresh: () => Promise<unknown> };
type VersionProps = ProjectProps & { asset: Asset; version: Version };

function Library({ snapshot, refresh, route }: ProjectProps & {route: Route}) {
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
  const [importDialog, setImportDialog] = useState(route.query === 'import');
  const [layout, setLayout] = useState(() => stored('workbench:asset-layout') === 'list' ? 'list' : 'grid');
  const [showInspector, setShowInspector] = useState(true);
  const { category, character } = route;
  const [batchId, setBatchId] = useState('');
  const action = useAction();
  const { project, assets } = snapshot;
  const info = useProjectArt(project.id);
  const art = info.data;
  const refreshArt = async () => {await refresh(); await info.refetch();};
  const importedBatch = art?.batches.find(item=>item.id===batchId);
  const scrollKey = 'workbench:asset-scroll:' + snapshot.cursor.store_epoch + ':' + snapshot.project.id;
  useEffect(() => { save(selectionKey, JSON.stringify([...selection])); }, [selectionKey, selection]);
  useEffect(() => { if (route.query === 'import') setImportDialog(true); }, [route.query]);
  useEffect(() => {
    window.scrollTo(0, Number(stored(scrollKey) ?? '0'));
    const preserve = () => save(scrollKey, String(window.scrollY));
    window.addEventListener('scroll', preserve, { passive: true });
    return () => { window.removeEventListener('scroll', preserve); preserve(); };
  }, [scrollKey]);
  const shown = assets.filter(a=>(!category||(art?.classifications[a.id]?.category??'uncategorized')===category)
    && (!character||art?.classifications[a.id]?.character_id===character)
    && (!importedBatch||importedBatch.items.some(item=>item.asset_id===a.id))).filter((a) => !filter.trim() || assetSearchText(a).includes(filter.trim().toLocaleLowerCase())).sort(
    (a, b) => sort === 'name' ? a.name.localeCompare(b.name, 'zh-CN') : 0);
  const pageSize = 60;
  const pages = Math.max(1, Math.ceil(shown.length / pageSize));
  const currentPage = Math.min(page, pages - 1);
  const pageItems = shown.slice(currentPage * pageSize, (currentPage + 1) * pageSize);
  const goPage = (next: number) => { setPage(next); save(pageKey, String(next)); };
  const chosen = shown.filter((a) => selection.has(a.id));
  const single = chosen.length === 1 ? chosen[0] : null;
  const library = { project: project.id, view: 'library' as const, category, character };
  const filterScope = (values: Partial<Route>) => { goPage(0); navigate({ ...library, ...values }); };
  const clearFilters = () => { setFilter(''); save('workbench:asset-filter:' + project.id, ''); setBatchId(''); setSelection(new Set()); filterScope({ category: undefined, character: undefined }); };
  const openFromLibrary = (asset: Asset, version: Version, view: View) => ({ ...openVersion(snapshot, asset, version, view), from: href(library).slice(1) });
  return <section className="page library-page">
    <div className="page-heading workbench-page-heading"><div><h1>作品</h1><p>{project.title} · {assets.length} 件</p></div>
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
    {importDialog&&art&&<ImportDialog project={project.id} info={art} assets={assets} close={()=>{
      setImportDialog(false); if (route.query === 'import') location.replace(href(library));
    }} saved={refreshArt} />}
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
    {!!assets.length && <div className="collection-toolbar"><TextField className="inline-search" value={filter} onChange={(value) => {
      setFilter(value); setSelection(new Set()); goPage(0); save('workbench:asset-filter:' + project.id, value);
    }}><Label className="sr-only">筛选作品</Label><Icon name="search" /><Input placeholder="查找作品、动作或版本" /></TextField>
      <label className="sr-only" htmlFor="asset-sort">作品排序</label><select id="asset-sort" className="input" value={sort} onChange={(e) => { setSort(e.target.value); goPage(0); }}>
        <option value="created">导入顺序</option><option value="name">名称</option></select>
      {art&&<><select className="input" aria-label="按类别筛选作品" value={category ?? ''} onChange={e=>filterScope({category:e.target.value||undefined})}>
        <option value="">全部类别</option>{Object.entries(art.categories).map(([id,name])=><option key={id} value={id}>{name}</option>)}</select>
        <select className="input" aria-label="按角色筛选作品" value={character ?? ''} onChange={e=>filterScope({character:e.target.value||undefined})}>
          <option value="">全部角色</option>{art.characters.map(role=><option key={role.id} value={role.id}>{role.name}</option>)}</select>
        {!!art.batches.length&&<select className="input" aria-label="按导入批次筛选作品" value={batchId} onChange={e=>{setBatchId(e.target.value);goPage(0);}}>
          <option value="">所有批次</option>{art.batches.map(item=><option key={item.id} value={item.id}>{new Date(item.created_at).toLocaleString()} · {item.count} 件</option>)}</select>}</>}
      <div className="library-layout-tools"><div className="segmented" aria-label="作品显示方式">
        {(['grid', 'list'] as const).map(mode => <Button key={mode} className="button icon" aria-label={mode === 'grid' ? '网格视图' : '列表视图'}
          data-tip={mode === 'grid' ? '网格视图' : '列表视图'} aria-pressed={layout === mode} onPress={() => { setLayout(mode); save('workbench:asset-layout', mode); }}><Icon name={mode} /></Button>)}
      </div>{single && <Button className="button icon" aria-label={showInspector ? '收起作品详情' : '展开作品详情'} aria-pressed={showInspector}
        onPress={() => setShowInspector(!showInspector)}><Icon name="panel" /></Button>}</div>
    </div>}
    {!!chosen.length && <div className="library-selection"><strong>{chosen.length} 项已选</strong>
      {chosen.length > 1 && <Button className="button secondary" onPress={() => setBatch(!batch)}>批量处理所选</Button>}
      {single && !showInspector && <a className="button secondary" href={href(openFromLibrary(single, preferred(single), 'edit'))}>打开作品</a>}
      <Button className="button subtle" onPress={() => setSelection(new Set())}>取消选择</Button>
    </div>}
    {shown.length > pageSize && <div className="collection-pagination" aria-label="作品分页">
      <Button className="button secondary" isDisabled={currentPage === 0} onPress={() => goPage(currentPage - 1)}>上一页</Button>
      <span role="status">第 {currentPage + 1} / {pages} 页 · {shown.length} 项</span>
      <Button className="button secondary" isDisabled={currentPage + 1 >= pages} onPress={() => goPage(currentPage + 1)}>下一页</Button>
    </div>}
    {batch && chosen.length > 1 && <BatchAssets snapshot={snapshot} assets={chosen} refresh={refresh} />}
    {art&&chosen.length>1&&chosen.length<=128&&<ClassifySelection project={project.id} info={art} assets={chosen} saved={refreshArt} />}
    <div className="library-content" data-inspector={!!single && showInspector}>
    {shown.length ? <div className="library-results" onContextMenu={(event) => {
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
      }}><GridList className="asset-grid" layout={layout === 'list' ? 'stack' : 'grid'} aria-label="项目作品" items={pageItems} dependencies={[menuTarget, art]}
      selectionMode="multiple" selectionBehavior="replace" selectedKeys={new Set(pageItems.filter((a) => selection.has(a.id)).map((a) => a.id))}
      onSelectionChange={(keys) => {
        const visible = new Set(pageItems.map((asset) => asset.id));
        const selected = keys === 'all' ? shown.map((asset) => asset.id) : [...keys].map(String);
        setSelection((before) => new Set([...before].filter((id) => !visible.has(id)).concat(selected)));
      }}
      onAction={(key) => {
        const item = shown.find((a) => a.id === key);
        if (item) navigate(openFromLibrary(item, preferred(item), 'edit'));
      }}>{(asset) => {
      const v = preferred(asset);
      const candidate = pendingCandidate(asset);
      const type = art?.classifications[asset.id]?.category;
      return <GridListItem className="asset-card" key={asset.id} id={asset.id} data-asset-id={asset.id} textValue={asset.name + (asset.slot ? ' ' + asset.slot : '')}>
        <Checkbox slot="selection" aria-label={'选择 ' + asset.name} className="asset-checkbox"><span aria-hidden="true" /></Checkbox>
        <MenuTrigger isOpen={menuTarget === asset.id} onOpenChange={(open) => {
          if (open) { setSelection(new Set([asset.id])); setMenuTarget(asset.id); } else setMenuTarget(null);
        }}>
          <Button className="button icon asset-menu-trigger" aria-label={'作品操作 ' + asset.name}>⋯</Button>
          <Popover className="asset-menu-popover" placement="bottom end"><Menu className="asset-menu" aria-label={'操作 ' + asset.name}
            onAction={(key) => {
              setMenuTarget(null);
              if (key === 'open') navigate(openFromLibrary(asset, v, 'edit'));
              if (key === 'review') navigate(openFromLibrary(asset, candidate ?? v, 'review'));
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
            <MenuItem id="open">打开作品</MenuItem><MenuItem id="review">审阅版本</MenuItem><MenuItem id="rename">重命名</MenuItem>
            <MenuItem id="tags">编辑标签</MenuItem><MenuItem id="trash">移到回收站</MenuItem>
          </Menu></Popover>
        </MenuTrigger>
        <div className="asset-thumb art-thumbnail" data-pixel={v.width <= 128 && v.height <= 128}><img src={v.media_url + '?preview=320'} alt="" loading="lazy" /></div>
        <div className="asset-cap"><strong title={asset.name}>{asset.group_name ?? asset.name}</strong>
          {asset.slot && <span className="slot-label">{asset.slot.replaceAll('/', ' › ')}</span>}
          <div className="asset-meta"><span>{type && type !== 'uncategorized' ? art?.categories[type] : mediaName(v)}</span>
            {candidate ? <span className="asset-status pending">待审</span> : asset.adoption.version_id ? <span className="asset-status ready">已采用</span> : null}</div></div>
      </GridListItem>;
    }}</GridList></div>
      : <div className="empty"><Icon name="library" /><h2>{assets.length ? '没有符合条件的作品' : '这里还没有作品'}</h2>
        <p>{assets.length ? '换一个名称，或清除筛选。' : '导入图片、视频或一组动画帧。'}</p>
        {assets.length > 0 && <Button className="button secondary" onPress={clearFilters}>清除筛选</Button>}</div>}
    {single && showInspector && <LibraryInspector key={single.id} asset={single} snapshot={snapshot} open={openFromLibrary} preview={() => setPreview(single)}>
      {art && <ClassifySelection project={project.id} info={art} assets={[single]} saved={refreshArt} />}
    </LibraryInspector>}
    </div>
    <ModalOverlay className="modal-overlay" isOpen={!!preview} onOpenChange={(open) => { if (!open) setPreview(null); }} isDismissable>
      <Modal className="preview-modal"><Dialog aria-label="作品快速预览">{preview && <>
        <div className="between"><strong>{preview.name}</strong><Button className="button icon" slot="close" aria-label="关闭快速预览"><Icon name="close" /></Button></div>
        <Stage version={preferred(preview)} alt={preview.name} /><a className="button secondary"
          href={href(openFromLibrary(preview, preferred(preview), 'edit'))}>打开作品详情</a>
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

function LibraryInspector({ asset, snapshot, open, preview, children }: {
  asset: Asset; snapshot: Snapshot; open: (asset: Asset, version: Version, view: View) => Route;
  preview: () => void; children: React.ReactNode;
}) {
  const version = preferred(asset);
  const candidate = pendingCandidate(asset);
  const source = snapshot.work.find(work => work.id === version.work_id);
  const deliveryCount = snapshot.deliveries.filter(delivery => asset.versions.some(item => item.id === delivery.version_id)).length;
  return <aside className="library-inspector" aria-label="所选作品详情">
    <div className="section-title"><h2>作品详情</h2><span>{asset.versions.length} 个版本</span></div>
    <button type="button" className="inspector-preview art-thumbnail" data-pixel={version.width <= 128 && version.height <= 128} aria-label="快速预览" onClick={preview}>
      <img src={version.media_url + '?preview=480'} alt="" /><span><Icon name="library" />预览</span></button>
    <h3 title={asset.name}>{asset.group_name ?? asset.name}</h3>
    <p className="muted">{mediaName(version)} · {version.width} × {version.height} px</p>
    <div className="actions inspector-actions"><a className="button secondary" href={href(open(asset, version, 'edit'))}>打开作品</a>
      <a className="button primary" href={href(open(asset, candidate ?? version, 'review'))}>审阅</a></div>
    <dl className="inspector-facts"><div><dt>当前显示</dt><dd>{versionLabel(asset, version)}{asset.adoption.version_id === version.id && ' · 已采用'}</dd></div>
      <div><dt>制作来源</dt><dd>{source ? source.method_name ?? source.method : version.parent_id ? '导入候选' : '导入素材'}</dd></div>
      {deliveryCount > 0 && <div><dt>交付</dt><dd><a href={href({project:snapshot.project.id,view:'delivery'})}>{deliveryCount} 个交付包</a></dd></div>}
    </dl>
    {candidate && <a className="inspector-candidate" href={href(open(asset, candidate, 'review'))}>
      <span className="asset-status pending">待审</span><span>{candidate.title ?? versionLabel(asset, candidate)}</span><Icon name="arrow" /></a>}
    {!!asset.tags?.length && <div className="asset-tags">{asset.tags.map(tag => <span className="badge" key={tag}>{tag}</span>)}</div>}
    {children}
  </aside>;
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

function Editor({ snapshot, asset, version, refresh, from }: VersionProps & { from?: string }) {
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
      <VersionLinks snapshot={snapshot} asset={asset} version={version} view="edit" from={from} />
      <a className="button secondary wide" href={href({ ...openVersion(snapshot, asset, version, 'review'), from })}>打开审阅</a>
      <a className="button secondary wide" href={href({ project: snapshot.project.id, view: 'work', query: 'local.resize@1', version: version.id })}>选择其它制作方法</a>
      <ExternalEdit snapshot={snapshot} asset={asset} version={version} refresh={refresh} />
      <EditorFeedback snapshot={snapshot} asset={asset} version={version} rect={rect} />
    </aside>
  </section>;
}

function Stage({ version, alt, overlay }: { version: Version; alt: string; overlay?: CSSProperties }) {
  return <MediaStage key={version.id} version={version} alt={alt} overlay={overlay} />;
}

function VersionLinks({ snapshot, asset, version, view, from }: { snapshot: Snapshot; asset: Asset; version: Version; view: View; from?: string }) {
  return <div className={'versions' + (view === 'review' ? ' review-versions' : '')}>
    <h2>版本</h2>
    {asset.versions.map((v) => <a key={v.id} className={v.id === version.id ? 'version selected' : 'version'}
      href={href({ ...openVersion(snapshot, asset, v, view), from })} aria-current={v.id === version.id ? 'true' : undefined}>
      {view === 'review' && <span className="version-preview art-thumbnail"><img src={v.media_url + '?preview=96'} alt="" loading="lazy" /></span>}
      <span className="version-row-label">{view === 'review' && v.id === version.id ? <h3>{versionLabel(asset, v)}</h3> : <strong>{versionLabel(asset, v)}</strong>}
        {view === 'review' && v.title && <small title={v.title}>{v.title}</small>}</span>
      {asset.adoption.version_id === v.id ? <span className="asset-status ready">已采用</span> : <span className="version-dimensions muted">{v.width} × {v.height}</span>}
    </a>)}
  </div>;
}

function Review({ snapshot, asset, version, refresh, from }: VersionProps & { from?: string }) {
  const comparisonKey = 'workbench:comparison:' + snapshot.cursor.store_epoch + ':' + version.id;
  const [baseline, setBaseline] = useState(() => stored(comparisonKey) ?? (asset.adoption.version_id !== version.id
    ? asset.adoption.version_id ?? version.parent_id ?? '' : version.parent_id ?? ''));
  const source = asset.versions.find((v) => v.id === baseline);
  const action = useAction();
  const [download, setDownload] = useState<string | null>(null);
  const [undo, setUndo] = useState<{ version: string; expected: number } | null>(null);
  const [side, setSide] = useState<'source' | 'candidate'>('candidate');
  const [showInspector, setShowInspector] = useState(true);
  const [noteSelection,setNoteSelection]=useState<AnnotationLocation>();
  const [locate,setLocate]=useState<AnnotationLocation>();
  const adopted = asset.adoption.version_id === version.id;
  const adoptedVersion = asset.versions.find((v) => v.id === asset.adoption.version_id);
  const panes = source ? [source, version] : [version];
  const differentVersions = asset.versions.filter(v => v.id !== version.id);
  const pending = pendingCandidate(asset)?.id === version.id;
  const useBaseline = (id: string) => {
    setBaseline(id); save(comparisonKey, id);
  };
  return <section className="review-workspace" aria-label="审阅" data-sequence={panes.some(v => mediaName(v) === '动画序列') || undefined}>
    <header className="review-heading workbench-page-heading"><div><h1>{asset.group_name ?? asset.name}</h1>
      <p>{asset.slot ? `${asset.slot.replaceAll('/', ' › ')} · ` : ''}{mediaName(version)} · {version.width} × {version.height} px</p></div>
      <div className="actions"><Button className="button secondary" aria-pressed={!showInspector} onPress={() => setShowInspector(!showInspector)}>
        <Icon name="panel" />{showInspector ? '专注审阅' : '显示版本栏'}</Button></div>
    </header>
    <div className="review-layout" data-inspector={showInspector}>
    <ComparisonSettings scope={asset.id} comparable={!!source} playable={!!source && panes.every(v => mediaName(v) === '动画序列')} controls={<>
      {!!differentVersions.length && <><Button className="button subtle compare-toggle" aria-pressed={!!source} onPress={() => useBaseline(source ? '' : differentVersions.at(-1)!.id)}>
        <Icon name="compare" />并排对比</Button>
      <label className="review-baseline"><span>比较基准</span><select className="input" value={source?.id ?? ''} onChange={e => useBaseline(e.target.value)}>
        <option value="">不对比</option>{differentVersions.map(v => <option key={v.id} value={v.id}>{versionLabel(asset, v)} · {v.width} × {v.height}</option>)}
      </select></label></>}
    </>}><div className={source ? 'comparison dual' : 'comparison'} data-side={side}>
      {source && <div className="compact-tabs" aria-label="切换审阅画面">
        <Button className="button secondary" aria-pressed={side === 'source'}
          onPress={() => setSide('source')}>{versionLabel(asset, source)}</Button>
        <Button className="button secondary" aria-pressed={side === 'candidate'}
          onPress={() => setSide('candidate')}>{versionLabel(asset, version)}</Button>
      </div>}
      {panes.map((v) => <div className="canvas-area" key={v.id} data-pane={v.id === version.id ? 'candidate' : 'source'}>
        <div className="review-pane-title"><div>{source && <span className="pane-letter">{v.id === version.id ? 'B' : 'A'}</span>}
          <strong title={v.title}>{v.title ?? versionLabel(asset, v)}</strong></div>
          {asset.adoption.version_id === v.id ? <span className="asset-status ready">已采用</span>
            : pending && v.id === version.id ? <span className="asset-status pending">待审</span> : null}</div>
        <MediaStage version={v} alt={versionLabel(asset, v) + ' · ' + asset.name} locate={v.id===version.id?locate:undefined} review
          fitBounds={source ? { width: Math.max(source.width, version.width), height: Math.max(source.height, version.height) } : undefined}
          onSelection={v.id===version.id?rect=>{setShowInspector(true);setNoteSelection({kind:'region',...rect});}:undefined}
          onFrameSpan={v.id===version.id?(first,last,clip)=>{setShowInspector(true);setNoteSelection({kind:'frames',clip_id:clip??null,first,last});}:undefined} />
      </div>)}
    </div></ComparisonSettings>
    <aside className="review-inspector" aria-label="版本审阅" hidden={!showInspector}>
      <VersionLinks snapshot={snapshot} version={version} asset={asset} view="review" from={from} />
      <div className="review-adoption"><span className="muted">当前采用</span><strong>{adoptedVersion ? versionLabel(asset, adoptedVersion) : '尚未采用'}</strong></div>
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
      <div className="review-related"><a className="button secondary" href={href({project:snapshot.project.id,view:'reference',version:version.id})}>添加参考用途</a>
        <a className="button secondary" href={href({ ...openVersion(snapshot, asset, version, 'edit'), from })}>继续精修此版本</a></div>
      <VersionDetails version={version} />
    </aside>
    </div>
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
