import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import type { FormEvent } from 'react';
import { request, write } from './api';
import type { Asset, Snapshot } from './api';
import { href } from './navigation';
import { Alert, Icon, useAction } from './ui';
import { Composition } from './composition';
import { WorkbenchButton } from './components/button';
import { mediaName, pendingCandidate, preferred } from './artwork';

export type ArtInfo = {
  spec: { rev: number; text: string };
  settings: { fps: number; export_note: string; preferred_methods: string[] };
  location: { host: string | null; game_root: string | null };
  hosts: { id: string; name: string; installed: boolean }[];
  categories: Record<string, string>;
  characters: { id: string; name: string }[];
  classifications: Record<string, { category: string; character_id: string | null }>;
  items: Material[];
  batches: { id: string; created_at: string; count: number; items: { asset_id: string; version_id: string; paths: string[] }[] }[];
  setting_impacts: {setting_version_id:string; setting_name:string; affected_version_id:string;
    asset_id:string; asset_name:string; decision:'keep'|'check'|null}[];
};

type Material = {
  id: string; title: string; category: string; character_id: string | null; asset_id: string | null;
  adopted_version_id: string | null; candidate_version_id: string | null; in_game_version_id: string | null;
  exported_version_id: string | null;
};

export function useProjectArt(project: string) {
  return useQuery({ queryKey: ['project-art', project], queryFn: ({ signal }) => request<ArtInfo>(`/projects/${project}/art`, { signal }) });
}

