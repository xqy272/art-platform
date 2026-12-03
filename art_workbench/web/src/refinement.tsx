import { useState } from 'react';
import { Button } from 'react-aria-components';
import { save, stored, write } from './api';
import type { Asset, Crop, Snapshot, Version } from './api';
import { href } from './navigation';
import { Alert, useAction } from './ui';
import { MediaStage } from './media-stage';

type Frame = { file: string; duration_ms: number };
type Clip = { id: string; action: string; direction: string; frames: Frame[] };
type Unit = { id: string; file?: string; frames?: string[]; previews?: string[]; state?: string };
type Draft = { operation: string; target: string; first: number; last: number; feather: number; brightness: number;
  contrast: number; saturation: number; duration: number; color: string; replacement: string;
  mask: string; cells: { x: number; y: number; tile: number }; applyRegion: boolean; palette: string };
type Receipt = { id: string; recipe_hash: string; preview_url: string;
  report: { files: Record<string, string>; metadata: { refinement?: { changed_files?: string[]; unchanged_files?: Record<string, string> } } } };

export function Refinement({ snapshot, asset, version, rect, frameSpan, setFrameSpan, refresh }: {
  snapshot: Snapshot; asset: Asset; version: Version; rect: Crop; frameSpan?: { first: number; last: number };
  setFrameSpan: (span: { first: number; last: number }) => void; refresh: () => Promise<unknown>;
}) {
  const manifest = version.manifest ?? {}, kind = String(manifest.kind ?? version.media_kind ?? 'image');
  const clips = Array.isArray(manifest.clips) ? manifest.clips as Clip[] : [];
  const units: Unit[] = kind === 'ui' ? ((manifest.states as Unit[] | undefined) ?? []).map((s) => ({ ...s, id: s.state! }))
    : kind === 'parallax' ? manifest.layers as Unit[] : kind === 'effect' ? manifest.stages as Unit[]
      : kind === 'tilemap' ? manifest.map_layers as Unit[] : [];
  const frames = Array.isArray(manifest.frames) ? manifest.frames as Frame[] : [];
  const key = 'workbench:refinement:' + snapshot.cursor.store_epoch + ':' + version.id;
  const [draft, setDraft] = useState<Draft>(() => {
    const initial = { operation: kind === 'effect' ? 'stage_recipe' : kind === 'tilemap' ? 'paint_cells' : 'adjust',
      target: clips[0]?.id ?? units?.[0]?.id ?? '', first: 1, last: clips[0]?.frames.length ?? (frames.length || 1),
      feather: 0, brightness: 1.15, contrast: 1, saturation: 1, duration: 120, color: '#efb76d',
      replacement: '', mask: '', cells: { x: 0, y: 0, tile: 0 }, applyRegion: false,
      palette: '#191b31 #76548d #d19d70 #f9dfad' };
    try { return { ...initial, ...JSON.parse(stored(key) ?? '{}') }; } catch { return initial; }
  });
  const [preview, setPreview] = useState<Receipt | null>(null);
  const [previewStamp, setPreviewStamp] = useState('');
  const [candidate, setCandidate] = useState('');
  const [showPlayer, setShowPlayer] = useState(false);
  const action = useAction();
  const update = (patch: Partial<Draft>) => setDraft((old) => {
    const next = { ...old, ...patch }; save(key, JSON.stringify(next)); return next;
  });
  const selected = units?.find((unit) => unit.id === draft.target);
  const clip = clips.find((c) => c.id === draft.target);
  const targetImage = version.files?.find((file) => file.name === (selected?.previews?.[0] ?? selected?.file));
  const frameCount = clip?.frames.length ?? frames.length;
  const span = (!clip && frameSpan) || { first: draft.first, last: draft.last };
  const region = draft.applyRegion ? { region: rect, feather: draft.feather } : {};
  const scope = clips.length ? { kind: 'clip', clip_id: draft.target, ...span, ...region }
    : kind === 'ui' ? { kind: 'state', state: draft.target }
      : kind === 'parallax' ? { kind: 'layer', layer_id: draft.target }
        : kind === 'effect' ? { kind: 'stage', stage_id: draft.target }
          : kind === 'tilemap' ? { kind: 'cells', layer_id: draft.target, cells: [draft.cells] }
            : frameCount && kind !== 'video' ? { kind: 'frames', ...span, ...region } : { kind: 'image', ...region };
  const settings = draft.operation === 'adjust' ? { brightness: draft.brightness, contrast: draft.contrast, saturation: draft.saturation }
    : draft.operation === 'retime' ? { duration_ms: draft.duration }
      : draft.operation === 'stage_recipe' ? { color: draft.color }
        : draft.operation === 'chroma' ? { key: 'green', threshold: 50, softness: 20, despill: 1 }
          : draft.operation === 'pixelize' ? { width: version.width, height: version.height,
            palette: draft.palette.trim().split(/[\s,，]+/) } : {};
  const refs = [...(draft.operation === 'replace' && draft.replacement ? [{ role: 'edited', version_id: draft.replacement }] : []),
    ...(draft.mask && draft.applyRegion ? [{ role: 'mask', purpose: 'mask', version_id: draft.mask }] : [])];
  const recipe = { base_version_id: version.id, scope, operation: draft.operation, settings, refs };
  const stamp = JSON.stringify(recipe);
  const current = preview && stamp === previewStamp;
  const options = snapshot.assets.flatMap((a) => a.versions.map((v) =>
    <option key={v.id} value={v.id}>{a.name} · {v.id.slice(-6)}</option>));
  const numeric = (label: string, value: number, apply: (value: number) => void, min: number, max: number, step = 1) =>
    <label className="field-label">{label}<input className="input" type="number" value={value} min={min} max={max} step={step}
      onChange={(e) => { if (Number.isFinite(e.target.valueAsNumber)) apply(e.target.valueAsNumber); }} /></label>;
  if (kind === 'video') return <div className="refinement-controls"><h2>按时间处理视频</h2>
    <p>视频保持原片时间基准。先选择真实时间片段抽帧，再对稳定帧段精修。</p>
    <a className="button secondary" href={href({ project: snapshot.project.id, view: 'work', query: 'video.extract@1', version: version.id })}>按时间抽帧</a></div>;
  return <details className="refinement-controls" open={kind !== 'image' && kind !== 'pixel_image' || undefined}>
    <summary>按范围调色、替换或调整时序</summary>
    <p className="muted">固定基底 · {version.id.slice(-8)} · 当前采用 {asset.adoption.version_id?.slice(-8) ?? '无'}</p>
    {clips.length > 0 && <label className="field-label">动作与方向<select className="input" value={draft.target}
      onChange={(e) => update({ target: e.target.value, first: 1, last: clips.find((c) => c.id === e.target.value)!.frames.length })}>
      {clips.map((c) => <option key={c.id} value={c.id}>{c.action} · {c.direction}</option>)}</select></label>}
    {!!units?.length && <label className="field-label">加工目标<select className="input" value={draft.target}
      onChange={(e) => update({ target: e.target.value })}>{units.map((u) => <option key={u.id}>{u.id}</option>)}</select></label>}
    {!!frameCount && <><div className="fields">
      {numeric('开始帧（从 1 计）', span.first, (first) => clip ? update({ first }) : setFrameSpan({ ...span, first }), 1, frameCount)}
      {numeric('结束帧（含该帧）', span.last, (last) => clip ? update({ last }) : setFrameSpan({ ...span, last }), span.first, frameCount)}
    </div>{clip && <Button className="button secondary" onPress={() => setShowPlayer(!showPlayer)}>选择动作帧</Button>}
      {showPlayer && clip && <MediaStage version={{ ...version, id: version.id + ':' + clip.id,
        manifest: { ...manifest, ...clip } }} alt={clip.action + ' · ' + clip.direction} onFrameSpan={(first, last) => update({ first, last })} />}</>}
    {targetImage && <img className="refinement-thumb" src={targetImage.url} alt={'范围 ' + selected?.id} />}
    {!['effect', 'tilemap'].includes(kind) && <label className="field-label">精修工序<select className="input" value={draft.operation}
      onChange={(e) => update({ operation: e.target.value })}>
      <option value="adjust">调整色彩</option><option value="replace">替换为另一版本</option><option value="chroma">去绿底</option>
      {['image', 'pixel', 'pixel_image'].includes(kind) && <option value="pixelize">按显式色板量化</option>}
      {!!frameCount && <option value="retime">改变指定帧时长</option>}</select></label>}
    {draft.operation === 'adjust' && <div className="fields">
      {numeric('亮度倍率', draft.brightness, (brightness) => update({ brightness }), .1, 3, .05)}
      {numeric('对比倍率', draft.contrast, (contrast) => update({ contrast }), .1, 3, .05)}
      {numeric('饱和倍率', draft.saturation, (saturation) => update({ saturation }), 0, 3, .05)}
    </div>}
    {draft.operation === 'retime' && numeric('新帧时长（毫秒）', draft.duration, (duration) => update({ duration }), 11, 10000)}
    {draft.operation === 'pixelize' && <label className="field-label">目标色板（空格分隔）<input className="input"
      value={draft.palette} onChange={(e) => update({ palette: e.target.value })} /></label>}
    {draft.operation === 'stage_recipe' && <label className="field-label">所选阶段颜色<input type="color" value={draft.color}
      onChange={(e) => update({ color: e.target.value })} /></label>}
    {draft.operation === 'paint_cells' && <div className="fields">
      {numeric('单元 X', draft.cells.x, (x) => update({ cells: { ...draft.cells, x } }), 0, 255)}
      {numeric('单元 Y', draft.cells.y, (y) => update({ cells: { ...draft.cells, y } }), 0, 255)}
      {numeric('图块索引', draft.cells.tile, (tile) => update({ cells: { ...draft.cells, tile } }), -1, 65534)}
    </div>}
    {draft.operation === 'replace' && <label className="field-label">确切替换版本<select className="input" value={draft.replacement}
      onChange={(e) => update({ replacement: e.target.value })}><option value="">选择同尺寸的版本</option>{options}</select></label>}
    {!['ui', 'parallax', 'effect', 'tilemap'].includes(kind) && draft.operation !== 'retime' &&
      <><label className="checkbox-label"><input type="checkbox" checked={draft.applyRegion}
        onChange={(e) => update({ applyRegion: e.target.checked })} />把画布选择作为加工范围</label>
        {draft.applyRegion && <>{numeric('选区内部羽化（px）', draft.feather, (feather) => update({ feather }), 0, 64)}
          <label className="field-label">额外可写蒙版<select className="input" value={draft.mask}
            onChange={(e) => update({ mask: e.target.value })}><option value="">只用画布选区</option>{options}</select></label>
          <p className="muted">范围：{rect.x}, {rect.y} · {rect.width} × {rect.height}，范围外保留 RGBA。</p></>}</>}
    <div className="actions compact">
      <Button className="button secondary" isDisabled={action.busy} onPress={() => void action.run(async () => {
        setPreview(await write<Receipt>('/projects/' + snapshot.project.id + '/refinements/preview', recipe));
        setPreviewStamp(stamp); setCandidate('');
      })}>{action.busy ? '正在处理…' : '预览这个配方'}</Button>
      <Button className="button primary" isDisabled={!current || action.busy} onPress={() => void action.run(async () => {
        const receipt = await write<{ id: string }>('/refinements/' + preview!.id + '/submit', { recipe, recipe_hash: preview!.recipe_hash });
        setCandidate(receipt.id); await refresh();
      })}>按预览生成候选</Button>
    </div>
    {preview && <div className="refinement-preview"><p>{current ? '实际预览 · 尚未采用' : '参数已变化 · 请重新预览'}</p>
      <img src={preview.preview_url} alt="精修实际预览" />
      <p>{Object.keys(preview.report.metadata.refinement?.unchanged_files ?? {}).length} 份文件保持相同</p></div>}
    {candidate && <a className="button secondary" href={href({ project: snapshot.project.id, view: 'work', message: candidate })}>查看此精修工作</a>}
    <Alert value={action.error} />
  </details>;
}
