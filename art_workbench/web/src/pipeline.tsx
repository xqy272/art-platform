import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import type { Method, Snapshot } from './api';
import { request, write } from './api';
import { href } from './navigation';
import { useProjectArt } from './project-art';
import { Alert, Icon, useAction } from './ui';
import type { IconName } from './ui';

const groups = [
  {id:'animation', title:'角色动画', icon:'film', uses:(id:string)=>/^(character|sequence|provider|video)\.|^local\.refine|^source\.aseprite/.test(id)},
  {id:'terrain', title:'地图与地形', icon:'layers', uses:(id:string)=>/^(terrain|background)\.|^source\.tiled/.test(id)},
  {id:'effects', title:'特效', icon:'work', uses:(id:string)=>id.startsWith('vfx.')},
  {id:'images', title:'图像与界面', icon:'library', uses:(id:string)=>/^(local|ui|rig)\./.test(id)},
  {id:'exports', title:'游戏交付', icon:'delivery', uses:(id:string)=>id.startsWith('export.')},
] satisfies {id:string; title:string; icon:IconName; uses:(id:string)=>boolean}[];

function methodStatus(method: Method) {
  if (method.status === 'configured_unverified') return { text: '已配置', type: 'pending' };
  if (method.status === 'available' || method.available) return { text: '可用', type: 'ready' };
  return { text: '查看依赖', type: 'pending' };
}

export function Pipeline({ snapshot, query, version }: {snapshot:Snapshot; query?:string; version?:string}) {
  const project=snapshot.project.id;
  const methods=useQuery({queryKey:['project-methods',project],queryFn:({signal})=>request<{methods:Method[]}>(`/projects/${project}/methods`,{signal})});
  const info=useProjectArt(project);
  const [selected,setSelected]=useState(query??'');
  const [group,setGroup]=useState('');
  const [filter,setFilter]=useState(query?.includes('@')?'':query??'');
  const method=methods.data?.methods.find(item=>item.id===selected);
  const available=methods.data?.methods??[];
  const active=groups.find(item=>item.id===group) ?? groups.find(item=>method && item.uses(method.id));
  const queryText = filter.trim().toLocaleLowerCase();
  const matchingGroups = (active ? [active] : groups).map(group => ({...group,
    matching:available.filter(item => group.uses(item.id) && `${item.name} ${item.description} ${item.id} ${group.title}`.toLocaleLowerCase().includes(queryText))}));
  return <section className="page pipeline-page"><header className="page-heading workbench-page-heading"><div><h1>美术管线</h1>
    <p>{methods.data ? `${available.length} 项工作流` : snapshot.project.title}</p></div>
    <label className="inline-search"><Icon name="search" /><input type="search" aria-label="搜索工作流" placeholder="搜索名称、工序或素材类型"
      value={filter} onChange={e=>{setSelected('');setFilter(e.target.value);}} /></label></header>
    <Alert value={methods.isError?methods.error.message:''} />
    <div className="pipeline-layout"><nav className="pipeline-nav" aria-label="管线类别">
      <button className="button subtle" aria-pressed={!group&&!method} onClick={()=>{setGroup('');setSelected('');setFilter('');}}><Icon name="grid" />全部管线</button>
      {groups.map(item=><button className="button subtle" aria-pressed={active?.id===item.id} key={item.id} onClick={()=>{setGroup(item.id);setSelected('');setFilter('');}}><Icon name={item.icon} />{item.title}</button>)}
    </nav><div className="pipeline-main pipeline-results">
      {methods.isLoading&&<p className="muted" role="status">正在读取本机工作流…</p>}
      {method ? <><button className="button subtle pipeline-back" onClick={() => setSelected('')}><Icon name="back" />返回工作流目录</button>
        <MethodDetail key={method.id} project={project} method={method} snapshot={snapshot} initial={version} /></> :
        matchingGroups.map(item=>{
          const display = active || queryText ? item.matching : item.matching.slice(0,4);
          return display.length>0 && <section className="art-panel pipeline-group" key={item.id}>
            <div className="section-title"><h2><Icon name={item.icon} />{item.title}</h2><span>{item.matching.length} 项</span></div>
            {display.map(m=>{const status=methodStatus(m);return <button key={m.id} className="method-row" onClick={()=>setSelected(m.id)}>
              <span><strong>{m.name??m.id}</strong><small>{m.description}</small></span>
              <span className={'asset-status '+status.type}>{status.text}</span><Icon name="chevron" /></button>;})}
            {display.length<item.matching.length&&<button className="button subtle" onClick={()=>setGroup(item.id)}>查看全部 {item.matching.length} 项</button>}
          </section>;
        })}
      {queryText && !method && !matchingGroups.some(item=>item.matching.length>0) && <div className="empty"><Icon name="search" /><h2>没有匹配的工作流</h2>
        <button className="button secondary" onClick={()=>{setFilter('');setGroup('');}}>清除筛选</button></div>}
    </div>{info.data?.settings.preferred_methods.length ? <aside className="art-panel"><div className="section-title"><h2>常用工作流</h2></div>
      {info.data.settings.preferred_methods.map(id=><button key={id} className="button subtle" onClick={()=>{setSelected(id);setGroup('');}}>{available.find(item=>item.id===id)?.name??id}</button>)}
    </aside>:null}</div>
  </section>;
}