export function ProjectArt({ snapshot, sampleVersion }: { snapshot: Snapshot; sampleVersion?: string }) {
  const project = snapshot.project.id;
  const info = useProjectArt(project);
  const [character, setCharacter] = useState('');
  const [role, setRole] = useState('');
  const [adding, setAdding] = useState(false);
  const [title, setTitle] = useState('');
  const [category, setCategory] = useState('uncategorized');
  const [editing, setEditing] = useState<string | null>(null);
  const client = useQueryClient();
  const action = useAction();
  const post = (path: string, body: object, after?: () => void) => action.run(async () => {
    await write(`/projects/${project}/${path}`, body);
    await client.invalidateQueries({ queryKey: ['project-art', project] });
    after?.();
  });
  const data = info.data;
  if (!data) return <section className="page"><h1>{snapshot.project.title}</h1>
    {info.isError ? <Alert value={String(info.error.message)} /> : <p role="status">正在读取项目概况…</p>}
  </section>;
  const host = data.hosts.find(item => item.id === data.location.host);
  const active = snapshot.work.filter(item => ['queued', 'running', 'waiting_approval', 'needs_review'].includes(item.state)).length;
  return <section className="page project-art">
    <header className="page-heading workbench-page-heading"><div><h1>{snapshot.project.title}</h1>
      <p>{snapshot.project.kind === 'experiment' ? '试验项目' : '项目概况'}{host ? ` · ${host.name}` : ''}</p></div>
      <div className="actions">{sampleVersion && snapshot.assets.some(asset => asset.versions.some(version => version.id === sampleVersion)) &&
        <a className="button secondary" href={href({project, view: 'work', query: 'sequence.sheet@1', version: sampleVersion})}><Icon name="film" />拆分样例精灵表</a>}
        <a className="button secondary" href={href({project, view: 'library', query: 'import'})}><Icon name="upload" />导入素材</a>
        <WorkbenchButton type="button" disabled={adding} onClick={() => setAdding(true)}><Icon name="plus" />添加待做素材</WorkbenchButton></div>
    </header>
    <ProjectOverview snapshot={snapshot} active={active} />
    <Alert value={action.error} />
    <div className="project-art-layout">
      <div>
        <section className="art-panel" aria-label="素材清单">
          <div className="section-title"><h2>素材清单</h2><span>{data.items.length} 项</span></div>
          {adding && <form className="art-form-row" onSubmit={(e: FormEvent) => {
            e.preventDefault(); void post('materials', { title, category, character_id: role || null }, () => {
              setTitle(''); setAdding(false);
            });
          }}>
            <input className="input" aria-label="素材名称" placeholder="例如 苔铃 · 攻击" value={title} onChange={e => setTitle(e.target.value)} required />
            <select className="input" aria-label="类别" value={category} onChange={e => setCategory(e.target.value)}>
              {Object.entries(data.categories).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
            </select>
            <select className="input" aria-label="所属角色" value={role} onChange={e => setRole(e.target.value)}>
              <option value="">无角色</option>{data.characters.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
            <button className="button primary" type="submit" disabled={action.busy}>保存</button>
            <button className="button subtle" type="button" onClick={() => setAdding(false)}>取消</button>
          </form>}
          {!data.items.length && !adding && <p className="muted art-empty">先列出要做的素材。已有作品可直接关联。</p>}
          {data.items.map(item => {
            const asset = snapshot.assets.find(a => a.id === item.asset_id);
            return <div className="material-row" key={item.id}>
              <div><strong>{item.title}</strong><p className="muted">{data.categories[item.category]}{item.character_id && ` · ${data.characters.find(c => c.id === item.character_id)?.name ?? ''}`}</p></div>
              <div className="material-links">
                {item.in_game_version_id && <VersionLink project={project} asset={asset} id={item.in_game_version_id} label="游戏在用" />}
                {item.exported_version_id && item.exported_version_id !== item.in_game_version_id && <VersionLink project={project} asset={asset} id={item.exported_version_id} label="已导出" />}
                {item.adopted_version_id && item.adopted_version_id !== item.in_game_version_id && item.adopted_version_id !== item.exported_version_id
                  && <VersionLink project={project} asset={asset} id={item.adopted_version_id} label="已采用" />}
                {item.candidate_version_id && <VersionLink project={project} asset={asset} id={item.candidate_version_id} label="待审" />}
                {!asset && <a className="button subtle" href={href({project, view: 'pipeline', query: item.title})}>找工作流</a>}
              </div>
              <button className="button secondary" onClick={() => setEditing(editing === item.id ? null : item.id)}>{asset ? '调整关联' : '关联作品'}</button>
              {editing === item.id && <MaterialAssociation key={item.id} item={item} assets={snapshot.assets}
                save={(body) => post(`materials/${item.id}`, body, () => setEditing(null))} busy={action.busy} />}
            </div>;
          })}
        </section>
        {!!data.setting_impacts.length&&<details className="art-panel art-details" open>
          <summary>角色设定改版 · {data.setting_impacts.filter(item=>!item.decision||item.decision==='check').length} 件待核对</summary>
          {data.setting_impacts.map(item=><div className="material-row" key={`${item.setting_version_id}:${item.affected_version_id}`}>
            <a href={href({project,view:'review',asset:item.asset_id,version:item.affected_version_id})}>{item.asset_name}</a>
            <p className="muted">引用过旧版「{item.setting_name}」{item.decision==='keep'?' · 可沿用':item.decision==='check'?' · 待检查':''}</p>
            <select className="input" aria-label={`处理 ${item.asset_name}`} value={item.decision??''} disabled={action.busy} onChange={e=>void post('setting-impact',{
              setting_version_id:item.setting_version_id,affected_version_id:item.affected_version_id,decision:e.target.value})}>
              <option value="" disabled>选择处理方式</option><option value="keep">可以沿用</option><option value="check">加入待检查</option>
            </select>
          </div>)}
        </details>}
        <details className="art-panel art-details">
          <summary>项目约定</summary><ProjectPreferences key={project + ':' + data.spec.rev} project={project} info={data} title={snapshot.project.title} />
        </details>
        <Composition project={project} assets={snapshot.assets} />
      </div>
      <aside className="project-art-inspector">
        <section className="art-panel" aria-label="角色">
          <div className="section-title"><h2>角色</h2></div>
          {data.characters.map(item => <a className="character-link" key={item.id} href={href({project, view: 'library', query: item.id})}>
            <span className="character-avatar">{Array.from(item.name)[0]}</span><strong>{item.name}</strong>
            <span className="muted">{Object.values(data.classifications).filter(c => c.character_id === item.id).length} 件</span>
          </a>)}
          <form onSubmit={e => { e.preventDefault(); void post('characters', { name: character }, () => setCharacter('')); }} className="art-form-row">
            <input className="input" aria-label="角色名称" value={character} onChange={e => setCharacter(e.target.value)} placeholder="角色名称" required />
            <button className="button secondary" type="submit" disabled={action.busy || !character.trim()}>添加角色</button>
          </form>
        </section>
        <section className="art-panel"><div className="section-title"><h2>工程与宿主</h2></div>
          <ProjectLocation key={`${project}:${data.location.host}:${data.location.game_root}`} project={project} info={data} />
        </section>
        {!!data.settings.preferred_methods.length && <section className="art-panel"><div className="section-title"><h2>常用工作流</h2></div>
          {data.settings.preferred_methods.map(method => <a className="button subtle" key={method} href={href({project, view: 'pipeline', query: method})}>{method}</a>)}
        </section>}
      </aside>
    </div>
  </section>;
}

function ProjectOverview({ snapshot, active }: { snapshot: Snapshot; active: number }) {
  const project = snapshot.project.id;
  const artwork = snapshot.assets.slice(-3).reverse();
  const review = snapshot.assets.flatMap(asset => {
    const version = pendingCandidate(asset);
    return version ? [{ asset, version }] : [];
  });
  const from = href({ project, view: 'home' }).slice(1);
  const stats = [
    { label: '作品', count: snapshot.assets.length, view: 'library', icon: 'library' },
    { label: '进行中的制作', count: active, view: 'work', icon: 'work' },
    { label: '交付记录', count: snapshot.deliveries.length, view: 'delivery', icon: 'delivery' },
  ] as const;
  return <div className="project-overview">
    <div className="project-stats">{stats.map(({ label, count, view, icon }) => <a key={view} href={href({ project, view })}>
      <span className="project-stat-icon"><Icon name={icon} /></span><div><small>{label}</small><strong>{count}</strong></div><Icon name="chevron" />
    </a>)}</div>
    <div className="project-overview-content">
      <section className="project-recent" aria-label="最近作品">
        <div className="section-title"><h2>最近作品</h2><a className="text-action" href={href({ project, view: 'library' })}>查看作品库 <Icon name="arrow" /></a></div>
        {artwork.length ? <div className="recent-art-grid">{artwork.map(asset => {
          const version = preferred(asset);
          return <a className="recent-art" key={asset.id} href={href({ project, view: 'review', asset: asset.id, version: version.id, from })}>
            <div className="art-thumbnail"><img src={version.media_url + '?preview=320'} alt="" /></div>
            <strong title={asset.name}>{asset.group_name ?? asset.name}</strong><small>{mediaName(version)}</small>
          </a>;
        })}</div> : <div className="project-start-art"><Icon name="library" /><div><strong>从第一件素材开始</strong>
          <p className="muted">导入图片、视频或一组动画帧。</p></div>
          <a className="button secondary" href={href({ project, view: 'library', query: 'import' })}>打开导入</a></div>}
      </section>
      <section className="project-next" aria-label="待审候选">
        <div className="section-title"><h2>待审候选</h2><span>{review.length} 件</span></div>
        {review.length ? review.slice(0, 3).map(({ asset, version }) => <a className="candidate-row" key={asset.id}
          href={href({ project, view: 'review', asset: asset.id, version: version.id, from })}>
          <span className="art-thumbnail"><img src={version.media_url + '?preview=96'} alt="" /></span>
          <div><strong title={asset.name}>{asset.group_name ?? asset.name}</strong><small>{version.title ?? mediaName(version)}</small></div><Icon name="chevron" />
        </a>) : <p className="muted project-next-empty"><Icon name="check" /> 当前没有待审候选</p>}
        <a className="text-action" href={href({ project, view: 'continuation' })}>继续工作 <Icon name="arrow" /></a>
      </section>
    </div>
  </div>;
}

function VersionLink({ project, asset, id, label }: { project: string; asset?: Asset; id: string; label: string }) {
  const index = asset?.versions.findIndex(v => v.id === id) ?? -1;
  return index >= 0 ? <a className="version-chip" href={href({project, view: 'review', asset: asset!.id, version: id, from: href({project, view: 'home'}).slice(1)})}>{label}第 {index + 1} 版</a> : null;
}

function MaterialAssociation({ item, assets, save, busy }: { item: Material; assets: Asset[]; save: (body: object) => Promise<void>; busy: boolean }) {
  const [asset, setAsset] = useState(item.asset_id ?? '');
  const [inGame, setInGame] = useState(item.in_game_version_id ?? '');
  return <form className="art-form-row material-editor" onSubmit={e => { e.preventDefault(); void save({asset_id: asset || null, in_game_version_id: inGame || null}); }}>
    <select className="input" aria-label="关联作品" value={asset} onChange={e => { setAsset(e.target.value); setInGame(''); }}>
      <option value="">尚未关联</option>{assets.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
    </select>
    <select className="input" aria-label="确认游戏中使用的版本" value={inGame} onChange={e => setInGame(e.target.value)} disabled={!asset}>
      <option value="">游戏在用版未确认</option>{assets.find(a => a.id === asset)?.versions.map((v, index) => <option key={v.id} value={v.id}>确认游戏在用第 {index + 1} 版</option>)}
    </select>
    <button type="submit" className="button primary" disabled={busy}>保存关联</button>
  </form>;
}

function ProjectPreferences({ project, info, title }: {project: string; info: ArtInfo; title:string}) {
  const [fps, setFps] = useState(info.settings.fps);
  const [note, setNote] = useState(info.settings.export_note);
  const [style, setStyle] = useState(info.spec.text);
  const [name,setName] = useState(title);
  const [saved, setSaved] = useState('');
  const client = useQueryClient();
  const action = useAction();
  return <div className="stacked-form">
    <label>项目名称<input className="input" value={name} maxLength={80} onChange={event=>setName(event.target.value)} /></label>
    <label>默认帧率<input className="input" type="number" value={fps} min={1} max={60} onChange={e => setFps(Number(e.target.value))} /></label>
    <label>导出约定<textarea className="input" value={note} onChange={e => setNote(e.target.value)} /></label>
    <label>DESIGN.md {info.spec.rev ? `· 第 ${info.spec.rev} 版` : ''}<textarea className="input" rows={5} value={style} onChange={e => setStyle(e.target.value)} /></label>
    <Alert value={action.error} />{saved && <p role="status">{saved}</p>}
    <div className="actions">
      <button className="button secondary" disabled={action.busy} onClick={() => void action.run(async () => {
        if(name.trim() && name.trim()!==title) {
          await write(`/projects/${project}/title`,{title:name,expected_title:title});
          await Promise.all([client.invalidateQueries({queryKey:['projects']}),client.invalidateQueries({queryKey:['workbench',project]})]);
        }
        await write(`/projects/${project}/art-settings`, { fps, export_note: note, preferred_methods: info.settings.preferred_methods });
        await client.invalidateQueries({queryKey:['project-art',project]}); setSaved('项目约定已保存');
      })}>保存项目约定</button>
      <button className="button primary" disabled={action.busy || !style.trim() || style === info.spec.text} onClick={() => void action.run(async () => {
        await write(`/projects/${project}/spec`, { text: style, expected_rev: info.spec.rev });
        await client.invalidateQueries({queryKey:['project-art',project]});
      })}>发布当前风格</button>
    </div>
  </div>;
}

function ProjectLocation({ project, info }: {project: string; info: ArtInfo}) {
  const [directory, setDirectory] = useState(info.location.game_root ?? '');
  const [host, setHost] = useState(info.location.host ?? '');
  const client = useQueryClient();
  const action = useAction();
  return <form className="stacked-form" onSubmit={e => { e.preventDefault(); void action.run(async () => {
    await write(`/projects/${project}/location`, { game_root: directory.trim() || null, host: host || null });
    await client.invalidateQueries({queryKey:['project-art',project]});
  }); }}>
    <label>游戏工程目录<input className="input" value={directory} onChange={e => setDirectory(e.target.value)} placeholder="D:\Projects\我的游戏" /></label>
    <label>当前宿主<select className="input" value={host} onChange={e => setHost(e.target.value)}>
      <option value="">未绑定</option>{info.hosts.map(item => <option key={item.id} value={item.id}>{item.name}{item.installed ? '' : ' · 未检测到命令'}</option>)}
    </select></label>
    <Alert value={action.error} />
    <button className="button secondary" type="submit" disabled={action.busy}>保存绑定</button>
  </form>;
}
