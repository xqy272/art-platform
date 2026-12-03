import { AssistantRuntimeProvider, MessagePrimitive, ThreadPrimitive, useExternalStoreRuntime } from '@assistant-ui/react';
import type { ThreadMessageLike } from '@assistant-ui/react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Button, Dialog, Modal, ModalOverlay, Tooltip, TooltipTrigger } from 'react-aria-components';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { api, readable, save, stored, studio } from './api';
import type { Activity, ChatMessage, MessageRef, Snapshot, Turn, Version, Work } from './api';
import { href, navigate } from './navigation';
import type { Route } from './navigation';
import { Alert, Icon, useAction } from './ui';
import { activityLabel, TaskActivity, workStatusLabel } from './task-activity';

type Draft = { text: string; refs: MessageRef[]; mode: Turn['mode']; parent?: string | null; target?: string;
  task?: { id: string; rev: number; title: string } };
const empty: Draft = { text: '', refs: [], mode: 'auto' };
const live = new Set(['queued', 'running', 'streaming', 'waiting', 'waiting_work', 'waiting_decision']);
const turnNames: Record<string, string> = {
  queued: '下一项，等待执行', running: '正在回答', streaming: '正在回答', waiting: '等待处理',
  completed: '已完成', finished: '已完成', ready: '已完成', stopped: '已停止后续步骤',
  failed: '未完成', interrupted: '回答中断', received: '已收到，等待安全点', applied: '已生效', blocked: '需要处理',
  acceptance_unknown: '原请求待核对', cancelled: '已取消',
  waiting_work: '等待制作结果',
  waiting_decision: '等待范围决定', seen_model: '模型已读，待工作接纳',
};
const refNames: Record<string, string> = { identity: '身份', style: '风格', pose: '姿势', base: '修改起点',
  reference: '条件参考', preserve: '保留项', composition: '构图', material: '材质', structure: '结构',
  rhythm: '节奏', mask: '蒙版' };
const budgetBlocked = (turn: Turn) => typeof turn.error === 'object' && turn.error?.code === 'context_budget_exceeded';
const legacyBudgetBlock = (turn: Turn) => budgetBlocked(turn) && typeof turn.error === 'object'
  && turn.error !== null && !('context_limit' in turn.error);
const sendNames: Record<Turn['mode'], string> = { auto: '发送', discuss: '发送', execute: '发送', steer: '补充当前工作', queue: '加入下一项' };

function parseDraft(key: string): Draft {
  try {
    const value = JSON.parse(stored(key) ?? 'null');
    if (value && typeof value.text === 'string' && Array.isArray(value.refs)
      && ['auto', 'discuss', 'execute', 'steer', 'queue'].includes(value.mode)) {
      return { text: value.text, refs: value.refs.filter((r: MessageRef) =>
        r && typeof r.version_id === 'string' && typeof r.purpose === 'string'),
        mode: ['steer', 'queue'].includes(value.mode) ? value.mode : 'auto',
        parent: typeof value.parent === 'string' || value.parent === null ? value.parent : undefined,
        target: typeof value.target === 'string' ? value.target : undefined,
        task: value.task && typeof value.task.id === 'string' && typeof value.task.rev === 'number'
          && typeof value.task.title === 'string' ? value.task : undefined };
    }
  } catch { /* A corrupted draft must not block the project. */ }
  return empty;
}

function branch(messages: ChatMessage[], head: string | null) {
  if (!head) return [];
  const map = new Map(messages.map((m) => [m.id, m]));
  const result: ChatMessage[] = [];
  const visited = new Set<string>();
  let current = map.get(head);
  while (current && !visited.has(current.id)) {
    visited.add(current.id); result.push(current);
    current = current.parent_id ? map.get(current.parent_id) : undefined;
  }
  return result.reverse();
}

function versionById(snapshot: Snapshot, id: string) {
  for (const asset of snapshot.assets) {
    const version = asset.versions.find((v) => v.id === id);
    if (version) return { asset, version };
  }
}

