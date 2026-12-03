import { Button, Menu, MenuItem, MenuTrigger, Popover } from 'react-aria-components';
import type { Asset, Project, Snapshot } from './api';
import { href, navigate } from './navigation';
import type { Route, View } from './navigation';
import { useProjectArt } from './project-art';
import { Icon } from './ui';
import type { IconName } from './ui';

const modules = [
  { view: 'projects', icon: 'folder', title: '项目' },
  { view: 'chat', icon: 'chat', title: '对话' },
  { view: 'library', icon: 'library', title: '作品' },
  { view: 'reference', icon: 'reference', title: '参考' },
  { view: 'pipeline', icon: 'branch', title: '美术管线' },
  { view: 'work', icon: 'work', title: '制作' },
  { view: 'settings', icon: 'settings', title: '设置与维护' },
] as const satisfies readonly { view: View; icon: IconName; title: string }[];

const viewNames: Record<View, string> = {
  projects: '项目', home: '概况', continuation: '继续工作', pipeline: '美术管线', chat: '对话',
  library: '作品', reference: '参考', work: '制作', settings: '设置与维护', delivery: '交付记录',
  edit: '精修', review: '审阅', search: '查找',
};

export function ModuleRail({ route, onBrowse }: { route: Route; onBrowse: () => void }) {
  return <nav className="module-rail" aria-label="工作区">
    {modules.filter(({view}) => view === 'projects' || route.project).map(({ view, icon, title }) => {
      const active = view === route.view || (view === 'projects' && ['home', 'continuation'].includes(route.view))
        || (view === 'library' && ['review', 'edit'].includes(route.view)) || (view === 'work' && route.view === 'delivery');
      return <a key={view} aria-label={title} data-tip={title} aria-current={active ? 'page' : undefined}
        className={view === 'settings' ? 'module-settings' : undefined} onClick={onBrowse}
        href={href(view === 'projects' ? { view } : {
          project: route.project, view, from: view === 'settings' ? (route.view === 'settings' ? route.from : href(route).slice(1)) : undefined,
        })}><Icon name={icon} /></a>;
    })}
  </nav>;
}

type MenuCommand = { title: string; icon: IconName; run: () => void };

export function ApplicationMenu({ route, dark, online, toggleTheme, create, browse, toggleSidebar, canToggleSidebar }: {
  route: Route; dark: boolean; online: boolean | undefined; toggleTheme: () => void;
  create: () => void; browse: (route: Route) => void; toggleSidebar: () => void; canToggleSidebar: boolean;
}) {
  const project = route.project;
  const menus: Record<string, MenuCommand[]> = {
    文件: [
      { title: '新建项目', icon: 'plus', run: create },
      { title: '导入项目包', icon: 'upload', run: () => browse({ view: 'projects', query: 'import' }) },
      ...(project ? [{ title: '导入素材', icon: 'library' as const, run: () => browse({ project, view: 'library', query: 'import' }) }] : []),
    ],
    编辑: [
      { title: project ? '查找当前项目' : '查找项目', icon: 'search', run: () => browse(project ? { project, view: 'search' } : { view: 'projects', query: 'search' }) },
      ...(project && route.asset && route.version ? [{ title: '打开版本精修', icon: 'edit' as const, run: () => browse({ ...route, view: 'edit' }) }] : []),
    ],
    视图: [
      { title: dark ? '浅色主题' : '深色主题', icon: 'half', run: toggleTheme },
      ...(canToggleSidebar ? [{ title: '显示或收起侧栏', icon: 'left-panel' as const, run: toggleSidebar }] : []),
      { title: '所有项目', icon: 'folder', run: () => browse({ view: 'projects' }) },
    ],
    帮助: [
      { title: '离线练习', icon: 'film', run: () => browse({ view: 'projects', query: 'sample' }) },
      ...(project ? [{ title: '工具环境', icon: 'settings' as const, run: () => browse({ project, view: 'settings', query: 'tools', from: href(route).slice(1) }) }] : []),
    ],
  };
  return <header className="app-menu-bar">
    <a className="app-brand" href={href({ view: 'projects' })} onClick={() => browse({ view: 'projects' })}>
      <span className="mark"><Icon name="brand" /></span><strong>美术工作台</strong>
    </a>
    <nav aria-label="应用菜单" className="app-menus">
      {Object.entries(menus).map(([name, commands]) => <MenuTrigger key={name}>
        <Button className="button subtle app-menu-button">{name}</Button>
        <Popover className="asset-menu-popover workbench-menu" placement="bottom start">
          <Menu className="asset-menu" aria-label={name}>{commands.map(({ title, icon, run }) =>
            <MenuItem key={title} onAction={run}><Icon name={icon} />{title}</MenuItem>)}</Menu>
        </Popover>
      </MenuTrigger>)}
    </nav>
    <span className="service-state" data-online={online === true}><span />{online === undefined ? '正在连接' : online ? '本地工作区' : '本地服务断开'}</span>
  </header>;
}

