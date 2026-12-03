import { strToU8, zipSync } from 'fflate';
import { useEffect, useRef, useState } from 'react';
import { Button, Dialog, Modal, ModalOverlay } from 'react-aria-components';
import { write, writeArchive } from './api';
import type { Asset, Version } from './api';
import { href } from './navigation';
import type { ArtInfo } from './project-art';
import { Alert, Icon, useAction } from './ui';

type Incoming = { file: File; path: string; category: string; character: string; tags: string; target: string };
type Imported = { id: string; items: { asset_id: string; version: Version; paths: string[] }[] };
const allowed = /\.(png|jpe?g|webp|mp4|zip)$/i;

async function descend(entry: FileSystemEntry, prefix = ''): Promise<{file: File; path: string}[]> {
  if (entry.isFile) {
    if (!allowed.test(entry.name)) return [];
    const file = await new Promise<File>((resolve, reject) => (entry as FileSystemFileEntry).file(resolve, reject));
    return [{file, path: prefix + file.name}];
  }
  if (!entry.isDirectory) return [];
  const reader = (entry as FileSystemDirectoryEntry).createReader();
  const files = [];
  for (;;) {
    const children = await new Promise<FileSystemEntry[]>((resolve, reject) => reader.readEntries(resolve, reject));
    if (!children.length) break;
    for (const child of children) {
      files.push(...await descend(child, prefix + entry.name + '/'));
      if (files.length > 128) throw new Error('一次最多导入 128 个文件。');
    }
  }
  return files;
}

