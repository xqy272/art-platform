import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import type { Method, Snapshot } from './api';
import { request, write } from './api';
import { href } from './navigation';
import { useProjectArt } from './project-art';
import { Alert, useAction } from './ui';

const groups = [
  {id:'animation', title:'角色动画', uses:(id:string)=>/^(character|sequence|provider|video)\.|^local\.refine|^source\.aseprite/.test(id)},
  {id:'terrain', title:'地图与地形', uses:(id:string)=>/^(terrain|background)\.|^source\.tiled/.test(id)},
  {id:'effects', title:'特效', uses:(id:string)=>id.startsWith('vfx.')},
  {id:'images', title:'图像与界面', uses:(id:string)=>/^(local|ui|rig)\./.test(id)},
  {id:'exports', title:'游戏交付', uses:(id:string)=>id.startsWith('export.')},
];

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
  return <section className="page pipeline-page"><header className="page-heading"><div><h1>美术管线</h1></div>
    <input type="search" className="input" aria-label="搜索工作流" placeholder="搜索工作流" value={filter} onChange={e=>setFilter(e.target.value)} /></header>
    <Alert value={methods.isError?methods.error.message:''} />
    <div className="pipeline-layout"><nav className="pipeline-nav" aria-label="管线类别">
      <button className="button subtle" aria-pressed={!group&&!method} onClick={()=>{setGroup('');setSelected('');setFilter('');}}>全部管线</button>
      {groups.map(item=><button className="button subtle" aria-pressed={active?.id===item.id} key={item.id} onClick={()=>{setGroup(item.id);setSelected('');setFilter('');}}>{item.title}</button>)}
    </nav><div className="pipeline-main pipeline-results">
      {methods.isLoading&&<p className="muted" role="status">正在读取本机工作流…</p>}
      {method ? <MethodDetail key={method.id} project={project} method={method} snapshot={snapshot} initial={version} /> :
        (active?[active]:groups).map(item=>{
          const matching=available.filter(m=>item.uses(m.id) && (!filter || `${m.name} ${m.description} ${m.id} ${item.title}`.toLowerCase().includes(filter.toLowerCase())));
          const display = active || filter ? matching : matching.slice(0,4);
          return matching.length>0 && <section className="art-panel" key={item.id}><div className="section-title"><h2>{item.title}</h2></div>
            {display.map(m=><button key={m.id} className="method-row" onClick={()=>setSelected(m.id)}><span><strong>{m.name??m.id}</strong>
              <small>{m.description}</small></span><span className="muted">{m.status==='configured_unverified'?'已配置':m.status==='available'||m.available?'可用':'查看依赖'}</span></button>)}
            {display.length<matching.length&&<button className="button subtle" onClick={()=>setGroup(item.id)}>查看全部 {matching.length} 项</button>}
          </section>;
        })}
      {filter && !method && !available.some(m=>`${m.name} ${m.description} ${m.id}`.toLowerCase().includes(filter.toLowerCase())) && <p className="muted">试试输入素材类型或工序，例如「动画」「拆帧」。</p>}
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
  return <section className="art-panel"><div className="section-title"><h2>{method.name??method.id}</h2>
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
