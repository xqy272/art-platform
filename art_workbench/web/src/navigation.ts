import { useEffect, useState } from 'react';

export type View = 'projects' | 'home' | 'continuation' | 'pipeline' | 'chat' | 'library' | 'reference' | 'work' | 'settings' | 'delivery' | 'edit' | 'review' | 'search';
export type Route = {
  project?: string; view: View; asset?: string; version?: string; conversation?: string;
  message?: string; query?: string; from?: string; region?: string; work?: string; category?: string; character?: string;
};

export function readRoute(): Route {
  const p = new URLSearchParams(location.hash.slice(1));
  const view = p.get('view') as View;
  return {
    project: p.get('project') || undefined, asset: p.get('asset') || undefined,
    version: p.get('version') || undefined, conversation: p.get('conversation') || undefined,
    message: p.get('message') || undefined, query: p.get('query') || undefined, from: p.get('from') || undefined,
    region: p.get('region') || undefined, work: p.get('work') || undefined, category: p.get('category') || undefined,
    character: p.get('character') || (view === 'library' && p.get('query')?.startsWith('character_') ? p.get('query')! : undefined),
    view: ['projects', 'home', 'continuation', 'pipeline', 'chat', 'library', 'reference', 'work', 'settings', 'delivery', 'edit', 'review', 'search'].includes(view) ? view : 'projects',
  };
}

export function href(route: Route) {
  const params = new URLSearchParams({ view: route.view });
  for (const key of ['project', 'asset', 'version', 'conversation', 'message', 'query', 'from', 'region', 'work', 'category', 'character'] as const) {
    if (route[key]) params.set(key, route[key]!);
  }
  return '#' + params.toString();
}

export function navigate(route: Route) { location.hash = href(route); }

export function useRoute() {
  const [route, setRoute] = useState(readRoute);
  useEffect(() => {
    const update = () => setRoute(readRoute());
    window.addEventListener('hashchange', update);
    return () => window.removeEventListener('hashchange', update);
  }, []);
  return route;
}