function Thumbnail({ file }: {file: File}) {
  const [src, setSrc] = useState('');
  useEffect(() => {
    if (!/\.(png|jpe?g|webp)$/i.test(file.name)) return;
    const url = URL.createObjectURL(file); setSrc(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);
  return src ? <img src={src} alt="" className="import-thumb" /> : <span className="import-thumb"><Icon name="library" /></span>;
}

function SequencePreview({ frames, fps }: {frames: File[]; fps:number}) {
  const [index,setIndex] = useState(0);
  const [playing,setPlaying] = useState(false);
  const bounded = Math.min(index,frames.length-1);
  useEffect(()=>{
    if (!playing) return;
    const timer = window.setInterval(()=>setIndex(frame=>(frame+1)%frames.length),1000/Math.max(1,fps));
    return ()=>window.clearInterval(timer);
  },[frames.length,fps,playing]);
  return <div className="intake-preview"><Thumbnail file={frames[bounded]} />
    <button className="button secondary" type="button" onClick={()=>setPlaying(!playing)}>{playing?'暂停预览':'播放预览'}</button>
    <span className="muted">{bounded+1} / {frames.length} 帧</span></div>;
}

export function ImportDialog({ project, info, assets, close, saved }: {
  project: string; info: ArtInfo; assets: Asset[]; close: () => void; saved: () => Promise<unknown>;
}) {
  const picker = useRef<HTMLInputElement>(null);
  const folder = useRef<HTMLInputElement>(null);
  const [entries, setEntries] = useState<Incoming[]>([]);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [active, setActive] = useState(0);
  const [sequence, setSequence] = useState<number[]>([]);
  const [title, setTitle] = useState('');
  const [fps, setFps] = useState(info.settings.fps);
  const [result, setResult] = useState<Imported | null>(null);
  const action = useAction();
  useEffect(() => { folder.current?.setAttribute('webkitdirectory', ''); }, []);
  const add = (incoming: {file: File; path: string}[]) => {
    const accepted = incoming.filter(item => allowed.test(item.path));
    const next = [...entries, ...accepted.map(item => ({...item, category:'uncategorized', character:'', tags:'', target:''}))];
    if (!accepted.length) throw new Error('这批文件没有可导入的图片、视频或 ZIP。');
    if (next.length > 128 || next.reduce((n, item) => n + item.file.size, 0) > 127 * 1024 * 1024) throw new Error('一次最多导入 128 个文件，总计 127 MiB。');
    setEntries(next);
    setActive(entries.length);
    setPicked(new Set([entries.length]));
  };
  const selected = entries[active];
  const update = (fields: Partial<Incoming>, batch = false) => setEntries(entries.map((item, index) =>
    (batch ? picked.has(index) : active === index) ? {...item, ...fields} : item));
  const choose = (files: FileList | null) => {
    const incoming = Array.from(files ?? []).map(file => ({file, path:file.webkitRelativePath || file.name}));
    if (incoming.length) void action.run(async () => add(incoming));
  };
  const frameOrder = (index: number, step: number) => {
    const order = [...sequence]; const target = index + step;
    if (target < 0 || target >= order.length) return;
    [order[index], order[target]] = [order[target], order[index]]; setSequence(order);
  };
  const upload = () => action.run(async () => {
    const group = (indices: number[], asSequence: boolean) => {
      const item = entries[indices[0]];
      return { files: indices.map(index => ({key: String(index), path: entries[index].path})),
        category: asSequence&&item.category==='uncategorized'?'animation':item.category, character_id: item.character || null, asset_id: item.target || null,
        ...(item.tags.trim() ? {tags: item.tags.split(/[,，]/).map(tag => tag.trim()).filter(Boolean)} : {}),
        ...(asSequence ? {mode:'sequence', title:title.trim(), fps} : {}) };
    };
    const groups = [...(sequence.length ? [group(sequence, true)] : []),
      ...entries.flatMap((_, index) => sequence.includes(index) ? [] : [group([index], false)])];
    const input = await Promise.all(entries.map(async (item, index) => ['input/' + index, new Uint8Array(await item.file.arrayBuffer())] as const));
    const archive = zipSync(Object.fromEntries([...input, ['batch.json', strToU8(JSON.stringify({groups}))]]), {level: 0, mtime: new Date(2020, 0, 1)});
    setResult(await writeArchive<Imported>(`/projects/${project}/import-batch`, new Uint8Array(archive)));
    await saved();
  });
  return <ModalOverlay isOpen onOpenChange={open => {if (!open && !action.busy) close();}} isDismissable={!action.busy} className="modal-backdrop">
    <Modal className="art-import-modal"><Dialog aria-label="导入素材">
      <header className="between"><h1>导入素材</h1><Button className="button icon" aria-label="关闭导入" isDisabled={action.busy} onPress={close}><Icon name="close" /></Button></header>
      {result ? <><p role="status">已导入 {result.items.length} 件作品或候选</p>
        <div className="art-import-list">{result.items.map(item => <a key={item.version.id} className="import-entry" href={href({project, view:'review', asset:item.asset_id, version:item.version.id})}>
          <img className="import-thumb" alt="" src={`${item.version.media_url}?preview=320`} /><span>{item.paths.length > 1 ? `${item.paths.length} 帧 · ` : ''}{item.paths[0]}</span></a>)}</div>
        <footer className="actions"><Button className="button primary" onPress={close}>回到作品库</Button></footer></>
      : <><div className="import-columns">
        <section className="import-files" onDragOver={e=>e.preventDefault()} onDrop={e=>{
          e.preventDefault();
          const items = Array.from(e.dataTransfer.items).map(item => item.webkitGetAsEntry()).filter((item): item is FileSystemEntry => !!item);
          const files = Array.from(e.dataTransfer.files);
          void action.run(async () => add(items.length ? (await Promise.all(items.map(item => descend(item)))).flat() : files.map(file=>({file,path:file.name}))));
        }}>
          <div className="actions"><Button className="button secondary" onPress={()=>picker.current?.click()}>选择文件</Button>
            <Button className="button secondary" onPress={()=>folder.current?.click()}>选择文件夹</Button></div>
          <input type="file" multiple hidden ref={picker} accept=".png,.jpeg,.jpg,.webp,.mp4,.zip" aria-label="选择本地素材文件" onChange={e=>{choose(e.target.files); e.target.value='';}} />
          <input type="file" multiple hidden ref={folder} aria-label="选择本地素材文件夹" onChange={e=>{choose(e.target.files); e.target.value='';}} />
          {!entries.length && <p className="import-drop">拖入文件或文件夹</p>}
          {!!entries.length && <label className="import-selectall"><input type="checkbox" checked={picked.size === entries.length} onChange={e=>setPicked(e.target.checked ? new Set(entries.map((_,i)=>i)) : new Set())} /> 全选</label>}
          <div className="art-import-list">{entries.map((item,index)=><div key={index} className={`import-entry ${active===index?'selected':''}`}>
            <input type="checkbox" aria-label={`选择 ${item.file.name}`} checked={picked.has(index)} onChange={e=>{
              const next = new Set(picked); if(e.target.checked)next.add(index);else next.delete(index); setPicked(next);setActive(index);
            }} />
            <button type="button" className="import-file" onClick={()=>setActive(index)}><Thumbnail file={item.file} />
              <span><strong>{item.file.name}</strong><small>{item.path}</small></span></button>
          </div>)}</div>
        </section>
        <section className="stacked-form import-details" aria-label="整理素材">
          {selected && <><h2>{selected.file.name}</h2>
            <label>类别<select className="input" value={selected.category} onChange={e=>update({category:e.target.value})}>{Object.entries(info.categories).map(([id,label])=><option key={id} value={id}>{label}</option>)}</select></label>
            <label>所属角色<select className="input" value={selected.character} onChange={e=>update({character:e.target.value})}><option value="">无角色</option>{info.characters.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
            <label>标签<input className="input" value={selected.tags} onChange={e=>update({tags:e.target.value})} placeholder="逗号分隔" /></label>
            <label>归入作品<select className="input" value={selected.target} onChange={e=>update({target:e.target.value})}><option value="">创建新作品</option>{assets.map(asset=><option key={asset.id} value={asset.id}>{asset.name} · 新候选</option>)}</select></label>
            {picked.size > 1 && <Button className="button secondary" onPress={()=>update({category:selected.category,character:selected.character,tags:selected.tags},true)}>分类应用到 {picked.size} 个所选文件</Button>}
            {picked.size > 1 && <Button className="button secondary" onPress={()=>setSequence([...picked].sort((a,b)=>a-b))}>把所选图片组成序列</Button>}
          </>}
          {!!sequence.length && <div className="stacked-form sequence-intake">
            <h2>序列帧顺序</h2>
            <SequencePreview frames={sequence.map(index=>entries[index].file)} fps={fps} />
            <label>序列作品名称<input className="input" value={title} onChange={e=>setTitle(e.target.value)} /></label>
            <label>帧率<input className="input" type="number" min={1} max={60} value={fps} onChange={e=>setFps(Number(e.target.value))} /></label>
            <ol>{sequence.map((id,i)=><li key={id}><span>{i+1}. {entries[id].file.name}</span><span><button type="button" aria-label={`上移 ${entries[id].file.name}`} disabled={!i} onClick={()=>frameOrder(i,-1)}>↑</button><button type="button" aria-label={`下移 ${entries[id].file.name}`} disabled={i===sequence.length-1} onClick={()=>frameOrder(i,1)}>↓</button></span></li>)}</ol>
            <Button className="button subtle" onPress={()=>setSequence([])}>取消合成</Button>
          </div>}
        </section>
      </div><Alert value={action.error} /><footer className="actions"><Button className="button secondary" isDisabled={action.busy} onPress={close}>取消</Button>
        <Button className="button primary" isDisabled={!entries.length || action.busy || (!!sequence.length && (!title.trim() || fps < 1 || fps > 60))} onPress={()=>void upload()}>{action.busy?'正在导入…':'确认导入'}</Button></footer></>}
    </Dialog></Modal>
  </ModalOverlay>;
}

export function ClassifySelection({ project, info, assets, saved }: {project:string; info:ArtInfo; assets:Asset[]; saved:()=>Promise<unknown>}) {
  const [category,setCategory]=useState('');
  const [character,setCharacter]=useState('');
  const [tags,setTags]=useState('');
  const [changeTags,setChangeTags]=useState(false);
  const [status,setStatus]=useState('');
  const action=useAction();
  return <details className="art-panel art-details"><summary>{assets.length === 1 ? '修改分类和标签' : `批量归类 · ${assets.length} 件`}</summary>
    <form className="art-form-row" onSubmit={e=>{e.preventDefault(); void action.run(async()=>{
      await write(`/projects/${project}/classify-batch`, {assets:assets.map(a=>({id:a.id,expected_rev:a.metadata_rev??0})),
        ...(category?{category}:{}),...(character?{character_id:character==='none'?null:character}:{}),
        ...(changeTags?{tags:tags.split(/[,，]/).map(t=>t.trim()).filter(Boolean)}:{})});
      await saved();setStatus(`已更新 ${assets.length} 件作品`);
    });}}>
      <select className="input" aria-label="批量类别" value={category} onChange={e=>setCategory(e.target.value)}><option value="">保留类别</option>{Object.entries(info.categories).map(([id,name])=><option key={id} value={id}>{name}</option>)}</select>
      <select className="input" aria-label="批量角色" value={character} onChange={e=>setCharacter(e.target.value)}><option value="">保留角色</option><option value="none">移除角色归属</option>{info.characters.map(role=><option key={role.id} value={role.id}>{role.name}</option>)}</select>
      <label><input type="checkbox" checked={changeTags} onChange={e=>setChangeTags(e.target.checked)} /> 修改标签</label>
      {changeTags && <input className="input" value={tags} onChange={e=>setTags(e.target.value)} aria-label="批量标签" placeholder="逗号分隔" />}
      <button className="button primary" type="submit" disabled={action.busy||(!category&&!character&&!changeTags)}>保存归类</button>
    </form><Alert value={action.error} />{status&&<p role="status">{status}</p>}
  </details>;
}
