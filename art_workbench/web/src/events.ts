import { useEffect } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { api } from './api';
import type { Snapshot } from './api';

export function useProjectEvents(snapshot: Snapshot | undefined) {
  const client = useQueryClient();
  const project = snapshot?.project.id;
  const epoch = snapshot?.cursor.store_epoch;
  useEffect(() => {
    if (!project || !epoch || !snapshot) return;
    let closed = false;
    let stream: EventSource | null = null;
    let reconnect: ReturnType<typeof setTimeout> | undefined;
    let pending: ReturnType<typeof setTimeout> | undefined;
    const invalidate = () => {
      if (pending) return;
      pending = setTimeout(() => {
        pending = undefined;
        for (const key of [['workbench', project], ['conversations', project], ['conversation'],
          ['references', project], ['continuation', project], ['project-art', project]]) {
          void client.invalidateQueries({ queryKey: key });
        }
      }, 100);
    };
    const open = (cursor: Snapshot['cursor']) => {
      if (closed) return;
      stream = new EventSource('/api/v2/events?' + new URLSearchParams({
        project, epoch: cursor.store_epoch, after: String(cursor.seq),
      }));
      stream.onmessage = invalidate;
      stream.onerror = () => {
        stream?.close();
        if (closed) return;
        // Reset against the same read model rather than guessing that a missing
        // event means a work order failed. Existing fallback reads remain active.
        reconnect = setTimeout(() => {
          void api.snapshot(project).then((fresh) => {
            if (closed) return;
            client.setQueryData(['workbench', project], fresh);
            open(fresh.cursor);
          }).catch(() => { if (!closed) reconnect = setTimeout(() => open(cursor), 3000); });
        }, 1500);
      };
    };
    open(snapshot.cursor);
    return () => {
      closed = true;
      stream?.close();
      clearTimeout(reconnect);
      clearTimeout(pending);
    };
  }, [client, project, epoch]);
}
