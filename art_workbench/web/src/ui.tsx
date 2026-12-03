import { useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { readable } from './api';

export type IconName = 'back' | 'plus' | 'library' | 'work' | 'delivery' | 'crop' | 'half' | 'check' | 'chat' | 'reference' | 'home' | 'settings' | 'search' | 'close' | 'send' | 'copy' | 'edit' | 'branch' | 'quote' | 'more';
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
