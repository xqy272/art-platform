import { createContext, useContext, useEffect, useRef, useState } from 'react';
import type { CSSProperties, PointerEvent as ReactPointerEvent, ReactNode } from 'react';
import type { AnnotationLocation } from './annotations';
import { Button } from 'react-aria-components';
import { save, stored } from './api';
import type { Crop, Version } from './api';

type Frame = { file: string; duration_ms: number; source_pts?: unknown; pts?: unknown; anchor?: number[];
  source_index?: number; source_time_seconds?: number };
type NativeClip = { id: string; name?: string; action?: string; direction?: string; frames: Frame[]; playback: string;
  repeat?: number; anchor?: number[]; events?: Event[] };
type StageLayer = { id: string; start_frame?: number; frames?: string[]; blend?: string };
type Event = { name: string; frame: number; time_ms?: number };
const CompareContext = createContext<{
  zoom: string; background: string; setZoom: (v: string) => void; setBackground: (v: string) => void;
  playSignal: number; stopSignal: number;
} | null>(null);
export function ComparisonSettings({ children, playable = false }: { children: ReactNode; playable?: boolean }) {
  const [linked, setLinked] = useState(true);
  const [zoom, setZoom] = useState('fit');
  const [background, setBackground] = useState('dark');
  const [playSignal, setPlaySignal] = useState(0);
  const [stopSignal, setStopSignal] = useState(0);
  return <div className="comparison-settings">
    <div className="comparison-controls"><label className="checkbox-label"><input type="checkbox" checked={linked}
      onChange={(e) => setLinked(e.target.checked)} />联动背景与倍率</label>
      {playable && <div className="actions compact"><Button className="button subtle" onPress={() => setPlaySignal(performance.now())}>共同起播</Button>
        <Button className="button subtle" onPress={() => setStopSignal(performance.now())}>暂停两版</Button></div>}
      <span className="muted">动画保留各自真实时长；手动播放，不改变交付时序。</span></div>
    <CompareContext.Provider value={linked ? { zoom, background, setZoom, setBackground, playSignal, stopSignal } : null}>{children}</CompareContext.Provider>
  </div>;
}
export function MediaStage({ version, alt, overlay, onSelection, onFrameSpan, locate }: {
  version: Version; alt: string; overlay?: CSSProperties; onSelection?: (rect: Crop) => void;
  onFrameSpan?: (first: number, last: number, clip?: string) => void;
  locate?: AnnotationLocation;
}) {
  const shared = useContext(CompareContext);
  const prefsKey = 'workbench:viewer:' + version.asset_id;
  const frameKey = 'workbench:frame:' + version.id;
  const [ownZoom, ownSetZoom] = useState(stored(prefsKey + ':zoom') ?? 'fit');
  const [ownBackground, ownSetBackground] = useState(stored(prefsKey + ':background') ?? 'dark');
  const zoom = shared?.zoom ?? ownZoom;
  const background = shared?.background ?? ownBackground;
  const setZoom = shared?.setZoom ?? ownSetZoom;
  const setBackground = shared?.setBackground ?? ownSetBackground;
  const [index, setIndex] = useState(Number(stored(frameKey) ?? '0'));
  const [playing, setPlaying] = useState(stored(frameKey + ':playing') === '1');
  const [hand, setHand] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [space, setSpace] = useState(false);
  const [failed, setFailed] = useState(false);
  const [selection, setSelection] = useState<Crop | null>(null);
  const [frameStart, setFrameStart] = useState<number | null>(null);
  const [nativeTag, setNativeTag] = useState(stored(frameKey + ':native-tag') ?? '');
  const [effectLayer, setEffectLayer] = useState('all');
  const view = useRef<HTMLDivElement>(null);
  const grab = useRef<{ x: number; y: number; left: number; top: number } | null>(null);
  const start = useRef<{ x: number; y: number } | null>(null);
  const character = version.manifest?.kind === 'character';
  const nativeClips = (Array.isArray(version.manifest?.native_clips) ? version.manifest.native_clips
    : character && Array.isArray(version.manifest?.clips) ? version.manifest.clips : []) as NativeClip[];
  const selectedTag = nativeClips.find((clip) => clip.id === nativeTag) ?? (character ? nativeClips[0] : undefined);
  const frames = selectedTag?.frames ?? (Array.isArray(version.manifest?.frames) ? version.manifest.frames as Frame[] : []);
  const playback = selectedTag?.playback ?? version.manifest?.playback;
  const events = selectedTag?.events ?? (Array.isArray(version.manifest?.events) ? version.manifest.events as Event[] : []);
  const safeIndex = Math.max(0, Math.min(frames.length - 1, index));
  useEffect(() => {
    if (!locate) return;
    if (locate.kind === 'frames') {
      setPlaying(false);
      setNativeTag(locate.clip_id ?? '');
      setIndex(locate.first - 1);
      setSelection(null);
    } else setSelection(locate.kind === 'region' ? locate : null);
  }, [locate]);
  const current = frames[safeIndex];
  const effectLayers = ((version.manifest?.stages as StageLayer[] | undefined) ?? []).filter((layer) => Array.isArray(layer.frames));
  const activeLayers = effectLayers.filter((layer) => effectLayer === 'all' || layer.id === effectLayer).map((layer) => {
    const path = layer.frames?.[safeIndex - (layer.start_frame ?? 0)];
    return { ...layer, url: version.files?.find((file) => file.name === path)?.url };
  }).filter((layer) => layer.url);
  const currentUrl = current ? version.files?.find((f) => f.name === current.file)?.url ?? version.media_url : version.media_url;
  const video = version.media_kind === 'video' ? version.files?.find((f) => /\.(mp4|webm)$/i.test(f.name)) : null;
  const elapsed = frames.slice(0, safeIndex).reduce((n, frame) => n + frame.duration_ms, 0);
  const total = frames.reduce((n, frame) => n + frame.duration_ms, 0);
  const scale = zoom === 'fit' ? 1 : Number(zoom) / 100;
  useEffect(() => { save(prefsKey + ':zoom', zoom); }, [prefsKey, zoom]);
  useEffect(() => { save(prefsKey + ':background', background); }, [prefsKey, background]);
  useEffect(() => { save(frameKey, String(safeIndex)); }, [frameKey, safeIndex]);
  useEffect(() => { save(frameKey + ':playing', playing ? '1' : '0'); }, [frameKey, playing]);
  const syncedClock = useRef<number | null>(null);
  const observedPlay = useRef(shared?.playSignal);
  useEffect(() => {
    if (shared?.playSignal && shared.playSignal !== observedPlay.current && frames.length) {
      syncedClock.current = shared.playSignal; setIndex(0); setPlaying(true);
    }
    observedPlay.current = shared?.playSignal;
  }, [shared?.playSignal]);
  useEffect(() => { if (shared?.stopSignal) setPlaying(false); }, [shared?.stopSignal]);
  useEffect(() => {
    if (!playing || !frames.length || total <= 0) return;
    const boundaries = frames.reduce<number[]>((values, frame) => [...values, (values.at(-1) ?? 0) + frame.duration_ms], []);
    const initialOffset = safeIndex === frames.length - 1 ? 0 : frames.slice(0, safeIndex).reduce((n, f) => n + f.duration_ms, 0);
    const began = syncedClock.current ?? performance.now() - initialOffset;
    syncedClock.current = null;
    let frameId = 0;
    const tick = () => {
      const clock = performance.now() - began;
      const repeats = selectedTag?.repeat || (playback === 'loop' ? Infinity : 1);
      if (clock >= total * repeats) {
        setIndex(frames.length - 1); setPlaying(false); return;
      }
      const offset = clock % total;
      setIndex(Math.max(0, boundaries.findIndex((boundary) => boundary > offset)));
      frameId = requestAnimationFrame(tick);
    };
    frameId = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frameId);
  }, [playing, version.id, frames.length, total, playback, selectedTag?.id]);
  useEffect(() => {
    const stopHidden = () => { if (document.hidden) setPlaying(false); };
    document.addEventListener('visibilitychange', stopHidden);
    return () => document.removeEventListener('visibilitychange', stopHidden);
  }, []);

  const numericZoom = (value: number) => {
    setZoom(String(Math.max(25, Math.min(800, Math.round(value)))));
  };
  const point = (event: ReactPointerEvent<HTMLImageElement>) => {
    const size = event.currentTarget.getBoundingClientRect();
    return { x: Math.max(0, Math.min(version.width - 1, Math.floor((event.clientX - size.left) / size.width * version.width))),
      y: Math.max(0, Math.min(version.height - 1, Math.floor((event.clientY - size.top) / size.height * version.height))) };
  };
  const dragged = (event: ReactPointerEvent<HTMLImageElement>) => {
    const end = point(event), begin = start.current!;
    return { x: Math.min(end.x, begin.x), y: Math.min(end.y, begin.y),
      width: Math.abs(end.x - begin.x) + 1, height: Math.abs(end.y - begin.y) + 1 };
  };
  const mask = selection ? { left: selection.x / version.width * 100 + '%', top: selection.y / version.height * 100 + '%',
    width: selection.width / version.width * 100 + '%', height: selection.height / version.height * 100 + '%' } : overlay;
  return <div className="media-viewer">
    <div className={'stage viewer-viewport background-' + background + (dragging ? ' dragging' : '') + (hand || space ? ' hand' : '')}
      ref={view} tabIndex={0} aria-label={'画面：' + alt}
      onKeyDown={(e) => {
        if (e.target !== view.current) return;
        if (e.code === 'Space') {
          e.preventDefault();
          if (frames.length && !e.repeat) setPlaying((v) => !v);
          else if (!frames.length) setSpace(true);
        }
      }} onKeyUp={(e) => { if (e.code === 'Space') setSpace(false); }} onBlur={() => setSpace(false)}
      onWheel={(e) => {
        if (e.ctrlKey && document.activeElement === view.current) {
          e.preventDefault(); numericZoom((zoom === 'fit' ? 100 : Number(zoom)) + (e.deltaY < 0 ? 25 : -25));
        }
      }} onPointerDown={(e) => {
        if (!(hand || space || e.button === 1) || !view.current) return;
        e.preventDefault(); view.current.focus(); view.current.setPointerCapture(e.pointerId);
        grab.current = { x: e.clientX, y: e.clientY, left: view.current.scrollLeft, top: view.current.scrollTop };
        setDragging(true);
      }} onPointerMove={(e) => {
        if (grab.current && view.current) {
          view.current.scrollLeft = grab.current.left - (e.clientX - grab.current.x);
          view.current.scrollTop = grab.current.top - (e.clientY - grab.current.y);
        }
      }} onPointerUp={() => { grab.current = null; setDragging(false); }} onPointerCancel={() => { grab.current = null; setDragging(false); }}>
      {video ? <video controls muted preload="metadata" src={video.url} aria-label={alt}
        onLoadedMetadata={(e) => { e.currentTarget.currentTime = Number(stored(frameKey) ?? '0'); }}
        onTimeUpdate={(e) => save(frameKey, String(e.currentTarget.currentTime))} />
        : <div className={'image-frame' + (zoom === 'fit' ? '' : ' native-size')}>
          <img src={currentUrl} alt={alt} draggable={false} onError={() => setFailed(true)} onLoad={() => setFailed(false)}
            className={onSelection && !hand && !space ? 'drawable' : undefined}
            onPointerDown={(event) => {
              if (!onSelection || hand || space || event.button !== 0) return;
              event.preventDefault(); start.current = point(event);
              event.currentTarget.setPointerCapture(event.pointerId);
              setSelection(dragged(event));
            }}
            onPointerMove={(event) => { if (start.current) setSelection(dragged(event)); }}
            onPointerUp={(event) => {
              if (!start.current) return;
              onSelection?.(dragged(event)); start.current = null; setSelection(null);
            }}
            onPointerCancel={() => { start.current = null; setSelection(null); }}
            style={zoom === 'fit' ? { imageRendering: version.manifest?.pixel ? 'pixelated' : undefined,
              opacity: effectLayers.length ? 0 : 1 } : {
            width: version.width * scale, height: version.height * scale, maxWidth: 'none', maxHeight: 'none',
            imageRendering: version.manifest?.pixel ? 'pixelated' : undefined, opacity: effectLayers.length ? 0 : 1,
          }} />{activeLayers.map((layer) => <img key={layer.id} src={layer.url} className="effect-layer-preview" aria-hidden="true" alt=""
            style={{ mixBlendMode: layer.blend === 'add' ? 'plus-lighter' : 'normal' }} />)}
          {mask && <span className="selection" aria-hidden="true" style={mask} />}
        </div>}
    </div>
    {failed && <div className="alert" role="status">此版本的文件暂时不可读。版本、原尺寸和来源记录仍保留。
      <Button className="button subtle" onPress={() => { setFailed(false); const img = view.current?.querySelector('img'); if (img) img.src = currentUrl + '?retry=' + Date.now(); }}>重新读取原文件</Button></div>}
    <div className="viewer-tools">
      <label className="sr-only" htmlFor={'zoom-' + version.id}>画面缩放</label>
      <select id={'zoom-' + version.id} className="input" aria-label="画面缩放" value={zoom} onChange={(e) => setZoom(e.target.value)}>
        <option value="fit">适合窗口</option>
        {![100, 200, 400].map(String).includes(zoom) && zoom !== 'fit' && <option value={zoom}>{zoom}%</option>}
        <option value="100">100% 原尺寸</option><option value="200">200%</option><option value="400">400%</option>
      </select>
      <select className="input" aria-label="检查背景" value={background} onChange={(e) => setBackground(e.target.value)}>
        <option value="dark">深色背景</option><option value="light">浅色背景</option><option value="checker">透明棋盘</option>
        <option value="texture">纹理背景</option>
      </select>
      <Button className="button subtle" aria-pressed={hand} onPress={() => setHand(!hand)}>平移</Button>
      <Button className="button subtle" onPress={() => { setZoom('fit'); view.current?.scrollTo(0, 0); }}>居中</Button>
      {!!effectLayers.length && <select className="input" aria-label="查看特效阶段" value={effectLayer} onChange={(e) => setEffectLayer(e.target.value)}>
        <option value="all">按各层混合</option>{effectLayers.map((s) => <option key={s.id} value={s.id}>{s.id} · {s.blend === 'add' ? '加色' : '普通'}</option>)}
      </select>}
    </div>
    {frames.length > 0 && <div className="timeline">
      {!!nativeClips.length && <label className="field-label">{character ? '角色动作与方向' : '原生动作标签'}<select className="input" value={selectedTag?.id ?? nativeTag}
        onChange={(e) => { setPlaying(false); setIndex(0); setNativeTag(e.target.value); save(frameKey + ':native-tag', e.target.value); }}>
        {!character && <option value="">全幅原始帧</option>}{nativeClips.map((c) => <option key={c.id} value={c.id}>{c.name ?? ([c.action, c.direction].filter(Boolean).join(' · ') || c.id)}</option>)}
      </select></label>}
      <div className="between"><div className="actions compact">
        <Button className="button secondary" aria-label="上一帧" isDisabled={safeIndex === 0}
          onPress={() => { setPlaying(false); setIndex(safeIndex - 1); }}>‹</Button>
        <Button className="button secondary" onPress={() => setPlaying(!playing)}>{playing ? '暂停' : '播放'}</Button>
        <Button className="button secondary" aria-label="下一帧" isDisabled={safeIndex === frames.length - 1}
          onPress={() => { setPlaying(false); setIndex(safeIndex + 1); }}>›</Button></div>
        <span>{safeIndex + 1} / {frames.length} 帧 · {elapsed} / {total} ms · {playback === 'loop' ? '循环' : '单次'}
          {current?.source_index !== undefined && ' · 原帧 ' + (current.source_index + 1)}</span></div>
      <input type="range" aria-label="序列帧" min={0} max={frames.length - 1} step={1} value={safeIndex}
        onChange={(e) => { setPlaying(false); setIndex(Number(e.target.value)); }} />
      {onFrameSpan && <div className="actions compact">
        <Button className="button subtle" onPress={() => { setPlaying(false); setFrameStart(safeIndex + 1); onFrameSpan(safeIndex + 1, safeIndex + 1, selectedTag?.id); }}>设为开始帧</Button>
        <Button className="button subtle" onPress={() => { setPlaying(false); onFrameSpan(Math.min(frameStart ?? 1, safeIndex + 1), Math.max(frameStart ?? 1, safeIndex + 1), selectedTag?.id); }}>设为结束帧</Button>
      </div>}
      {events.filter((event) => event.frame === safeIndex).map((event) => <span className="badge" key={event.name + event.frame}>事件：{event.name}</span>)}
      {typeof current?.source_time_seconds === 'number' && <p className="muted">原片 {current.source_time_seconds.toFixed(3)} s · PTS {String(current.source_pts)}</p>}
      {Array.isArray(current?.anchor ?? selectedTag?.anchor ?? version.manifest?.anchor) && <p className="muted">锚点：{JSON.stringify(current?.anchor ?? selectedTag?.anchor ?? version.manifest?.anchor)}</p>}
    </div>}
  </div>;
}