export function ConversationWorkspace({ snapshot, route }: { snapshot: Snapshot; route: Route }) {
  const queryClient = useQueryClient();
  const action = useAction();
  const [listOpen, setListOpen] = useState(false);
  const [showProduction, setShowProduction] = useState(() => stored('workbench:chat-production') !== 'closed');
  const [search, setSearch] = useState('');
  const project = snapshot.project.id;
  const listing = useQuery({
    queryKey: ['conversations', project], queryFn: ({ signal }) => studio.conversations(project, signal),
  });
  const id = route.conversation;
  const conversation = useQuery({
    queryKey: ['conversation', id], queryFn: ({ signal }) => studio.conversation(id!, signal), enabled: !!id,
    refetchInterval: (q) => q.state.data?.turns.some((t) => live.has(t.state)) ? 350 : false,
  });
  useEffect(() => {
    if (id || !listing.data?.conversations.length) return;
    const saved = stored('workbench:chat:' + snapshot.cursor.store_epoch + ':' + project);
    const selected = listing.data.conversations.find((c) => c.id === saved) ?? listing.data.conversations[0];
    navigate({ ...route, conversation: selected.id });
  }, [id, listing.data, project, snapshot.cursor.store_epoch]);
  useEffect(() => {
    if (id) save('workbench:chat:' + snapshot.cursor.store_epoch + ':' + project, id);
  }, [id, project, snapshot.cursor.store_epoch]);
  const create = () => void action.run(async () => {
    const result = await studio.createConversation(project, '新的美术讨论');
    await queryClient.invalidateQueries({ queryKey: ['conversations', project] });
    navigate({ ...route, project, view: 'chat', conversation: result.id });
    setListOpen(false);
  });
  const filtered = listing.data?.conversations.filter((c) => c.title.toLowerCase().includes(search.toLowerCase())) ?? [];
  const listContent = <><div className="between"><strong>项目会话</strong>
    {id && <Button className="button icon" aria-label="新会话" onPress={create} isDisabled={action.busy}><Icon name="plus" /></Button>}</div>
    <label className="sr-only" htmlFor={'conversation-search-' + (listOpen ? 'mobile' : 'desktop')}>搜索会话</label>
    <input className="input" aria-label="搜索会话" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="搜索会话" />
    <nav aria-label="项目会话">{filtered.map((c) => <a key={c.id} aria-current={c.id === id ? 'page' : undefined}
      href={href({ project, view: 'chat', conversation: c.id })} onClick={() => setListOpen(false)}><Icon name="chat" /><span title={c.title}>{c.title}</span></a>)}</nav>
    {!filtered.length && <p className="muted">{search ? '没有匹配的会话' : '发起第一场讨论'}</p>}</>;
  return <section className="conversation-workspace">
    <aside className="conversation-list">{listContent}</aside><div className="conversation-content">
    <div className="conversation-header">
      <Button className="button icon conversation-menu" aria-label="打开会话列表" onPress={() => setListOpen(true)}><Icon name="chat" /></Button>
      <div><h1>{conversation.data?.title ?? '对话'}</h1></div>
      {!!conversation.data && <Button className="button secondary conversation-panel-toggle" aria-pressed={showProduction}
        aria-label={showProduction ? '收起本次制作' : '显示本次制作'} onPress={() => {
          setShowProduction(!showProduction); save('workbench:chat-production', showProduction ? 'closed' : 'open');
        }}><Icon name="panel" />本次制作</Button>}
    </div>
    <Alert value={action.error || (listing.isError ? readable(listing.error) : '')} />
    {!id ? <div className="chat-empty"><Icon name="chat" /><h2>从方向讨论，或直接开始制作</h2>
      <p>参考、作品和工作会保留在这个项目里。</p>
      <Button className="button primary" onPress={create} isDisabled={action.busy}>开始对话</Button>
    </div> : conversation.data ? <ConversationBody key={id + snapshot.cursor.store_epoch} snapshot={snapshot}
      data={conversation.data} route={route} showProduction={showProduction} refresh={async () => {
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ['conversation', id] }),
          queryClient.invalidateQueries({ queryKey: ['workbench', project] }),
          queryClient.invalidateQueries({ queryKey: ['conversations', project] }),
        ]);
      }} readError={conversation.isError ? readable(conversation.error) : ''} />
      : conversation.isError ? <div className="page"><Alert value={readable(conversation.error)} />
        <Button className="button secondary" onPress={() => void conversation.refetch()}>重新读取会话</Button></div>
        : <p className="page muted" role="status">正在读取会话…</p>}
    </div><ModalOverlay className="conversation-modal-overlay" isOpen={listOpen} onOpenChange={setListOpen} isDismissable>
      <Modal className="conversation-modal"><Dialog aria-label="项目会话选择">
        <Button className="button icon" aria-label="关闭会话列表" onPress={() => setListOpen(false)}><Icon name="close" /></Button>
        {listContent}</Dialog></Modal></ModalOverlay>
  </section>;
}