export function WorkspaceHeader({ route, project, projects, asset, dark, toggleTheme, sidebar, toggleSidebar }: {
  route: Route; project?: Project; projects: Project[]; asset?: Asset; dark: boolean; toggleTheme: () => void;
  sidebar: boolean; toggleSidebar?: () => void;
}) {
  const focused = !!asset && ['review', 'edit'].includes(route.view);
  const back = route.from && new URLSearchParams(route.from).get('view');
  return <header className="workspace-header">
    <div className="workspace-path">
      {toggleSidebar && <Button className="button icon workspace-sidebar-toggle" data-tip="切换侧栏" aria-label={sidebar ? '收起侧栏' : '展开侧栏'}
        onPress={toggleSidebar}><Icon name="left-panel" /></Button>}
      {focused ? <a className="workspace-back" href={route.from ? '#' + route.from : href({ project: project?.id, view: 'library' })}>
        <Icon name="back" />{back === 'chat' ? '返回对话' : back === 'work' ? '返回制作' : back === 'home' ? '返回项目' : '返回作品'}</a>
        : <Icon name="folder" />}
      {project ? <>
        <select aria-label="切换项目" value={project.id} className="project-switch" onChange={e => navigate({ project: e.target.value,
          view: ['library', 'reference', 'work', 'pipeline'].includes(route.view) ? route.view : 'home' })}>
          {[project, ...projects.filter(p => p.id !== project.id && !p.archived)].map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
        </select>
        <Icon name="chevron" />
        {focused ? <><span className="workspace-object" title={asset.name}>{asset.group_name ?? asset.name}</span><Icon name="chevron" /></> : null}
      </> : null}
      <span className="workspace-current">{viewNames[route.view]}</span>
    </div>
    <div className="workspace-actions">
      {route.project && <a className="button icon" aria-label="查找当前项目" title="查找当前项目（Ctrl+K）"
        href={href({ project: route.project, view: 'search' })}><Icon name="search" /></a>}
      <Button className="button icon" data-tip={dark ? '切换浅色' : '切换深色'} aria-label={dark ? '切换浅色' : '切换深色'}
        onPress={toggleTheme}><Icon name="half" /></Button>
    </div>
  </header>;
}

export function LibrarySidebar({ snapshot, route }: { snapshot: Snapshot; route: Route }) {
  const project = snapshot.project.id;
  const data = useProjectArt(project).data;
  const base = { project, view: 'library' as const };
  return <div className="sidebar-sticky">
    <div className="sidebar-title"><strong>作品库</strong><a className="button icon" title="导入素材" aria-label="打开素材导入" href={href({ ...base, query: 'import' })}><Icon name="plus" /></a></div>
    <nav className="sidebar-links" aria-label="作品分类">
      <a href={href(base)} aria-current={!route.category && !route.character ? 'page' : undefined}>
        <Icon name="library" /><span>全部作品</span><small>{snapshot.assets.length}</small>
      </a>
      {data && <><span className="sidebar-label">类别</span>{Object.entries(data.categories).map(([id, label]) => {
        return <a key={id} href={href({ ...base, category: id })} aria-current={route.category === id ? 'page' : undefined}>
          <Icon name={id === 'animation' ? 'film' : 'layers'} /><span>{label}</span>
          <small>{snapshot.assets.filter(asset => (data.classifications[asset.id]?.category ?? 'uncategorized') === id).length}</small>
        </a>;
      })}</>}
      {!!data?.characters.length && <><span className="sidebar-label">角色</span>{data.characters.map(role =>
        <a key={role.id} href={href({ ...base, character: role.id })} aria-current={route.character === role.id ? 'page' : undefined}>
          <Icon name="folder" /><span>{role.name}</span></a>)}</>}
    </nav>
  </div>;
}

export function ProjectSidebar({ projects, route, create, onBrowse }: {
  projects: Project[]; route: Route; create: () => void; onBrowse: () => void;
}) {
  const project = route.project;
  return <div className="sidebar-sticky">
    <div className="sidebar-title"><strong>{route.view === 'work' || route.view === 'delivery' ? '制作与交付' : '工作区'}</strong>
      <Button className="button icon" aria-label="新建项目" data-tip="新建项目" onPress={create}><Icon name="plus" /></Button></div>
    <nav className="sidebar-links" aria-label="项目导航">
      {project && ['work', 'delivery'].includes(route.view) ? <>
        <a href={href({ project, view: 'work' })} aria-current={route.view === 'work' ? 'page' : undefined}><Icon name="work" /><span>制作任务</span></a>
        <a href={href({ project, view: 'delivery' })} aria-current={route.view === 'delivery' ? 'page' : undefined}><Icon name="delivery" /><span>交付记录</span></a>
      </> : <>
        <a href={href({ view: 'projects' })} onClick={onBrowse} aria-current={route.view === 'projects' ? 'page' : undefined}>
          <Icon name="grid" /><span>所有项目</span><small>{projects.filter(p => !p.archived).length}</small></a>
        {project && <a href={href({ project, view: 'continuation' })} onClick={onBrowse} aria-current={route.view === 'continuation' ? 'page' : undefined}>
          <Icon name="clock" /><span>继续工作</span></a>}
        {!!projects.length && <span className="sidebar-label">项目列表</span>}
        {projects.filter(p => !p.archived || p.id === project).map(item => <a key={item.id} href={href({ project: item.id, view: 'home' })}
          onClick={onBrowse} aria-current={item.id === project && route.view === 'home' ? 'page' : undefined}>
          <Icon name={item.archived ? 'archive' : 'folder'} /><span title={item.title}>{item.title}</span></a>)}
      </>}
    </nav>
  </div>;
}
