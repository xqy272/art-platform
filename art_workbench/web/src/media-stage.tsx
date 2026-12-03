import { createContext, useContext, useEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties, PointerEvent as ReactPointerEvent, ReactNode } from 'react';
import type { AnnotationLocation } from './annotations';
import { Button } from 'react-aria-components';
import { save, stored } from './api';
import type { Crop, Version } from './api';
import { Icon } from './ui';

type Frame = { file: string; duration_ms: number; source_pts?: unknown; pts?: unknown; anchor?: number[];
  source_index?: number; source_time_seconds?: number };
type NativeClip = { id: string; name?: string; action?: string; direction?: string; frames: Frame[]; playback: string;
  repeat?: number; anchor?: number[]; events?: Event[] };
type StageLayer = { id: string; start_frame?: number; frames?: string[]; blend?: string };
type Event = { name: string; frame: number; time_ms?: number };
type CanvasPosition = { version: string; x: number; y: number };
const CompareContext = createContext<{
  zoom: string; background: string; setZoom: (v: string) => void; setBackground: (v: string) => void;
  playSignal: number; stopSignal: number; centerSignal: number;
  pan?: CanvasPosition; setPan?: (position: CanvasPosition) => void;
} | null>(null);
type Size = { width: number; height: number };

function ViewerFields({ zoom, background, setZoom, setBackground }: {
  zoom: string; background: string; setZoom: (v: string) => void; setBackground: (v: string) => void;
}) {
  return <><select className="input" aria-label="画面缩放" value={zoom} onChange={e => setZoom(e.target.value)}>
    <option value="fit">适合窗口</option>
    {![100, 200, 400].map(String).includes(zoom) && zoom !== 'fit' && <option value={zoom}>{zoom}%</option>}
    <option value="100">100% 原尺寸</option><option value="200">200%</option><option value="400">400%</option>
  </select><select className="input" aria-label="检查背景" value={background} onChange={e => setBackground(e.target.value)}>
    <option value="neutral">中性灰</option><option value="dark">深色背景</option><option value="light">浅色背景</option>
    <option value="checker">透明棋盘</option><option value="texture">纹理背景</option>
  </select></>;
}

export function ComparisonSettings({ children, controls, scope, comparable, playable }: {
  children: ReactNode; controls: ReactNode; scope: string; comparable: boolean; playable: boolean;
}) {
  const key = 'workbench:review-canvas:' + scope;
  const [linked, setLinked] = useState(true);
  const [zoom, setZoom] = useState(() => stored(key + ':zoom') ?? 'fit');
  const [background, setBackground] = useState(() => stored(key + ':background') ?? 'neutral');
  const [playSignal, setPlaySignal] = useState(0);
  const [stopSignal, setStopSignal] = useState(0);
  const [centerSignal, setCenterSignal] = useState(0);
  const [pan, setPan] = useState<CanvasPosition>();
  const shared = !comparable || linked;
  useEffect(() => { save(key + ':zoom', zoom); save(key + ':background', background); }, [key, zoom, background]);
  return <div className="comparison-settings">
    <div className="comparison-controls"><div className="review-control-group">{controls}
      {comparable && <label className="checkbox-label"><input type="checkbox" checked={linked}
        onChange={e => setLinked(e.target.checked)} />联动视图</label>}
      {playable && linked && <><Button className="button icon" aria-label="共同起播" data-tip="共同起播" onPress={() => setPlaySignal(performance.now())}><Icon name="play" /></Button>
        <Button className="button icon" aria-label="暂停两版" data-tip="暂停两版" onPress={() => setStopSignal(performance.now())}><Icon name="pause" /></Button></>}
    </div>{shared && <div className="review-control-group">
      <ViewerFields {...{ zoom, background, setZoom, setBackground }} />
      <Button className="button icon" data-tip="居中" aria-label="居中" onPress={() => { setZoom('fit'); setPan(undefined); setCenterSignal(performance.now()); }}><Icon name="crop" /></Button>
    </div>}</div>
    <CompareContext.Provider value={shared ? { zoom, background, setZoom, setBackground, playSignal, stopSignal, centerSignal,
      pan: comparable ? pan : undefined, setPan: comparable ? setPan : undefined } : null}>{children}</CompareContext.Provider>
  </div>;
}

