import { useState } from 'react';
import type { Snapshot } from './api';
import { write } from './api';
import { href } from './navigation';
import { useProjectArt } from './project-art';
import { Alert, useAction } from './ui';

type Entry = { path:string; state:'add'|'replace'|'same'|'conflict'; current_sha256:string|null; new_sha256:string; bytes:number };
type Preview = {root:string; preview_hash:string; files:Entry[]};
type Comparison = {current:string|null; incoming:string|null; path:string; current_bytes:number|null; incoming_bytes:number};
const labels = {add:'新增',replace:'替换',same:'内容一致',conflict:'需要选择'};

export function GameDelivery({ snapshot }: {snapshot:Snapshot}) {
  const project = snapshot.project.id;
  const location = useProjectArt(project);
  const [selected,setSelected]=useState<Set<string>>(new Set());
  const [folder,setFolder]=useState('art/workbench');
  const [preview,setPreview]=useState<Preview|null>(null);
  const [choices,setChoices]=useState<Record<string,'keep'|'replace'>>({});
  const [comparison,setComparison]=useState<Comparison|null>(null);
  const [receipt,setReceipt]=useState<number|null>(null);
  const action=useAction();
  const input = {folder,delivery_ids:[...selected]};
  const conflicts=preview?.files.filter(item=>item.state==='conflict')??[];
  const reset=()=>{setPreview(null);setChoices({});setComparison(null);setReceipt(null);};
  if(!snapshot.deliveries.length) return null;
  return <details className="art-panel art-details"><summary>交付到游戏工程</summary>
    {!location.data?.location.game_root ? <p>先在<a className="button subtle" href={href({project,view:'home'})}>项目概况</a>关联游戏工程。</p> :
      <div className="stacked-form"><label>工程内的目录<input className="input" value={folder} onChange={event=>{setFolder(event.target.value);reset();}} /></label>
        <div className="stacked-form"><h2>选择固定交付</h2>{snapshot.deliveries.map(delivery=>{
          const asset=snapshot.assets.find(item=>item.versions.some(v=>v.id===delivery.version_id));
          const index=asset?.versions.findIndex(v=>v.id===delivery.version_id)??-1;
          return <div key={delivery.id} className="art-form-row"><label><input type="checkbox" checked={selected.has(delivery.id)} onChange={event=>{
            const next=new Set(selected);if(event.target.checked)next.add(delivery.id);else next.delete(delivery.id);setSelected(next);reset();
          }} /> {asset?.name??'作品'} · 第 {index+1} 版 · {new Date(delivery.created_at).toLocaleString()}</label></div>;
        })}</div>
        <button className="button secondary" disabled={action.busy||!selected.size||!folder.trim()} onClick={()=>void action.run(async()=>{
          reset();setPreview(await write<Preview>(`/projects/${project}/game-delivery/preview`,input));
        })}>预检新增与替换</button>
        {preview&&<><p className="muted break-all">{preview.root}</p><div className="game-delivery-files">{preview.files.map(item=>
          <div className="game-delivery-entry" key={item.path}><span>{item.path}</span><span className="muted">{labels[item.state]}</span>
            {item.state==='conflict'&&<div className="actions"><button type="button" className="button secondary" disabled={action.busy} onClick={()=>void action.run(async()=>{
              setComparison(await write<Comparison>(`/projects/${project}/game-delivery/compare`,{...input,path:item.path,preview_hash:preview.preview_hash}));
            })}>查看差异</button><select className="input" aria-label={`处理 ${item.path}`} value={choices[item.path]??''} onChange={event=>setChoices({...choices,[item.path]:event.target.value as 'keep'|'replace'})}>
              <option value="" disabled>选择处理方式</option><option value="keep">保留工程文件</option><option value="replace">替换为此交付</option>
            </select></div>}
            {comparison?.path===item.path&&<div className="game-file-compare">
              <figure><figcaption>工程文件 · {comparison.current_bytes} B</figcaption>{comparison.current&&<img src={comparison.current} alt="工程文件预览" />}
                <small>{item.current_sha256?.slice(0,12)}</small></figure>
              <figure><figcaption>固定交付 · {comparison.incoming_bytes} B</figcaption>{comparison.incoming&&<img src={comparison.incoming} alt="固定交付预览" />}
                <small>{item.new_sha256.slice(0,12)}</small></figure>
            </div>}
          </div>)}</div>
          <button className="button primary" disabled={action.busy||conflicts.some(item=>!choices[item.path])} onClick={()=>void action.run(async()=>{
            const result=await write<{written:number}>(`/projects/${project}/game-delivery/apply`,{...input,preview_hash:preview.preview_hash,choices});
            reset();setReceipt(result.written);
          })}>执行选定交付</button>
        </>}
        {receipt!==null&&<p role="status">交付已登记，写入 {receipt} 个文件。</p>}
      </div>}
    <Alert value={action.error||location.error?.message||''} />
  </details>;
}
