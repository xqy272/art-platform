import { useEffect, useRef, useState } from 'react';
import { Button, Dialog, Input, Label, Modal, ModalOverlay, TextField } from 'react-aria-components';
import { api, write } from './api';
import type { Project } from './api';
import { href } from './navigation';
import { Alert, Icon, useAction } from './ui';

function ProjectForm({ onOpen, cancel }: { onOpen: (id: string) => Promise<void>; cancel?: () => void }) {
  const [title, setTitle] = useState('');
  const action = useAction();
  return <form className="project-create-form" onSubmit={event => {
    event.preventDefault();
    if (title.trim()) void action.run(async () => onOpen((await api.project(title)).id));
  }}>
    <TextField value={title} onChange={setTitle} isRequired>
      <Label className="field-label">项目名称</Label>
      <Input className="input" autoFocus={!!cancel} maxLength={80} placeholder="例如：森林提灯" />
    </TextField>
    <Alert value={action.error} />
    <div className="actions">
      <Button type="submit" className="button primary" isDisabled={!title.trim() || action.busy}><Icon name="plus" />创建项目</Button>
      {cancel && <Button className="button secondary" onPress={cancel}>取消</Button>}
    </div>
  </form>;
}

function SampleCard({ compact, onOpen, locate }: { compact: boolean; onOpen: (id: string, source?: string) => Promise<void>; locate: boolean }) {
  const action = useAction();
  const entry = useRef<HTMLElement>(null);
  useEffect(() => { if (locate) entry.current?.scrollIntoView({ block: 'nearest' }); }, [locate]);
  return <article className={'sample-card' + (compact ? ' sample-compact' : '')} ref={entry}>
    <div className="sample-art"><img src="/assets/moss-signal.webp" alt="Moss Signal 的像素场景，提灯角色站在苔沼栈道上" /></div>
    <div className="sample-copy">
      <div><span className="sample-tag"><Icon name="film" />离线练习</span><h2>Moss Signal</h2>
        <p>用一组像素美术练习浏览作品、拆分精灵表和逐帧审阅。</p></div>
      <Button className="button sample-open" isDisabled={action.busy} onPress={() => void action.run(async () => {
        const result = await write<{ project_id: string; version_id: string }>('/open-sample', {});
        await onOpen(result.project_id, result.version_id);
      })}>{action.busy ? '正在准备…' : '打开离线样例'}<Icon name="arrow" /></Button>
      <Alert value={action.error} />
    </div>
  </article>;
}

function ProjectCard({ project }: { project: Project }) {
  const [coverFailed, setCoverFailed] = useState(false);
  const title = project.title;
  const kind = project.archived ? '已归档' : project.kind === 'experiment' ? '试验项目' : '美术项目';
  return <a className="directory-card" href={href({ project: project.id, view: 'home' })}>
    <div className="directory-cover" data-empty={!project.cover_url || coverFailed}>
      {project.cover_url && !coverFailed ? <img alt="" loading="lazy" src={project.cover_url} onError={() => setCoverFailed(true)} />
        : <Icon name={project.archived ? 'archive' : 'folder'} />}
    </div>
    <div className="directory-card-caption"><div><strong title={title}>{title}</strong>
      <small>{kind}{project.asset_count !== undefined && ` · ${project.asset_count} 件作品`}</small></div><Icon name="arrow" /></div>
  </a>;
}

function ProjectImport({ close, onOpen }: { close: () => void; onOpen: (id: string) => Promise<void> }) {
  const [incoming, setIncoming] = useState<{ package_id: string; preview: Record<string, unknown> } | null>(null);
  const [fileName, setFileName] = useState('');
  const action = useAction();
  const info = incoming?.preview;
  const project = info?.project as { title?: string } | undefined;
  return <ModalOverlay className="modal-overlay" isDismissable isOpen onOpenChange={open => { if (!open) close(); }}>
    <Modal className="metadata-modal project-dialog"><Dialog aria-label="导入项目包">
      <div className="between"><h2>导入项目包</h2><Button className="button icon" slot="close" aria-label="关闭导入"><Icon name="close" /></Button></div>
      <label className="project-file-label">选择工作台项目包<input type="file" accept=".zip" disabled={action.busy} onChange={event => {
        const file = event.target.files?.[0];
        if (file) void action.run(async () => { setIncoming(null); setFileName(file.name); setIncoming(await api.package(file)); });
      }} /></label>
      {info && <div className="package-project-preview"><Icon name="folder" /><div><strong>{project?.title ?? fileName}</strong>
        <p className="muted">{info.kind === 'art-project' ? `${Number(info.files) || 0} 个文件` : '请选择由工作台导出的 ZIP 项目包。'}</p></div></div>}
      <Alert value={action.error} />
      <div className="actions"><Button className="button primary" isDisabled={info?.kind !== 'art-project' || action.busy} onPress={() => void action.run(async () => {
        if (!incoming) return;
        const result = await write<{ project_id: string }>('/maintenance/import-project', { package_id: incoming.package_id });
        await onOpen(result.project_id);
      })}>确认导入项目</Button><Button className="button secondary" slot="close">取消</Button></div>
    </Dialog></Modal>
  </ModalOverlay>;
}

