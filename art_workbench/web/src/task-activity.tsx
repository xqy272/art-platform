import { Button } from 'react-aria-components';
import { api, studio } from './api';
import type { Activity, Snapshot, Turn, Version } from './api';
import { href } from './navigation';
import type { Route } from './navigation';
import { Alert, useAction } from './ui';

const names: Record<string, string> = {
  scope: '请核对制作范围', approval: '等待生成批准', revision: '需要处理返工',
  planning: '正在安排后续制作', working: '正在制作', checking: '正在核对结果',
  partial: '已有部分成果', ready: '候选待审阅', attention: '需要处理',
};
const stepNames: Record<string, string> = {
  pending: '待开始', submitted: '已提交', completed: '文件已产出', blocked: '需要处理',
};
const workNames: Record<string, string> = {
  waiting_approval: '等待生成批准', queued: '待执行', running: '制作中', ready: '文件已产出',
  failed: '制作失败', stopped: '已停止', paused: '已暂停', acceptance_unknown: '受理待核对', interrupted: '执行中断',
};
const kinds: Record<string, string> = {
  image: '静态候选', sequence: '动画序列', character: '角色动作', video: '视频候选',
  pixel: '像素候选', ui: '界面候选', terrain: '地图候选', effect: '特效候选',
};

export function activityLabel(task: Activity) {
  return task.state === 'stopped' ? '已停止后续制作' : names[task.status] ?? '查看制作';
}

export function workStatusLabel(state: string) {
  return workNames[state] ?? '查看制作';
}

