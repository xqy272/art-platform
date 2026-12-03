import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import type { Crop, Version } from './api';
import { request, write } from './api';
import { href } from './navigation';
import { Alert, useAction } from './ui';

export type AnnotationLocation = {kind:'version'} | ({kind:'region'} & Crop)
  | {kind:'frames'; clip_id:string|null; first:number; last:number};
type Annotation = { id:string; note:string; version_id:string; location:AnnotationLocation };
type Handoff = { id:string; work_id?:string; project_id:string; version_id:string; asset_name:string;
  goal:string; method:string; host:string|null; annotations:Annotation[]; spec:{rev:number;text:string} };

function description(location:AnnotationLocation) {
  if (location.kind==='version') return '整版';
  if (location.kind==='region') return `区域 ${location.x}, ${location.y} · ${location.width} × ${location.height}`;
  return `${location.clip_id?location.clip_id+' · ':''}第 ${location.first}–${location.last} 帧`;
}

export function VersionAnnotations({ project, version, selection, onLocate }: {project:string; version:Version;
  selection?:AnnotationLocation; onLocate:(location:AnnotationLocation)=>void}) {
  const [text,setText]=useState('');
  const [location,setLocation]=useState<AnnotationLocation>({kind:'version'});
  const [selected,setSelected]=useState<Set<string>>(new Set());
  const [goal,setGoal]=useState('');
  const [ticket,setTicket]=useState<Handoff|null>(null);
  const [status,setStatus]=useState('');
  const action=useAction();
  const client=useQueryClient();
  useEffect(()=>{if(selection)setLocation(selection);},[selection]);
  const notes=useQuery({queryKey:['annotations',version.id],queryFn:({signal})=>request<{annotations:Annotation[]}>(`/versions/${version.id}/annotations`,{signal})});
  const current=useQuery({queryKey:['handoff',ticket?.id],queryFn:({signal})=>request<Handoff>(`/handoffs/${ticket!.id}`,{signal}),enabled:!!ticket,
    refetchInterval:query=>query.state.data?.work_id?false:1800});
  const clips=(version.manifest?.clips ?? version.manifest?.native_clips ?? []) as {id:string;name?:string;frames:unknown[]}[];
  const numberOfFrames=Array.isArray(version.manifest?.frames)?version.manifest!.frames.length:0;
  const activeClip=location.kind==='frames'?clips.find(clip=>clip.id===location.clip_id):undefined;
  const limit=activeClip?.frames.length??numberOfFrames;
  const handoff=current.data??ticket;
  return <details className="art-panel art-details annotations" open={selection?true:undefined}>
    <summary>版本批注 {notes.data?.annotations.length?`· ${notes.data.annotations.length}`:''}</summary>
    {notes.data?.annotations.map(note=><div className="annotation-row" key={note.id}>
      <input type="checkbox" aria-label={`选用批注 ${note.note}`} checked={selected.has(note.id)} onChange={e=>{
        const next=new Set(selected);if(e.target.checked)next.add(note.id);else next.delete(note.id);setSelected(next);
      }} />
      <button className="annotation-link" type="button" onClick={()=>onLocate(note.location)}><span className="muted">{description(note.location)}</span><span>{note.note}</span></button>
    </div>)}
    <form className="stacked-form" onSubmit={e=>{e.preventDefault();void action.run(async()=>{
      const item=await write<Annotation>(`/versions/${version.id}/annotations`,{note:text,location});
      await client.invalidateQueries({queryKey:['annotations',version.id]});setText('');setStatus('已保存批注');
      setSelected(previous=>new Set([...previous,item.id]));
    });}}>
      <label>批注位置<select className="input" value={location.kind} onChange={e=>{
        if(e.target.value==='frames')setLocation({kind:'frames',clip_id:clips[0]?.id??null,first:1,last:1});
        else if(e.target.value==='region')setLocation({kind:'region',x:0,y:0,width:version.width,height:version.height});
        else setLocation({kind:'version'});
      }}><option value="version">整版</option><option value="region">图片区域</option>{(clips.length||numberOfFrames)>0&&<option value="frames">动画帧段</option>}</select></label>
      {location.kind==='region'&&<div className="art-form-row annotate-coordinates">{(['x','y','width','height'] as const).map((key,index)=><label key={key}>{['左','上','宽','高'][index]}<input className="input" type="number" min={index<2?0:1} value={location[key]} onChange={e=>setLocation({...location,[key]:Number(e.target.value)})} /></label>)}</div>}
      {location.kind==='frames'&&<>{clips.length>0&&<label>批注动作<select className="input" value={location.clip_id??''} onChange={e=>setLocation({...location,clip_id:e.target.value,first:1,last:1})}>{clips.map(clip=><option key={clip.id} value={clip.id}>{clip.name??clip.id}</option>)}</select></label>}
        <div className="art-form-row annotate-coordinates"><label>起始帧<input className="input" type="number" min={1} max={limit} value={location.first} onChange={e=>setLocation({...location,first:Number(e.target.value)})} /></label>
          <label>结束帧<input className="input" type="number" min={location.first} max={limit} value={location.last} onChange={e=>setLocation({...location,last:Number(e.target.value)})} /></label></div></>}
      <label>批注内容<textarea className="input" value={text} onChange={e=>setText(e.target.value)} required rows={2} maxLength={4000} /></label>
      <button className="button secondary" type="submit" disabled={action.busy||!text.trim()}>保存批注</button>
    </form>
    {!!notes.data?.annotations.length&&<details className="art-details"><summary>交给外部 Agent</summary><div className="stacked-form">
      <label>处理要求<textarea className="input" value={goal} onChange={e=>setGoal(e.target.value)} placeholder="例如 只调亮这些帧，保留其余动作" rows={2} /></label>
      <button className="button secondary" disabled={action.busy||!selected.size||!goal.trim()} onClick={()=>void action.run(async()=>{
        setTicket(await write<Handoff>(`/projects/${project}/handoffs`,{version_id:version.id,method:'local.refine@1',goal,annotation_ids:[...selected]}));
        setStatus('已准备工作说明');
      })}>准备工作说明</button>
      {handoff&&<><button className="button primary" onClick={()=>void action.run(async()=>{
        const brief=`请用美术工作台 MCP 调 art_handoff 查看 ${handoff.id}，按该工作说明使用 art_submit_handoff。\n项目 ${project}\n作品 ${handoff.asset_name}，版本 ${version.id}\n工序 ${handoff.method}，风格第 ${handoff.spec.rev} 版\n${handoff.goal}\n${handoff.annotations.map(item=>`${description(item.location)} ${item.note}`).join('\n')}`;
        await navigator.clipboard.writeText(brief);setStatus('已复制工作说明');
      })}>复制给外部 Agent</button>
      {handoff.work_id&&<a className="button secondary" href={href({project,view:'work',work:handoff.work_id})}>宿主已提交 · 查看制作</a>}</>}
    </div></details>}
    <Alert value={action.error||notes.error?.message||''} />{status&&<p role="status" className="muted">{status}</p>}
  </details>;
}