function ConversationBody({ snapshot, data, route, refresh, readError, showProduction }: {
  snapshot: Snapshot; data: import('./api').Conversation; route: Route; refresh: () => Promise<void>; readError: string; showProduction: boolean;
}) {
  const key = 'workbench:draft:' + snapshot.cursor.store_epoch + ':' + data.id;
  const [draft, setDraft] = useState<Draft>(() => parseDraft(key));
  const [preview, setPreview] = useState<Version | null>(null);
  const [showRefs, setShowRefs] = useState(false);
  const [refPurpose, setRefPurpose] = useState('身份');
  const [unread, setUnread] = useState(false);
  const [sentText, setSentText] = useState('');
  const [editingQueue, setEditingQueue] = useState<string | null>(null);
  const [queueText, setQueueText] = useState('');
  const [copied, setCopied] = useState<string | null>(null);
  const [attachments, setAttachments] = useState<{ id: string; file: File; state: string; error?: string }[]>([]);
  const modelSettings = useQuery({ queryKey: ['conversation-models', data.id],
    queryFn: ({ signal }) => studio.modelSettings(data.id, signal) });
  const action = useAction();
  const upload = useAction();
  const input = useRef<HTMLTextAreaElement>(null);
  const reader = useRef<HTMLDivElement>(null);
  const composing = useRef(false);
  const atBottom = useRef(true);
  const initialized = useRef(false);
  const readingAnchor = useRef<{ id: string; offset: number } | null>(null);
  const refPicker = useRef<HTMLInputElement>(null);
  const refQuery = useQuery({
    queryKey: ['references', snapshot.project.id], queryFn: ({ signal }) => studio.references(snapshot.project.id, signal),
  });
  const shown = useMemo(() => branch(data.messages, draft.parent === undefined ? data.head_id : draft.parent), [data.messages, data.head_id, draft.parent]);
  const active = data.turns.filter((t) => live.has(t.state));
  const productionTargets = active.filter((t) => t.mode === 'execute' || t.mode === 'queue' || (t.mode === 'auto' && t.plan));
  const target = draft.target ?? (productionTargets.length === 1 ? productionTargets[0].id : undefined);
  const olderBranches = data.messages.filter((m) => !shown.some((s) => s.id === m.id) && m.role === 'assistant');
  const queued = data.turns.filter((t) => t.mode === 'queue' && ['queued', 'blocked'].includes(t.state)).sort((a, b) => (a.queue_rank ?? 0) - (b.queue_rank ?? 0));

  useEffect(() => { save(key, JSON.stringify(draft)); }, [key, draft]);
  useEffect(() => {
    if (!route.version || draft.refs.some((r) => r.version_id === route.version)) return;
    let region: MessageRef['region'];
    try { region = route.region ? JSON.parse(route.region) : undefined; } catch { /* Invalid URL does not create a scope. */ }
    if (versionById(snapshot, route.version)) setDraft((d) => ({ ...d, refs: [...d.refs, { version_id: route.version!, purpose: '修改起点', region }] }));
  }, [route.version, route.region]);
  useEffect(() => {
    if (route.query && !draft.text.trim()) setDraft((d) => ({ ...d, text: route.query!, mode: 'auto' }));
  }, [route.query]);
  useEffect(() => {
    const node = reader.current;
    if (!node) return;
    if (!initialized.current) {
      initialized.current = true;
      node.scrollTop = Number(stored(key + ':scroll') ?? '0');
    } else if (atBottom.current) {
      node.scrollTop = node.scrollHeight;
    } else {
      setUnread(true);
    }
  }, [shown.at(-1)?.id, shown.at(-1)?.text]);
  useEffect(() => {
    const node = reader.current, content = node?.firstElementChild;
    if (!node || !content) return;
    const adjust = new ResizeObserver(() => {
      if (atBottom.current) node.scrollTop = node.scrollHeight;
      else if (readingAnchor.current) {
        const anchor = document.getElementById(readingAnchor.current.id);
        if (anchor) node.scrollTop += anchor.getBoundingClientRect().top - node.getBoundingClientRect().top - readingAnchor.current.offset;
      }
    });
    adjust.observe(content);
    return () => adjust.disconnect();
  }, []);
  useEffect(() => {
    if (route.message) document.getElementById('message-' + route.message)?.scrollIntoView({ block: 'center' });
  }, [route.message, data.messages.length]);
  useEffect(() => {
    if (!route.message || !data.messages.some((m) => m.id === route.message)) return;
    const current = branch(data.messages, draft.parent === undefined ? data.head_id : draft.parent);
    if (!current.some((m) => m.id === route.message)) setDraft((d) => ({ ...d, parent: route.message }));
  }, [route.message]);

  const send = useCallback(async (textOverride?: string) => {
    const text = (textOverride ?? draft.text).trim();
    if (!text || upload.busy || attachments.some((a) => a.state === 'failed') || (draft.mode === 'steer' && !target)) return;
    await action.run(async () => {
      const submitted = { ...draft, text };
      await studio.send(data.id, {
        text, parent_id: draft.parent === undefined ? data.head_id : draft.parent, refs: draft.refs.map((r) => ({
          ...r, purpose: r.purpose,
        })), entry_action: draft.mode === 'steer' || draft.mode === 'queue' ? draft.mode : 'send',
        settings_rev: modelSettings.data?.settings_rev,
        ...(draft.task ? { task_id: draft.task.id, task_rev: draft.task.rev } : {}),
        ...(['steer', 'queue'].includes(draft.mode) && target ? { target_turn_id: target } : {}),
      });
      // Only clear the exact submitted draft; typing during receipt is preserved.
      setDraft((current) => current.text.trim() === submitted.text && current.parent === submitted.parent
        && current.mode === submitted.mode && JSON.stringify(current.refs) === JSON.stringify(submitted.refs) ? empty : current);
      setSentText(text);
      atBottom.current = true;
      await refresh();
      input.current?.focus();
    });
  }, [draft, upload.busy, attachments, data.id, data.head_id, refresh, target, modelSettings.data?.settings_rev]);

  // Choose the latest plan on the displayed branch. Other branches keep their
  // own variants and candidates, rather than replacing this card globally.
  const visibleActivities = useMemo(() => {
    const positions = new Map(shown.map((m, i) => [m.id, i]));
    const visibleTurns = new Set(shown.map((m) => m.turn_id));
    const roots = new Map<string, import('./api').Activity>();
    for (const task of data.activities ?? []) {
      if (!positions.has(task.message_id)) continue;
      const prior = roots.get(task.root_id);
      if (!prior || positions.get(task.message_id)! >= positions.get(prior.message_id)!) roots.set(task.root_id, task);
    }
    return [...roots.values()].map((task) => {
      const turnIds = task.turn_ids.filter((t) => visibleTurns.has(t));
      const anchors = shown.filter((m) => m.role === 'assistant' && turnIds.includes(m.turn_id ?? ''));
      const activeTurns = task.active_turns.filter((t) => visibleTurns.has(t.id));
      return { ...task, turn_ids: turnIds, anchor_message_id: anchors.at(-1)?.id ?? task.message_id,
        active_turns: activeTurns, attempt_errors: task.attempt_errors.filter((t) => visibleTurns.has(t.turn_id)),
        status: task.status === 'planning' && !activeTurns.some((t) => ['running', 'queued'].includes(t.state))
          ? task.decision ? 'revision' : task.pending_outputs.length ? 'partial' : 'ready' : task.status };
    });
  }, [data.activities, shown]);

  const earlierWorks = useMemo(() => {
    const shownTurns = new Set(shown.map(message => message.turn_id));
    const taskWorks = new Set(visibleActivities.flatMap(task => task.works.map(work => work.id)));
    return snapshot.work.filter(work => work.origin_turn && shownTurns.has(work.origin_turn) && !taskWorks.has(work.id));
  }, [snapshot.work, shown, visibleActivities]);

  const runtime = useExternalStoreRuntime<ChatMessage>({
    messages: shown,
    convertMessage: (message): ThreadMessageLike => ({
      id: message.id, role: message.role === 'tool' ? 'system' : message.role,
      content: [{ type: 'text', text: message.text }], createdAt: new Date(message.created_at),
      ...(message.role === 'assistant' ? { status: message.state === 'streaming'
        ? { type: 'running' as const } : { type: 'complete' as const, reason: 'stop' as const } } : {}),
    }),
    isRunning: active.some((t) => t.mode === 'discuss' || t.mode === 'auto'),
    onNew: async (message) => { await send(message.content.filter((p) => p.type === 'text').map((p) => p.text).join('\n')); },
  });

  const addRef = (version_id: string, purpose: string) => {
    setDraft((d) => d.refs.some((r) => r.version_id === version_id && r.purpose === purpose) ? d
      : { ...d, refs: [...d.refs, { version_id, purpose }] });
    setShowRefs(false);
    input.current?.focus();
  };
  const quote = (message: ChatMessage) => {
    const selected = window.getSelection()?.toString().trim();
    const text = selected || message.text;
    setDraft((d) => ({ ...d, text: d.text + (d.text ? '\n\n' : '') + text.split('\n').map((l) => '> ' + l).join('\n') + '\n\n' }));
    input.current?.focus();
  };
  const uploadAttachments = (items: { id: string; file: File }[]) => void upload.run(async () => {
    for (const item of items) {
      setAttachments((old) => old.map((a) => a.id === item.id ? { ...a, state: 'uploading', error: undefined } : a));
      try {
        const added = await api.upload(snapshot.project.id, item.file);
        addRef(added.version.id, 'reference');
        setAttachments((old) => old.map((a) => a.id === item.id ? { ...a, state: 'complete' } : a));
      } catch (error) {
        setAttachments((old) => old.map((a) => a.id === item.id ? { ...a, state: 'failed', error: readable(error) } : a));
      }
    }
    await refresh();
  });
  const attach = (files: File[]) => {
    if (upload.busy || !files.length) return;
    const items = files.slice(0, Math.max(0, 12 - draft.refs.length)).map((file) => ({ id: crypto.randomUUID(), file, state: 'queued' }));
    setAttachments((old) => [...old, ...items]); uploadAttachments(items);
  };

  return <AssistantRuntimeProvider runtime={runtime}>
    <ThreadPrimitive.Root className={preview ? 'chat-surface with-preview' : 'chat-surface'}>
      <div className="chat-main">
        <div className="chat-scroll" ref={reader} onScroll={() => {
          const node = reader.current!;
          atBottom.current = node.scrollHeight - node.scrollTop - node.clientHeight < 80;
          if (atBottom.current) setUnread(false);
          save(key + ':scroll', String(node.scrollTop));
          const anchor = Array.from(node.querySelectorAll<HTMLElement>('.chat-message')).find((element) =>
            element.getBoundingClientRect().bottom > node.getBoundingClientRect().top + 1);
          if (anchor) readingAnchor.current = { id: anchor.id, offset: anchor.getBoundingClientRect().top - node.getBoundingClientRect().top };
        }}>
          <div className="reading-column">
            <Alert value={readError} />
            {draft.parent !== undefined && <div className="branch-note"><p>正在从选定消息另起分支，原讨论与作品保留。</p>
              <Button className="button secondary" onPress={() => {
                setDraft((d) => ({ ...d, parent: undefined }));
                if (route.message) navigate({ ...route, message: undefined });
              }}>回到当前分支</Button></div>}
            {olderBranches.length > 0 && <details className="branch-history"><summary>其他分支（{olderBranches.length}）</summary>
              {olderBranches.map((m) => <Button key={m.id} className="button branch-option"
                onPress={() => setDraft((d) => ({ ...d, parent: m.id }))}>{m.text.slice(0, 70) || '未完成的回答'}</Button>)}
            </details>}
            {!shown.length && <div className="chat-opening"><h2>今天想做什么？</h2><p>可以先讨论，也可以明确提出制作目标。</p>
              {refQuery.data?.references.slice(0, 3).map((r) => <Button key={r.id} className="reference-suggestion"
                onPress={() => addRef(r.version_id, r.purpose)}><img src={r.media_url} alt="" /><span>{r.asset_name}<small>{r.purpose}</small></span></Button>)}
            </div>}
            <ThreadPrimitive.Messages>{({ message }) => {
              const original = shown.find((m) => m.id === message.id);
              if (!original) return null;
              const work = snapshot.work.filter((w) => w.origin_turn === original.turn_id);
              const related = visibleActivities.find((t) => t.turn_ids.includes(original.turn_id ?? ''));
              const activity = visibleActivities.find((t) => t.anchor_message_id === original.id);
              const emptyAttempt = original.role === 'assistant' && !original.text.trim() && !!related;
              if (emptyAttempt && !activity) return null;
              return <MessagePrimitive.Root className={'chat-message ' + original.role} id={'message-' + original.id}>
                {!emptyAttempt && <><div className="message-byline"><strong>{original.role === 'user' ? '你' : original.role === 'assistant' ? '美术助手' : '制作记录'}</strong>
                  <span>{original.state === 'streaming' ? '正在回答' : original.state === 'interrupted' && !related ? '回答中断' : ''}</span>
                </div>
                <div className="markdown"><ReactMarkdown remarkPlugins={[remarkGfm]}
                  components={{ a: ({ children, href: url }) => <a href={url} target="_blank" rel="noreferrer">{children}</a>,
                    pre: ({ children }) => <details className="message-code"><summary>展开代码</summary><pre>{children}</pre></details>,
                    img: ({ alt }) => <span className="muted">〔消息内图片：{alt || '外部图片'}〕</span> }}>{original.text}</ReactMarkdown></div></>}
                {!!original.refs?.length && <div className="message-references">{original.refs.map((r) => {
                  const item = versionById(snapshot, r.version_id);
                  return item ? <Button key={r.version_id + r.purpose} className="message-reference"
                    onPress={() => setPreview(item.version)}><img src={item.version.media_url} alt="" />
                    <span>{item.version.title ?? item.asset.name}<small>{refNames[r.purpose] ?? r.purpose} · {item.version.id.slice(-6)}</small></span></Button>
                    : <span className="muted" key={r.version_id}>引用不可用 · {r.purpose}</span>;
                })}</div>}
                {original.role === 'assistant' && !related && !!work.length && <div className="message-results">
                  {work.map((w) => {
                    const item = w.version_id ? versionById(snapshot, w.version_id) : null;
                    return item ? <article className="message-result" key={w.id}>
                      <Button className="result-preview" onPress={() => setPreview(item.version)}><img src={item.version.media_url} alt={item.asset.name} /></Button>
                      <div><strong>{item.asset.name}</strong><p className="muted">候选已登记 · {item.version.width} × {item.version.height}</p>
                        <a className="button secondary" href={href({ project: snapshot.project.id, view: 'review',
                          asset: item.asset.id, version: item.version.id, from: href(route).slice(1) })}>审阅这个候选</a></div>
                    </article> : <a className="continue-row" key={w.id} href={href({ project: snapshot.project.id, view: 'work', message: w.id })}>
                      <Icon name="work" /><span>{w.state === 'waiting_approval' ? '查看制作提案并决定' : w.error?.message ?? '查看正在进行的制作'}</span>
                    </a>;
                  })}
                </div>}
                {original.role === 'assistant' && !related && data.turns.find((t) => t.id === original.turn_id)?.plan && (() => {
                  const plan = data.turns.find((t) => t.id === original.turn_id)!.plan!;
                  return <article className="plan-card"><strong>{plan.goal}</strong>
                    {plan.steps.map((step) => <p key={step.step_id}>{step.method} · {step.work_id ? '已登记制作' : '尚未派发'}</p>)}
                    {plan.state === 'needs_decision' && <><p>{plan.decision}</p>
                      <details><summary>核对基底和参数</summary><pre>{JSON.stringify(plan.steps, null, 2)}</pre></details>
                      <div className="actions">{(['confirm', 'dismiss'] as const).map((choice) => <Button key={choice}
                        className="button secondary" isDisabled={action.busy} onPress={() => void action.run(async () => {
                          await studio.planDecision(plan.id, plan.rev, plan.proposal_hash, choice); await refresh();
                        })}>{choice === 'confirm' ? '按这份计划制作' : '保留讨论'}</Button>)}</div></>}
                  </article>;
                })()}
                {activity && <TaskActivity task={activity} snapshot={snapshot} turns={data.turns} route={route}
                  onPreview={setPreview} refresh={refresh} onRevise={() => {
                    setDraft((d) => ({ ...d, mode: 'auto', text: d.text || '请修改这版候选：',
                      task: { id: activity.id, rev: activity.rev, title: activity.title },
                      refs: activity.decision?.version_id && !d.refs.some((r) => r.version_id === activity.decision?.version_id)
                        ? [...d.refs, { version_id: activity.decision.version_id, purpose: 'base' }] : d.refs }));
                    input.current?.focus();
                  }} onContinue={async (binding, text) => {
                    await studio.send(data.id, { text: text ?? '继续', parent_id: draft.parent === undefined ? data.head_id : draft.parent,
                      refs: [], entry_action: 'send', task_id: binding?.id ?? activity.id, task_rev: binding?.rev ?? activity.rev,
                      settings_rev: modelSettings.data?.settings_rev });
                    atBottom.current = true;
                  }} />}
                {!emptyAttempt && <div className="message-actions">
                  <MessageAction name="复制" icon="copy" onPress={() => { void navigator.clipboard.writeText(original.text)
                    .then(() => setCopied(original.id)).catch(() => action.setError('复制未完成，请选择文字后复制。')); }} />
                  <MessageAction name="引用" icon="quote" onPress={() => quote(original)} />
                  <MessageAction name="从这里分支" icon="branch" onPress={() => {
                    setDraft((d) => ({ ...d, parent: original.id }));
                    input.current?.focus();
                  }} />
                  {original.role === 'user' && <MessageAction name="编辑后另答" icon="edit" onPress={() => {
                    setDraft((d) => ({ ...d, text: original.text, parent: original.parent_id,
                      refs: original.refs ?? [], mode: 'auto' }));
                    input.current?.focus();
                  }} />}
                  {original.role === 'assistant' && <details className="message-more"><summary aria-label="更多消息操作"><Icon name="more" /></summary>
                    <Button className="button subtle" onPress={() => void action.run(async () => {
                      const parent = data.messages.find((m) => m.id === original.parent_id && m.role === 'user');
                      if (parent) { await studio.send(data.id, { text: parent.text, refs: parent.refs, parent_id: parent.parent_id, mode: 'discuss' }); await refresh(); }
                    })}>重新回答文字</Button></details>}
                  {copied === original.id && <small role="status">已复制</small>}
                </div>}
              </MessagePrimitive.Root>;
            }}</ThreadPrimitive.Messages>
            {!!data.turns.length && <div className="turns" aria-label="会话工作">
              {data.turns.filter((turn) => !turn.activity_id && (live.has(turn.state) || turn.error || turn.state === 'stopped' || turn.state === 'interrupted')).map((turn) =>
                <div className="turn-item" key={turn.id}>
                  <div><strong>{turn.mode === 'discuss' ? '文字回答' : turn.mode === 'steer' ? '当前工作补充' : turn.mode === 'queue' ? '下一项' : '制作'}</strong>
                    <span className="badge">{legacyBudgetBlock(turn) ? '可从记录继续' : budgetBlocked(turn) ? '上下文待调整' : turnNames[turn.state] ?? turn.state}</span></div>
                  {turn.error && <Alert value={legacyBudgetBlock(turn)
                    ? '此前的本机上下文估算拦截了这一请求，尚未发送。点击“从记录继续”会重新校验，保留已完成的步骤。'
                    : typeof turn.error === 'string' ? turn.error : turn.error.message} />}
                  {turn.mode === 'queue' && ['queued', 'blocked'].includes(turn.state) && <div className="queue-controls">
                    <p>{data.messages.find((m) => m.id === turn.message_id)?.text}</p>
                    {editingQueue === turn.id ? <div>
                      <textarea className="input" aria-label="编辑下一项" rows={3} value={queueText} onChange={(e) => setQueueText(e.target.value)} />
                      <div className="actions compact"><Button className="button secondary" isDisabled={action.busy || !queueText.trim()} onPress={() => void action.run(async () => {
                        await studio.queue(turn.id, { action: 'edit', text: queueText.trim() }); setEditingQueue(null); await refresh();
                      })}>保存下一项</Button><Button className="button subtle" onPress={() => setEditingQueue(null)}>取消编辑</Button></div>
                    </div> : <div className="actions compact">
                      <Button className="button subtle" onPress={() => { setEditingQueue(turn.id); setQueueText(data.messages.find((m) => m.id === turn.message_id)?.text ?? ''); }}>编辑下一项</Button>
                      <Button className="button subtle" isDisabled={action.busy || queued.findIndex((t) => t.id === turn.id) <= 0}
                        onPress={() => void action.run(async () => {
                          await studio.queue(turn.id, { action: 'move', position: queued.findIndex((t) => t.id === turn.id) - 1 }); await refresh();
                        })}>上移</Button>
                      <Button className="button subtle" isDisabled={action.busy || queued.findIndex((t) => t.id === turn.id) === queued.length - 1}
                        onPress={() => void action.run(async () => {
                          await studio.queue(turn.id, { action: 'move', position: queued.findIndex((t) => t.id === turn.id) + 1 }); await refresh();
                        })}>下移</Button>
                      <Button className="button subtle" isDisabled={action.busy} onPress={() => void action.run(async () => {
                        await studio.queue(turn.id, { action: 'cancel' }); await refresh();
                      })}>取消下一项</Button>
                    </div>}
                  </div>}
                  <div className="actions">
                    {live.has(turn.state) && <Button className="button secondary" isDisabled={action.busy} onPress={() => void action.run(async () => {
                      await studio.control(turn.id, 'stop'); await refresh();
                    })}>停止后续步骤</Button>}
                    {(['interrupted', 'failed', 'stopped', 'blocked'].includes(turn.state) && turn.recovery?.can_resume !== false) && <Button className="button secondary" isDisabled={action.busy}
                      onPress={() => void action.run(async () => { await studio.control(turn.id, 'resume'); await refresh(); })}>从记录继续</Button>}
                    {turn.recovery?.reason && <p className="muted">{turn.recovery.reason === 'request_unconfirmed'
                      ? '原模型请求的结束状态尚未确认，已有结果保留。可发送新消息继续，不会重发原制作。'
                      : '这次回复未形成有效操作，已有结果保留。可发送新消息继续。'}</p>}
                    {(turn.state === 'blocked' || budgetBlocked(turn)) && <a className="button secondary" href={href({
                      project: snapshot.project.id, view: 'settings', from: href(route).slice(1),
                    })}>{budgetBlocked(turn) ? '调整上下文设置' : '配置对话连接'}</a>}
                  </div>
                </div>)}
            </div>}
          </div>
        </div>
        <div className="composer-region" onDragOver={(e) => { if (e.dataTransfer.types.includes('Files')) e.preventDefault(); }}
          onDrop={(e) => { e.preventDefault(); attach(Array.from(e.dataTransfer.files)); }}>
          {draft.task && <div className="composer-task"><span>修改：{draft.task.title}</span>
            <Button className="button subtle" onPress={() => setDraft((d) => ({ ...d, task: undefined }))}>解除关联</Button></div>}
          {unread && <Button className="button secondary new-results" onPress={() => {
            reader.current?.scrollTo({ top: reader.current.scrollHeight }); atBottom.current = true; setUnread(false);
          }}>查看新回复</Button>}
          <div className="composer">
            {route.query && draft.text.trim() && draft.text !== route.query && <div className="draft-merge"><p>作品反馈可合并到已有草稿。</p>
              <Button className="button subtle" onPress={() => setDraft((d) => ({ ...d, text: d.text + '\n\n' + route.query }))}>合并这条反馈</Button></div>}
            {attachments.filter((a) => a.state !== 'complete').map((a) => <div className="attachment-status" key={a.id}>
              <span>{a.file.name} · {a.state === 'failed' ? '未上传' : '上传中…'}</span>
              {a.state !== 'failed' && <progress aria-label={a.file.name + ' 上传进度'} />}
              {a.error && <p role="alert">{a.error}</p>}
              <Button className="button subtle" isDisabled={upload.busy} onPress={() => uploadAttachments([a])}>重试此附件</Button>
              <Button className="button icon" aria-label={'移除附件 ' + a.file.name} isDisabled={upload.busy}
                onPress={() => setAttachments((old) => old.filter((item) => item.id !== a.id))}><Icon name="close" /></Button>
            </div>)}
            {draft.mode === 'steer' && <div className="target-work"><label>补充到哪项工作
              <select className="input" aria-label="补充的工作" value={target ?? ''} onChange={(e) => setDraft((d) => ({ ...d, target: e.target.value || undefined }))}>
                <option value="">请选择正在进行的制作</option>
                {productionTargets.map((turn) => <option key={turn.id} value={turn.id}>
                  {data.messages.find((m) => m.id === turn.message_id)?.text.slice(0, 55) ?? '工作 ' + turn.id.slice(-6)}
                </option>)}
              </select></label>{!productionTargets.length && <p className="muted">没有正在执行的制作，可改为讨论或下一项。</p>}
            </div>}
            <div className="draft-references">{draft.refs.map((r, index) => {
              const item = versionById(snapshot, r.version_id);
              return <div key={r.version_id + r.purpose} className="draft-reference">
                {item && <Button className="button ref-image" aria-label={'预览 ' + (item.version.title ?? item.asset.name)}
                  onPress={() => setPreview(item.version)}><img src={item.version.media_url} alt="" /></Button>}
                <span>{item?.version.title ?? item?.asset.name ?? '固定版本'}<small>{refNames[r.purpose] ?? r.purpose} · {r.version_id.slice(-6)}</small></span>
                <Button className="button icon" aria-label={'移除引用 ' + (item?.version.title ?? item?.asset.name ?? String(index + 1))}
                  onPress={() => setDraft((d) => ({ ...d, refs: d.refs.filter((_, i) => i !== index) }))}><Icon name="close" /></Button>
              </div>;
            })}</div>
            <textarea ref={input} autoFocus aria-label="给美术助手的消息" placeholder="讨论方向，或描述要制作、修改的内容…"
              onPaste={(e) => { if (e.clipboardData.files.length) { e.preventDefault(); attach(Array.from(e.clipboardData.files)); } }}
              value={draft.text} maxLength={24000} rows={3} onChange={(e) => setDraft((d) => ({ ...d, text: e.target.value }))}
              onCompositionStart={() => { composing.current = true; }} onCompositionEnd={() => { composing.current = false; }}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && !composing.current && e.keyCode !== 229) {
                  e.preventDefault(); if (!action.busy) void send();
                }
              }} />
            <div className="composer-controls">
              <Button className="button subtle" onPress={() => setShowRefs(!showRefs)}><Icon name="reference" />引用</Button>
              <Button className="button subtle" isDisabled={upload.busy} onPress={() => refPicker.current?.click()}>
                <Icon name="plus" />{upload.busy ? '上传中…' : '图片'}</Button>
              <input hidden type="file" multiple accept="image/png,image/jpeg,image/webp" ref={refPicker} aria-label="上传对话图片" onChange={(e) => {
                const files = Array.from(e.target.files ?? []); e.target.value = ''; attach(files);
              }} />
              <ModelPicker conversationId={data.id} settings={modelSettings.data}
                refresh={async () => { await modelSettings.refetch(); }} />
              {!!productionTargets.length && <select className="input send-mode" aria-label="当前工作动作" value={draft.mode}
                onChange={(e) => setDraft((d) => ({ ...d, mode: e.target.value as Turn['mode'] }))}>
                <option value="auto">发送消息</option><option value="steer">补充当前工作</option><option value="queue">加入下一项</option>
              </select>}
              {!productionTargets.length && draft.mode !== 'auto' && <Button className="button subtle"
                onPress={() => setDraft((d) => ({ ...d, mode: 'auto', target: undefined }))}>返回发送消息</Button>}
              <Button className="button primary" isDisabled={!draft.text.trim() || action.busy || upload.busy || attachments.some((a) => a.state === 'failed') || (draft.mode === 'steer' && !target)} onPress={() => void send()}>
                {action.busy ? '核对回执…' : sendNames[draft.mode]}<Icon name="send" /></Button>
            </div>
            {showRefs && <div className="reference-picker">
              <div className="between"><label>引用用途 <select className="input" value={refPurpose} onChange={(e) => setRefPurpose(e.target.value)}>
                {['身份', '风格', '姿势', '构图', '材质', '修改起点'].map((p) => <option key={p}>{p}</option>)}
              </select></label><Button className="button icon" aria-label="关闭引用选择" onPress={() => setShowRefs(false)}><Icon name="close" /></Button></div>
              {snapshot.assets.flatMap((a) => a.versions.map((v) => <Button className="reference-choice" key={v.id}
                onPress={() => addRef(v.id, refPurpose)}><img src={v.media_url} alt="" />
                <span>{v.title ?? a.name}<small>{v.id.slice(-6)} · {v.width} × {v.height}</small></span></Button>))}
              {!snapshot.assets.length && <p className="muted">先在作品页导入素材，或上传图片。</p>}
            </div>}
          </div>
          <Alert value={action.error || upload.error} />
          <div className="composer-note" role="status">{draft.parent ? '分支草稿已保留' : draft.text || draft.refs.length ? '草稿已在本机保留' : sentText ? '消息已由服务接收' : 'Enter 发送 · Shift+Enter 换行'}</div>
        </div>
      </div>
      {preview && <aside className="chat-preview">
        <div className="between"><strong>引用的确切版本</strong><Button className="button icon" aria-label="关闭作品预览" onPress={() => {
          setPreview(null); input.current?.focus();
        }}><Icon name="close" /></Button></div>
        <img src={preview.media_url} alt="引用作品预览" />
        <p className="muted">{preview.width} × {preview.height} · {preview.id.slice(-6)}</p>
        <a className="button secondary" href={href({ project: snapshot.project.id, view: 'edit', asset: preview.asset_id,
          version: preview.id, from: href(route).slice(1) })}>打开作品</a>
      </aside>}
      {!preview && showProduction && <ConversationProduction snapshot={snapshot} route={route} tasks={visibleActivities} works={earlierWorks}
        onPreview={setPreview} onReference={id => addRef(id, 'base')} />}
    </ThreadPrimitive.Root>
  </AssistantRuntimeProvider>;
}