export function TaskActivity({ task, snapshot, turns, route, onPreview, onContinue, onRevise, refresh }: {
  task: Activity; snapshot: Snapshot; turns: Turn[]; route: Route;
  onPreview: (version: Version) => void; onContinue: (binding?: { id: string; rev: number }, text?: string) => Promise<void>; onRevise: () => void;
  refresh: () => Promise<void>;
}) {
  const action = useAction();
  const works = task.works.map((w) => snapshot.work.find((actual) => actual.id === w.id)).filter((w) => !!w);
  const candidates = task.versions.flatMap((entry) => {
    const asset = snapshot.assets.find((a) => a.id === entry.asset_id);
    const version = asset?.versions.find((v) => v.id === entry.id);
    return asset && version ? [{ asset, version }] : [];
  }).sort((a, b) => b.version.created_at.localeCompare(a.version.created_at) || b.version.id.localeCompare(a.version.id));
  const candidate = candidates[0];
  const associated = turns.filter((t) => task.turn_ids.includes(t.id));
  const running = task.active_turns.filter((t) => ['queued', 'running', 'waiting_work'].includes(t.state));
  const needsDecision = task.state === 'blocked' && !!task.decision;
  const softCanvas = needsDecision && task.decision?.kind === 'canvas' && task.decision.requires_choice === false;
  const pendingApproval = works.filter((w) => w.state === 'waiting_approval');
  const execute = (fn: () => Promise<unknown>) => void action.run(async () => { await fn(); await refresh(); });
  const target = (version: Version) => href({ project: snapshot.project.id, view: 'review',
    asset: version.asset_id, version: version.id, from: href(route).slice(1) });
  const recovery = associated.filter((t) => t.recovery?.can_resume);
  const latestAttemptFailed = !!associated.at(-1)?.error;
  return <article className="task-activity" aria-label={'制作事项：' + task.title}>
    <header className="between"><strong>{task.title}</strong>
      <span className="badge">{activityLabel(task)}</span></header>
    <p className="task-objective">{task.objective}</p>
    {candidate && <div className="task-candidate">
      <Button className="task-image" aria-label="预览当前候选" onPress={() => onPreview(candidate.version)}>
        <img src={candidate.version.media_url} alt={candidate.version.title ?? candidate.asset.name} /></Button>
      <div><strong>{candidate.version.title ?? candidate.asset.name}</strong>
        <p>{kinds[candidate.version.media_kind ?? 'image'] ?? '素材候选'} · {candidate.version.width} × {candidate.version.height}</p>
        <p className="muted">{candidate.asset.adoption.version_id === candidate.version.id
          ? '当前采用的版本' : '候选保留在项目中，尚需审阅。'}</p>
        <a className="button secondary" href={target(candidate.version)}>审阅这个候选</a>
      </div>
    </div>}
    {!!task.pending_outputs.length && <p className="task-remaining"><strong>尚未完成</strong>
      <span>{task.pending_outputs.map((label) => task.deliverables.find((d) => d.label === label)?.kind === 'sequence'
        && !label.endsWith('动画') ? label + '动画' : label).join('、')}</span></p>}
    {!!task.steps.length && (!candidate || task.state === 'needs_decision' || works.some((w) => w.state !== 'ready')) &&
      <ol className="task-steps">{task.steps.map((step) => {
      const work = works.find((w) => w.id === step.work_id);
      return <li key={step.id}><div><span>{step.title}</span>{step.summary && <p className="task-step-scope">{step.summary}</p>}</div>
        <small>{work ? workNames[work.state] ?? stepNames[step.state] : stepNames[step.state] ?? '等待处理'}</small></li>;
    })}</ol>}
    {task.state === 'needs_decision' && !running.length && <div className="task-decision">
      <strong>核对这次制作</strong><p>确认本次输入、处理步骤和交付范围后开始。涉及生成时，还会列出实际模型供你批准。</p>
      <div className="actions"><Button className="button primary" isDisabled={action.busy}
        onPress={() => execute(() => studio.planDecision(task.id, task.rev, task.proposal_hash, 'confirm'))}>按这份计划制作</Button>
        <Button className="button secondary" isDisabled={action.busy}
          onPress={() => execute(() => studio.planDecision(task.id, task.rev, task.proposal_hash, 'dismiss'))}>保留讨论</Button></div>
    </div>}
    {task.state === 'blocked' && task.decision && !running.length && <div className="task-decision">
      <strong>{softCanvas ? '制作提示' : '接下来处理'}</strong><p>{task.decision.summary}</p>
      {task.decision.detail && <p className="muted">{task.decision.detail}</p>}
      <div className="actions">{softCanvas && <Button className="button primary" isDisabled={action.busy}
        onPress={() => execute(async () => {
          const resolved = await studio.resolveReview(task, 'keep_canvas');
          await onContinue({ id: resolved.id, rev: resolved.rev });
        })}>沿用当前图继续</Button>}
      {task.decision.options.filter((o) => !softCanvas || o.id !== 'keep_canvas').map((option, i) => <Button key={option.id}
        className={'button ' + (softCanvas || i ? 'secondary' : 'primary')} isDisabled={action.busy}
        onPress={() => execute(() => studio.resolveReview(task, option.id))}>{option.label}</Button>)}
        {task.decision.kind === 'revision' && <Button className="button primary" isDisabled={action.busy}
          onPress={() => execute(() => onContinue(undefined,
            '请按已保存的检查结果继续修复，并完成原制作的剩余工序。保留已有成果和姿态，先提出具体修复方案；需要重新生成时先给出提案。'))}>按检查结果继续修复</Button>}
        {task.decision.kind === 'revision' && <Button className="button secondary" onPress={onRevise}>补充其他要求</Button>}
      </div>
    </div>}
    {pendingApproval.map((work) => <div className="task-decision" key={work.id}>
      <strong>批准这次生成</strong><p>{work.title ?? '生成素材'} · {work.connection?.name} · {work.connection?.model}</p>
      <p className="muted">本次 1 项请求；实际费用由服务商结算。批准后才会发送。</p>
      <details><summary>查看生成要求与确切输入</summary><p>{String(work.params.prompt ?? '')}</p>
        <pre>{JSON.stringify({ input: work.base_version_id, refs: work.refs, size: work.params.size, connection: work.connection }, null, 2)}</pre></details>
      <div className="actions"><Button className="button primary" isDisabled={action.busy}
        onPress={() => execute(() => api.control(work.id, { action: 'approve', proposal_hash: work.proposal_hash }))}>批准这次生成</Button>
        <Button className="button secondary" isDisabled={action.busy}
          onPress={() => execute(() => api.control(work.id, { action: 'stop' }))}>取消这次生成</Button></div>
    </div>)}
    {latestAttemptFailed && <p className="task-attempt-note" role="status">上次续作未完成，已有成果和原目标已保留。</p>}
    <Alert value={action.error} />
    <div className="actions">
      {!running.length && !pendingApproval.length && !needsDecision && task.state !== 'needs_decision' && task.state !== 'dismissed'
        && (!!task.pending_outputs.length || !!task.attempt_errors.length || task.state === 'blocked') &&
        <Button className="button primary" isDisabled={action.busy} onPress={() => execute(() => onContinue())}>继续这项制作</Button>}
      {recovery.filter((t) => typeof t.error === 'object' && t.error?.code === 'context_budget_exceeded').slice(-1).map((t) =>
        <Button key={t.id} className="button secondary" isDisabled={action.busy}
          onPress={() => execute(() => studio.control(t.id, 'resume'))}>从记录继续</Button>)}
      {!!running.length && <Button className="button secondary" isDisabled={action.busy}
        onPress={() => execute(async () => { for (const t of running) await studio.control(t.id, 'stop'); })}>停止后续步骤</Button>}
      {!running.length && needsDecision && task.active_turns.some((t) => t.state === 'waiting_decision') &&
        <Button className="button secondary" isDisabled={action.busy} onPress={() => execute(async () => {
          for (const t of task.active_turns.filter((t) => t.state === 'waiting_decision')) await studio.control(t.id, 'stop');
        })}>停止后续步骤</Button>}
    </div>
    <details className="task-details"><summary>制作详情与记录{candidates.length > 1 ? ' · ' + candidates.length + ' 个版本' : ''}</summary>
      {candidates.slice(1).map(({ asset, version }) => <a className="task-history" key={version.id} href={target(version)}>
        {version.title ?? asset.name} · {version.width} × {version.height} · {version.id.slice(-6)}</a>)}
      {task.review?.note && <p>{task.review.note}</p>}
      <pre>{JSON.stringify({ steps: task.steps, attempts: task.attempt_errors, plan: task.id, revision: task.rev }, null, 2)}</pre>
    </details>
  </article>;
}
