import { useEffect, useState } from 'react';
import type { Asset, Version } from './api';
import { href } from './navigation';

type Frame = {file:string; duration_ms:number; anchor?:number[]};
type Clip = {id:string; frames:Frame[]; anchor?:number[]; playback?:string};

function frames(version?:Version, clip?:Clip) {
  return clip?.frames ?? (Array.isArray(version?.manifest?.frames) ? version.manifest.frames as Frame[] : []);
}

function frameAt(sequence:Frame[], time:number, loop:boolean) {
  const duration = sequence.reduce((total,frame)=>total+frame.duration_ms,0);
  if (!duration) return undefined;
  let remaining = loop?time%duration:time;
  for (const frame of sequence) {
    if (remaining<frame.duration_ms) return frame;
    remaining-=frame.duration_ms;
  }
  return sequence.at(-1);
}

export function Composition({ project, assets }: {project:string; assets:Asset[]}) {
  const [backdrop,setBackdrop] = useState('');
  const [actor,setActor] = useState('');
  const [effect,setEffect] = useState('');
  const [action,setAction] = useState('');
  const [scale,setScale] = useState(1);
  const [playing,setPlaying] = useState(false);
  const [clock,setClock] = useState(0);
  const versions = assets.flatMap(asset=>asset.versions);
  const image = versions.find(item=>item.id===backdrop);
  const hero = versions.find(item=>item.id===actor);
  const fx = versions.find(item=>item.id===effect);
  const clips = Array.isArray(hero?.manifest?.clips)?hero.manifest.clips as Clip[]:[];
  const clip = clips.find(item=>item.id===action)??clips[0];
  const actorFrames = frames(hero,clip);
  const effectFrames = frames(fx);
  const selectedActor = frameAt(actorFrames,clock,(clip?.playback??hero?.manifest?.playback)==='loop');
  const selectedEffect = frameAt(effectFrames,clock,fx?.manifest?.playback==='loop');
  useEffect(()=>{
    if(!playing)return;
    let loop=0;const start=performance.now()-clock;
    const render=()=>{setClock(performance.now()-start);loop=requestAnimationFrame(render);};
    loop=requestAnimationFrame(render);
    return ()=>cancelAnimationFrame(loop);
  },[playing]);
  const field = (name:string, value:string, set:(id:string)=>void, filter:(version:Version)=>boolean) => <label>{name}
    <select className="input" value={value} onChange={e=>{set(e.target.value);setClock(0);setPlaying(false);}}>
      <option value="">选择版本</option>{assets.map(asset=>{
        const options=asset.versions.filter(filter);
        return options.length>0&&<optgroup label={asset.name} key={asset.id}>
          {options.map(version=><option key={version.id} value={version.id}>第 {asset.versions.indexOf(version)+1} 版 · {asset.name}</option>)}
        </optgroup>;
      })}
    </select></label>;
  const renderLayer = (version:Version|undefined, frame:Frame|undefined, left:number) => {
    if (!version||!image) return null;
    const anchor = frame?.anchor ?? (version===hero?clip?.anchor:undefined) ?? version.manifest?.anchor as number[]|undefined;
    const width = version===hero && clip ? Number((clip as Clip & {width?:number}).width??version.width) : version.width;
    const height = version===hero && clip ? Number((clip as Clip & {height?:number}).height??version.height) : version.height;
    return <img className="composition-layer" src={version.files?.find(file=>file.name===frame?.file)?.url??version.media_url}
      alt={version===hero?'角色动作':'特效'} style={{ width:`${width*scale/image.width*100}%`, left:`${left-(anchor?.[0]??width/2)*scale/image.width*100}%`,
        top:`${76-(anchor?.[1]??height)*scale/image.height*100}%` }} />;
  };
  return <details className="art-panel art-details"><summary>组合预览</summary>
    <div className="stacked-form">
      {field('背景或地图',backdrop,setBackdrop,v=>!['character','sequence','rig','effect'].includes(v.media_kind??''))}
      {field('角色动作',actor,value=>{setActor(value);setAction('');},v=>frames(v).length>0||v.manifest?.kind==='character')}
      {clips.length>0&&<label>动作<select className="input" value={clip?.id??''} onChange={event=>{setAction(event.target.value);setClock(0);}}>
        {clips.map(item=><option key={item.id} value={item.id}>{item.id}</option>)}
      </select></label>}
      {field('叠加特效',effect,setEffect,v=>frames(v).length>0)}
      {image&&<div className="composition-stage"><img className="composition-background" alt="背景或地图" src={image.media_url} />
        {renderLayer(hero,selectedActor,50)}{renderLayer(fx,selectedEffect,56)}</div>}
      {image&&hero&&<div className="actions"><button type="button" className="button primary" onClick={()=>setPlaying(!playing)}>{playing?'暂停组合':'播放组合'}</button>
        <button type="button" className="button secondary" onClick={()=>setClock(0)}>回到第一帧</button>
        <label>游戏尺寸倍数 <input type="number" className="input composition-scale" value={scale} min={.25} max={8} step={.25}
          onChange={e=>setScale(Math.max(.25,Math.min(8,Number(e.target.value)||1)))} /></label></div>}
      <div className="actions">{[image,hero,fx].map((version,index)=>version&&<a className="button subtle" key={index}
        href={href({project,view:'review',asset:version.asset_id,version:version.id,from:href({project,view:'home'}).slice(1)})}>查看{['背景','角色','特效'][index]}版本</a>)}</div>
    </div>
  </details>;
}