export function ProjectsPage({ projects, creating, create, cancel, refresh, query, onOpen }: {
  projects: Project[]; creating: boolean; create: () => void; cancel: () => void; refresh: () => Promise<unknown>;
  query?: string; onOpen: (id: string, source?: string) => void;
}) {
  const [filter, setFilter] = useState('');
  const [archived, setArchived] = useState(false);
  const [importing, setImporting] = useState(query === 'import');
  const search = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (query === 'import') setImporting(true);
    if (query === 'search') search.current?.focus();
  }, [query]);
  const closeImport = () => {
    setImporting(false);
    if (query === 'import') location.replace(href({ view: 'projects' }));
  };
  const openProject = async (id: string, source?: string) => { await refresh(); onOpen(id, source); };
  const activeCount = projects.filter(project => !project.archived).length;
  const shown = projects.filter(project => !!project.archived === archived && project.title.toLocaleLowerCase().includes(filter.trim().toLocaleLowerCase()));
  return <section className="page projects-page">
    <header className="page-heading workbench-page-heading"><div><h1>项目</h1>
      <p>{projects.length ? `${activeCount} 个活跃项目` : '从自己的素材开始，或打开样例体验工作台。'}</p></div>
      <div className="actions"><Button className="button secondary" onPress={() => setImporting(true)}><Icon name="upload" />导入项目包</Button>
        {!!projects.length && <Button className="button primary" onPress={create}><Icon name="plus" />新建项目</Button>}</div>
    </header>
    {projects.length ? <>
      <div className="directory-tools">
        <div className="segmented" aria-label="项目状态">
          <Button className="button subtle" aria-pressed={!archived} onPress={() => setArchived(false)}>活跃项目</Button>
          <Button className="button subtle" aria-pressed={archived} onPress={() => setArchived(true)}>已归档</Button>
        </div>
        <label className="inline-search"><Icon name="search" /><input ref={search} aria-label="搜索项目" placeholder="搜索项目" value={filter} onChange={event => setFilter(event.target.value)} /></label>
      </div>
      {shown.length ? <div className="directory-grid">{shown.map(project => <ProjectCard key={project.id + ':' + project.cover_url} project={project} />)}</div>
        : <div className="directory-empty"><Icon name={archived ? 'archive' : 'folder'} /><p>{filter ? '没有匹配的项目' : archived ? '没有归档项目' : '没有活跃项目'}</p></div>}
      <SampleCard compact onOpen={openProject} locate={query === 'sample'} />
    </> : <div className="first-workspace">
      <SampleCard compact={false} onOpen={openProject} locate={query === 'sample'} />
      <article className="first-create"><div className="first-create-icon"><Icon name="folder" /></div><h2>新建项目</h2>
        <p>在项目中归集原图、候选与交付版本。</p><ProjectForm onOpen={openProject} /></article>
    </div>}
    {creating && !!projects.length && <ModalOverlay className="modal-overlay" isOpen isDismissable onOpenChange={open => { if (!open) cancel(); }}>
      <Modal className="metadata-modal project-dialog"><Dialog aria-label="新建项目">
        <div className="between"><h2>新建项目</h2><Button className="button icon" slot="close" aria-label="关闭新建项目"><Icon name="close" /></Button></div>
        <ProjectForm onOpen={openProject} cancel={cancel} />
      </Dialog></Modal>
    </ModalOverlay>}
    {importing && <ProjectImport close={closeImport} onOpen={openProject} />}
  </section>;
}