function ConversationProduction({ snapshot, route, tasks, works, onPreview, onReference }: {
  snapshot: Snapshot; route: Route; tasks: Activity[]; works: Work[]; onPreview: (version: Version) => void; onReference: (id: string) => void;
}) {
  const [tab, setTab] = useState<'work' | 'versions'>('work');
  const recent = [...tasks].reverse();
  const versions = [...new Set([...recent.flatMap(task => task.versions.map(version => version.id)), ...works.flatMap(work => work.version_id ? [work.version_id] : [])])].flatMap(id => {
    const result = versionById(snapshot, id);
    return result ? [result] : [];
  });
  const reviewLink = (version: Version) => href({ project: snapshot.project.id, view: 'review', asset: version.asset_id,
    version: version.id, from: href(route).slice(1) });
  return <aside className="chat-production" aria-label="本次制作详情">
    <div className="chat-production-tabs segmented" aria-label="制作详情分区">
      <Button className="button subtle" aria-pressed={tab === 'work'} onPress={() => setTab('work')}><Icon name="work" />本次制作</Button>
      <Button className="button subtle" aria-pressed={tab === 'versions'} onPress={() => setTab('versions')}><Icon name="layers" />版本</Button>
    </div>
    <div className="chat-production-body">
      {tab === 'work' ? <>
        {recent.map(task => {
          const candidate = [...task.versions].reverse().map(entry => versionById(snapshot, entry.id)).find(Boolean);
          return <article className="chat-production-task" key={task.id}>
            <p className="chat-production-status">{activityLabel(task)}</p><h3>{task.title}</h3>
            <p>{task.decision?.summary ?? task.objective}</p>
            {candidate && <a className="chat-production-image art-thumbnail" href={reviewLink(candidate.version)} aria-label={'打开审阅 ' + candidate.asset.name}>
              <img src={candidate.version.media_url + '?preview=320'} alt="" loading="lazy" />
            </a>}
            {task.pending_outputs.length > 0 && <p className="chat-production-pending">待完成 · {task.pending_outputs.join('、')}</p>}
            <a className="text-action" href={href({ ...route, message: task.anchor_message_id })}>定位制作消息<Icon name="arrow" /></a>
          </article>;
        })}
        {works.map(work => {
          const result = work.version_id ? versionById(snapshot, work.version_id) : undefined;
          return <article className="chat-production-task" key={work.id}>
            <p className="chat-production-status">{work.state === 'ready' && result ? '已有候选' : workStatusLabel(work.state)}</p>
            <h3>{work.title ?? work.method_name ?? work.method}</h3>
            {result && <a className="chat-production-image art-thumbnail" href={reviewLink(result.version)} aria-label={'打开审阅 ' + result.asset.name}>
              <img src={result.version.media_url + '?preview=320'} alt="" loading="lazy" /></a>}
            <a className="text-action" href={href({ project: snapshot.project.id, view: 'work', work: work.id })}>查看制作记录<Icon name="arrow" /></a>
          </article>;
        })}
        {!recent.length && !works.length && <div className="chat-production-empty"><Icon name="work" /><p>这场对话还没有制作事项。</p></div>}
      </> : <>
        {versions.length ? versions.map(({ asset, version }) => <article className="chat-production-task" key={version.id}>
          <h3>{version.title ?? asset.name}</h3>
          <button className="chat-production-image art-thumbnail" aria-label={'预览 ' + asset.name} onClick={() => onPreview(version)}>
            <img src={version.media_url + '?preview=320'} alt="" loading="lazy" /></button>
          <div className="actions compact"><a className="button secondary" href={reviewLink(version)}>审阅版本</a>
            <Button className="button subtle" onPress={() => onReference(version.id)}>引用此版</Button></div>
        </article>) : <div className="chat-production-empty"><Icon name="layers" /><p>制作产出的版本会显示在这里。</p></div>}
      </>}
    </div>
  </aside>;
}

