import { useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { readable } from './api';

export type IconName = 'back' | 'plus' | 'library' | 'work' | 'delivery' | 'crop' | 'half' | 'check' | 'chat' | 'reference' | 'home' | 'settings' | 'search' | 'close' | 'send' | 'copy' | 'edit' | 'branch' | 'quote' | 'more'
  | 'folder' | 'brand' | 'chevron' | 'arrow' | 'upload' | 'grid' | 'list' | 'panel' | 'left-panel' | 'clock' | 'layers' | 'play' | 'pause' | 'film' | 'compare' | 'archive';
const paths: Record<IconName, ReactNode> = {
  copy: <><rect x="6" y="6" width="9" height="9" rx="1" /><path d="M12 6V3H3v9h3" /></>,
  edit: <><path d="m3 12 9-9 3 3-9 9H3zM10 5l3 3" /></>,
  branch: <><circle cx="5" cy="3" r="1.5" /><circle cx="5" cy="15" r="1.5" /><circle cx="14" cy="4" r="1.5" /><path d="M5 5v8m0-4c7 0 9-1 9-3" /></>,
  quote: <path d="M3 5h5v5H5l-2 3V5Zm8 0h5v5h-3l-2 3V5Z" />,
  more: <><circle cx="3" cy="9" r="1" /><circle cx="9" cy="9" r="1" /><circle cx="15" cy="9" r="1" /></>,
  back: <path d="m11 4-5 5 5 5M6 9h9" />,
  plus: <path d="M9 3v12M3 9h12" />,
  library: <><rect x="2.5" y="3" width="13" height="12" rx="2" /><path d="m3 13 4-4 3 3 2-2 3 3" /><circle cx="11.5" cy="7" r="1" /></>,
  work: <><path d="M3 9h3l2-4 2.5 8 2-4H15" /><rect x="2" y="2.5" width="14" height="13" rx="2" /></>,
  delivery: <path d="M9 2.5v8m-3-3 3 3 3-3M3 11v4h12v-4" />,
  crop: <path d="M5 2v11h11M2 5h11v11" />,
  half: <><circle cx="9" cy="9" r="6" /><path d="M9 3a6 6 0 0 1 0 12z" fill="currentColor" /></>,
  check: <path d="m4 9 3 3 7-7" />,
  chat: <path d="M4 3h10a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2H7l-4 3V5a2 2 0 0 1 1-2Z" />,
  reference: <><path d="M3 2.5h11v13l-5.5-3-5.5 3Z" /><path d="M6 6h5M6 9h5" /></>,
  home: <><path d="m2 8 7-6 7 6M4 7v9h10V7" /><path d="M7 16v-6h4v6" /></>,
  settings: <><circle cx="9" cy="9" r="3" /><path d="m7 2 .5 1.5h3L11 2l2 1 1 2-1 1v5l1 1-1 2-2 1-.5-1.5h-3L7 15l-2-1-1-2 1-1V6L4 5l1-2Z" /></>,
  search: <><circle cx="7.7" cy="7.7" r="5" /><path d="m11.5 11.5 4 4" /></>,
  close: <path d="m4 4 10 10M14 4 4 14" />,
  send: <path d="m2 3 14 6-14 6 3-6-3-6m3 6h11" />,
  folder: <path d="M2 5a1.5 1.5 0 0 1 1.5-1.5h3l2 2h6A1.5 1.5 0 0 1 16 7v6.5a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 2 13.5z" />,
  brand: <><path d="M4 2.5H2.5V6m11.5-3.5h1.5V6M2.5 12v3.5H6m9.5-3.5v3.5H12" /><path d="m9 5 1.4 2.6L13 9l-2.6 1.4L9 13l-1.4-2.6L5 9l2.6-1.4z" fill="currentColor" /></>,
  chevron: <path d="m7 4.5 4.5 4.5L7 13.5" />,
  arrow: <path d="M2.5 9h12m-5-4.5L14 9l-4.5 4.5" />,
  upload: <path d="M9 12V3m-3.5 3.5L9 3l3.5 3.5M3 10.5v4h12v-4" />,
  grid: <><rect x="2.5" y="2.5" width="5" height="5" rx=".8" /><rect x="10.5" y="2.5" width="5" height="5" rx=".8" /><rect x="2.5" y="10.5" width="5" height="5" rx=".8" /><rect x="10.5" y="10.5" width="5" height="5" rx=".8" /></>,
  list: <path d="M6 4h9M6 9h9m-9 5h9M2.5 4h.4m-.4 5h.4m-.4 5h.4" />,
  panel: <><rect x="2.5" y="3" width="13" height="12" rx="1.6" /><path d="M10.5 3v12" /></>,
  'left-panel': <><rect x="2.5" y="3" width="13" height="12" rx="1.6" /><path d="M7.5 3v12" /></>,
  clock: <><circle cx="9" cy="9" r="6.5" /><path d="M9 5.4V9l2.5 1.5" /></>,
  layers: <path d="m2.5 6 6.5-3.5L15.5 6 9 9.5 2.5 6Zm0 3.7L9 13l6.5-3.3m-13 3.5L9 16.5l6.5-3.3" />,
  play: <path d="m6.5 4.5 7 4.5-7 4.5z" fill="currentColor" />,
  pause: <path d="M6.5 4.5v9m5-9v9" strokeWidth="2" />,
  film: <><rect x="2.5" y="3" width="13" height="12" rx="1.4" /><path d="M6 3v12m6-12v12M3 9h3m6 0h3" /></>,
  compare: <><rect x="2.5" y="3.5" width="13" height="11" rx="1.4" /><path d="M9 3.5v11" /></>,
  archive: <path d="M3.5 7v8h11V7M2.5 3.5h13v3h-13zm4 6h5" />,
};
export function Icon({ name }: { name: IconName }) {
  return <svg viewBox="0 0 18 18" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.4"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]}</svg>;
}
export function Alert({ value }: { value: string }) {
  return value ? <p role="alert" className="alert">{value}</p> : null;
}
export function useAction() {
  const active = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const run = async (fn: () => Promise<void>) => {
    if (active.current) return;
    active.current = true; setBusy(true); setError('');
    try { await fn(); } catch (e) { setError(readable(e)); }
    finally { active.current = false; setBusy(false); }
  };
  return { busy, error, run, setError };
}