function MethodDetail({ project, method, snapshot, initial }: {project:string; method:Method; snapshot:Snapshot; initial?:string}) {
  const [base,setBase]=useState(initial??'');
  const [variant,setVariant]=useState<'normal'|'revision'>('normal');
  const detail=useQuery({queryKey:['method-examples',method.id],queryFn:({signal})=>request<{examples:{id:string;title:string;preview_url?:string}[]}>(`/examples?method=${encodeURIComponent(method.id)}`,{signal})});
  const art=useProjectArt(project);
  const action=useAction(); const client=useQueryClient();
  const experience=method.experience;
  const example=detail.data?.examples[0];
  const preferred=art.data?.settings.preferred_methods.includes(method.id);
  const status=methodStatus(method);
  return <section className="art-panel pipeline-detail"><div className="section-title"><div><h2>{method.name??method.id}</h2>
    <span className={'asset-status '+status.type}>{status.text}</span></div>
    <button className="button secondary" disabled={!art.data||action.busy} onClick={()=>void action.run(async()=>{
      const config=art.data!.settings;
      await write(`/projects/${project}/art-settings`,{...config,preferred_methods:preferred?config.preferred_methods.filter(id=>id!==method.id):[...config.preferred_methods,method.id]});
      await client.invalidateQueries({queryKey:['project-art',project]});
    })}>{preferred?'移出常用':'设为常用'}</button></div>
    <p>{method.description}</p>
    <div className="method-notes">
      <section><h3>准备</h3><p className="muted">{method.reason??(method.status==='available'?'当前环境可运行。':'依赖和输入以本机工序为准。')}</p>
        {Array.isArray(method.input_roles)&&!!method.input_roles.length&&<p>输入：{method.input_roles.join(' · ')}</p>}</section>
      <section><h3>执行</h3>{experience?.steps?.map(step=><p key={step}>{step}</p>)}<details><summary>工序参数</summary><pre className="safe-details">{JSON.stringify(method.params_schema??method.params??{},null,2)}</pre></details></section>
      <section><h3>检查</h3>{experience?.checks?.map(check=><p key={check}>{check}</p>)}
        {example&&<div><div className="actions"><button className="button secondary" aria-pressed={variant==='normal'} onClick={()=>setVariant('normal')}>正常示例</button>
          <button className="button secondary" aria-pressed={variant==='revision'} onClick={()=>setVariant('revision')}>局部返工</button></div>
          <img className="method-example-preview" alt={example.title} src={`/api/v2/examples/${example.id}/preview?variant=${variant}`} /></div>}</section>
      <section><h3>返工</h3>{experience?.limits?.map(limit=><p key={limit}>{limit}</p>)}
        {experience?.examples?.filter(item=>item.negative).map(item=><p key={item.id??item.label}>{item.negative}</p>)}</section>
    </div>
    <label className="stacked-form">本次输入<select className="input" value={base} onChange={e=>setBase(e.target.value)}>
      <option value="">从制作页选择</option>{snapshot.assets.map(asset=><optgroup key={asset.id} label={asset.name}>{asset.versions.map((v,i)=><option key={v.id} value={v.id}>{asset.name} · 第 {i+1} 版</option>)}</optgroup>)}
    </select></label>
    <div className="actions"><a className="button primary" href={href({project,view:'work',query:method.id,version:base||undefined})}>准备本次制作</a>
      {base&&<a className="button secondary" href={href({project,view:'review',asset:snapshot.assets.find(a=>a.versions.some(v=>v.id===base))?.id,version:base})}>查看版本与批注</a>}</div>
    <Alert value={action.error} />
  </section>;
}