export function MediaStage({ version, alt, overlay, onSelection, onFrameSpan, locate, review = false, fitBounds }: {
  version: Version; alt: string; overlay?: CSSProperties; onSelection?: (rect: Crop) => void;
  onFrameSpan?: (first: number, last: number, clip?: string) => void;
  locate?: AnnotationLocation; review?: boolean; fitBounds?: Size;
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
  const [viewport, setViewport] = useState<Size>();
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
  const track = useMemo(() => {
    let duration = 0;
    return frames.map(frame => ({ start: duration, end: duration += frame.duration_ms }));
  }, [frames]);
  const files = useMemo(() => new Map(version.files?.map(file => [file.name, file.url])), [version.files]);
  const clipId = selectedTag?.id;
  const frameLabel = (index: number) => `第 ${index + 1} 帧 · ${track[index].start} ms`;
  const goFrame = (next: number) => { setPlaying(false); setIndex(Math.max(0, Math.min(frames.length - 1, next))); };
  useEffect(() => {
    if (!review || !view.current) return;
    const observer = new ResizeObserver(([entry]) => setViewport({ width: entry.contentRect.width, height: entry.contentRect.height }));
    observer.observe(view.current);
    return () => observer.disconnect();
  }, [review]);
  useEffect(() => { if (shared?.centerSignal) view.current?.scrollTo(0, 0); }, [shared?.centerSignal]);
  useEffect(() => {
    const viewBox = view.current, pan = shared?.pan;
    if (!viewBox || !pan || pan.version === version.id) return;
    viewBox.scrollTo(pan.x * (viewBox.scrollWidth - viewBox.clientWidth), pan.y * (viewBox.scrollHeight - viewBox.clientHeight));
  }, [shared?.pan, version.id]);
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
    return { ...layer, url: path ? files.get(path) : undefined };
  }).filter((layer) => layer.url);
  const currentUrl = current ? files.get(current.file) ?? version.media_url : version.media_url;
  const video = version.media_kind === 'video' ? version.files?.find((f) => /\.(mp4|webm)$/i.test(f.name)) : null;
  const elapsed = track[safeIndex]?.start ?? 0;
  const total = track.at(-1)?.end ?? 0;
  const bounds = (shared && fitBounds) || version;
  const fitRatio = viewport?.width && viewport.height ? Math.min(viewport.width / bounds.width, viewport.height / bounds.height, 10) : 1;
  const pixelArt = !!version.manifest?.pixel || (review && version.width <= 128 && version.height <= 128);
  const fittedScale = pixelArt && fitRatio > 1 ? Math.floor(fitRatio) : fitRatio;
  const scale = zoom === 'fit' ? (review ? fittedScale : 1) : Number(zoom) / 100;
  useEffect(() => { if (!shared) { save(prefsKey + ':zoom', zoom); save(prefsKey + ':background', background); } }, [prefsKey, zoom, background, !!shared]);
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
    const initialOffset = safeIndex === frames.length - 1 ? 0 : elapsed;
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
      setIndex(Math.max(0, track.findIndex(frame => frame.end > offset)));
      frameId = requestAnimationFrame(tick);
    };
    frameId = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frameId);
  }, [playing, version.id, frames.length, total, playback, clipId, shared?.playSignal]);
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
  const visibleFrames = review && frames.length > 0 ? frames.slice(Math.floor(safeIndex / 12) * 12, Math.floor(safeIndex / 12) * 12 + 12) : [];
  const filmstripRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const strip = filmstripRef.current;
    const current = strip?.querySelector<HTMLElement>('[aria-pressed="true"]');
    if (!strip || !current) return;
    if (current.offsetLeft < strip.scrollLeft) strip.scrollLeft = current.offsetLeft;
    else if (current.offsetLeft + current.offsetWidth > strip.scrollLeft + strip.clientWidth) {
      strip.scrollLeft = current.offsetLeft + current.offsetWidth - strip.clientWidth;
    }
  }, [safeIndex, clipId]);
  return <div className="media-viewer" data-review={review || undefined}>
    <div className={'stage viewer-viewport background-' + background + (dragging ? ' dragging' : '') + (hand || space ? ' hand' : '')}
      ref={view} tabIndex={0} aria-label={'画面：' + alt}
      onKeyDown={(e) => {
        if (e.target !== view.current) return;
        if (e.code === 'Space') {
          e.preventDefault();
          if (frames.length && !e.repeat) setPlaying((v) => !v);
          else if (!frames.length) setSpace(true);
        }
        if (frames.length && ['ArrowLeft', 'ArrowRight'].includes(e.key)) {
          e.preventDefault(); goFrame(safeIndex + (e.key === 'ArrowLeft' ? -1 : 1));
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
          const viewBox = view.current;
          viewBox.scrollLeft = grab.current.left - (e.clientX - grab.current.x);
          viewBox.scrollTop = grab.current.top - (e.clientY - grab.current.y);
          shared?.setPan?.({ version: version.id, x: viewBox.scrollLeft / Math.max(viewBox.scrollWidth - viewBox.clientWidth, 1),
            y: viewBox.scrollTop / Math.max(viewBox.scrollHeight - viewBox.clientHeight, 1) });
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
            style={zoom === 'fit' && !review ? { imageRendering: pixelArt ? 'pixelated' : undefined,
              opacity: effectLayers.length ? 0 : 1 } : {
            width: version.width * scale, height: version.height * scale, maxWidth: 'none', maxHeight: 'none',
            imageRendering: pixelArt ? 'pixelated' : undefined, opacity: effectLayers.length ? 0 : 1,
          }} />{activeLayers.map((layer) => <img key={layer.id} src={layer.url} className="effect-layer-preview" aria-hidden="true" alt=""
            style={{ mixBlendMode: layer.blend === 'add' ? 'plus-lighter' : 'normal' }} />)}
          {mask && <span className="selection" aria-hidden="true" style={mask} />}
        </div>}
    </div>
    {failed && <div className="alert" role="status">此版本的文件暂时不可读。版本、原尺寸和来源记录仍保留。
      <Button className="button subtle" onPress={() => { setFailed(false); const img = view.current?.querySelector('img'); if (img) img.src = currentUrl + '?retry=' + Date.now(); }}>重新读取原文件</Button></div>}
    <div className="viewer-tools">
      {!shared && <ViewerFields {...{ zoom, background, setZoom, setBackground }} />}
      <Button className="button subtle" aria-pressed={hand} onPress={() => setHand(!hand)}>平移</Button>
      {!shared && <Button className="button subtle" onPress={() => { setZoom('fit'); view.current?.scrollTo(0, 0); }}>居中</Button>}
      {!!effectLayers.length && <select className="input" aria-label="查看特效阶段" value={effectLayer} onChange={(e) => setEffectLayer(e.target.value)}>
        <option value="all">按各层混合</option>{effectLayers.map((s) => <option key={s.id} value={s.id}>{s.id} · {s.blend === 'add' ? '加色' : '普通'}</option>)}
      </select>}
    </div>
    {frames.length > 0 && <div className="timeline">
      {!!nativeClips.length && <label className="field-label">{character ? '角色动作与方向' : '原生动作标签'}<select className="input" value={selectedTag?.id ?? nativeTag}
        onChange={(e) => { setPlaying(false); setIndex(0); setNativeTag(e.target.value); save(frameKey + ':native-tag', e.target.value); }}>
        {!character && <option value="">全幅原始帧</option>}{nativeClips.map((c) => <option key={c.id} value={c.id}>{c.name ?? ([c.action, c.direction].filter(Boolean).join(' · ') || c.id)}</option>)}
      </select></label>}
      <div className="between timeline-transport"><div className="actions compact">
        <Button className="button secondary" aria-label="上一帧" isDisabled={safeIndex === 0}
          onPress={() => goFrame(safeIndex - 1)}>‹</Button>
        <Button className="button secondary" onPress={() => setPlaying(!playing)}><Icon name={playing ? 'pause' : 'play'} />{playing ? '暂停' : '播放'}</Button>
        <Button className="button secondary" aria-label="下一帧" isDisabled={safeIndex === frames.length - 1}
          onPress={() => goFrame(safeIndex + 1)}>›</Button></div>
        <span>{safeIndex + 1} / {frames.length} 帧 · {elapsed} / {total} ms · {playback === 'loop' ? '循环' : '单次'}
          {current?.source_index !== undefined && ' · 原帧 ' + (current.source_index + 1)}</span></div>
      <input type="range" aria-label="序列帧" min={0} max={frames.length - 1} step={1} value={safeIndex}
        onChange={e => goFrame(Number(e.target.value))} />
      {!!visibleFrames.length && <div className="filmstrip" role="group" aria-label="逐帧缩略图" ref={filmstripRef}>
        {visibleFrames.map((frame, position) => {
          const index = Math.floor(safeIndex / 12) * 12 + position;
          const hasEvent = events.some(event => event.frame === index);
          return <Button className="film-frame" key={frame.file + ':' + index} aria-label={frameLabel(index)} aria-pressed={safeIndex === index}
            aria-description={`持续 ${frame.duration_ms} ms`} onPress={() => goFrame(index)}>
            <span className="film-frame-preview art-thumbnail" style={{ backgroundImage: `url(${JSON.stringify(files.get(frame.file) ?? version.media_url)})` }} />
            <span className="film-frame-number">{String(index + 1).padStart(2, '0')}{hasEvent && <i title="事件" />}</span>
          </Button>;
        })}
      </div>}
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