function MessageAction({ name, icon, onPress }: { name: string; icon: import('./ui').IconName; onPress: () => void }) {
  return <TooltipTrigger delay={250}><Button className="button icon" aria-label={name} onPress={onPress}><Icon name={icon} /></Button>
    <Tooltip className="message-tooltip">{name}</Tooltip></TooltipTrigger>;
}

function ModelPicker({ conversationId, settings, refresh }: {
  conversationId: string; settings?: import('./api').ModelSettings; refresh: () => Promise<void>;
}) {
  const connections = useQuery({ queryKey: ['connections'], queryFn: ({ signal }) => studio.connections(signal) });
  const action = useAction();
  return <details className="composer-models"><summary>模型</summary><div className="model-choices">
    {(['assistant', 'image', 'video'] as const).map((purpose) => {
      const resolved = settings?.resolved[purpose], choice = settings?.choices[purpose];
      const items = connections.data?.connections.filter((c) => purpose === 'assistant'
        ? c.kind === 'chat' || c.kind === 'cli' : c.kind === purpose) ?? [];
      return <label key={purpose}>{({ assistant: '助手模型', image: '图像模型', video: '视频模型' })[purpose]}
        <select className="input" aria-label={purpose + '本会话模型'} disabled={!settings || action.busy}
          value={choice?.mode === 'explicit' ? choice.connection_id + ':' + choice.connection_rev : choice?.mode ?? 'inherit'}
          onChange={(e) => { const value = e.target.value; void action.run(async () => {
            const [id, rev] = value.split(':');
            try { await studio.setModels(conversationId, { settings_rev: settings!.settings_rev, choices: {
              [purpose]: id === 'inherit' || id === 'disabled' ? { mode: id } :
                { mode: 'explicit', connection_id: id, connection_rev: Number(rev) },
            } }); } finally { await refresh(); }
          }); }}>
          <option value="inherit">继承项目默认</option><option value="disabled">关闭</option>
          {items.map((c) => <option key={c.id} value={c.id + ':' + c.config_version}>{c.name} · {c.model}</option>)}
          {choice?.mode === 'explicit' && !items.some((c) => c.id === choice.connection_id && c.config_version === choice.connection_rev)
            && <option value={choice.connection_id + ':' + choice.connection_rev}>已固定版本 v{choice.connection_rev}</option>}
        </select><small>{resolved?.state === 'disabled' ? '已关闭' : resolved?.state === 'configured'
          ? resolved.model + ' · v' + resolved.connection_rev : '未配置'}</small>
      </label>;
    })}<Alert value={action.error} />
  </div></details>;
}
