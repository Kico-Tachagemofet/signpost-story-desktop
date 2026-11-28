import React, { useEffect, useMemo, useRef, useState } from 'react';
import { narrativeStyleLabel } from './settings.js';
import { discussionReply, discussionReplyStatus, discussionUpdateNotice } from './director-user.js';

const MODES = [
  ['off', '关闭 · 不调度'],
  ['shadow', '影子 · 只记录本会触发'],
  ['pre_beat', '拍前指导 · 旧语义'],
  ['on', '按需导演 · 演员请求 / 探针'],
];
const TASK_STATUS = {
  queued: '已排队', running: '进行中', answered: '已答复', continued_without_direction: '已无指导继续',
  insufficient_context: '材料缺口', awaiting_main_director: '待主导演（未配置）',
  failed: '失败', invalid_output: '导演回复格式不正确', cancelled: '已取消',
  outcome_unknown: '原结果未知', interrupted: '已中断', stale: '基线已失效', save_pending: '本地保存待确认',
};
const PHASE = {
  waiting_next_input: '待下轮输入复核', current_beat_blocked: '当前拍等待导演',
  continuation_pending: '导演已答复，待续演', director_running: '导演进行中',
  probe_running: '探针检查中', waiting_probe: '等待探针检查', awaiting_user: '待你处理',
};
const PROBE_STATUS = {
  continue: '放行', director_review: '交导演裁量', insufficient_context: '材料回查',
  failed: '失败', outcome_unknown: '原结果未知', cancelled: '已取消', invalid_output: '交付未通过合同',
  unconfigured: '探针未配置', interrupted: '已中断', stale: '目标已失效', save_pending: '保存待确认',
  deferred: '并发忙，未检查',
};
const TASK_RETRYABLE = new Set(['insufficient_context', 'awaiting_main_director', 'failed', 'invalid_output', 'cancelled', 'outcome_unknown', 'interrupted', 'stale', 'save_pending']);
const PROBE_RETRYABLE = new Set(['failed', 'outcome_unknown', 'interrupted', 'invalid_output', 'unconfigured', 'cancelled', 'deferred']);
const formatUsageText = usage => {
  if (!usage || typeof usage !== 'object') return '';
  const parts = [];
  if (usage.input_tokens != null) parts.push(`输入 ${usage.input_tokens}`);
  if (usage.output_tokens != null) parts.push(`输出 ${usage.output_tokens}`);
  const extra = [];
  if (usage.cache_read_input_tokens) extra.push(`缓存命中 ${usage.cache_read_input_tokens}`);
  if (usage.reasoning_tokens) extra.push(`思考 ${usage.reasoning_tokens}`);
  if (!parts.length && !extra.length) return '已记录用量';
  const main = parts.length ? `${parts.join(' · ')} tokens` : '';
  return [main, ...extra].filter(Boolean).join(' · ');
};
const V1_BLOCKED = new Set(['failed', 'invalid_output', 'cancelled', 'interrupted', 'outcome_unknown', 'stale', 'defer', 'escalate', 'save_pending']);
const text = error => typeof error === 'string' ? error : error?.detail || error?.message || '这次操作尚未完成。';

function References({ refs = [] }) {
  if (!refs.length) return <small className="muted">没有附加来源引用</small>;
  return <small className="material-id">来源：{refs.join(' · ')}</small>;
}

const BLOCK_NAMES = {
  place_arrival: '首次到达', place_revisit: '重访与在场更新', anomaly_recognition: '异常辨认',
  investigation: '主动调查', relationship_interaction: '关系互动', travel_transition: '旅行与过程过渡',
};
const SCALE_NAMES = { moment: '局部片刻', exchange: '完整话头', scene: '同场经验', sequence: '已授权连续步骤' };
const LENGTH_NAMES = { brief: '简短', standard: '标准', expanded: '充分展开' };

function Expression({ expression }) {
  const assembly = expression?.assembly;
  const presentation = assembly?.presentation;
  return <section aria-label="本轮表达">
    <h4>本轮表达</h4>
    {!expression?.recorded ? <p className="muted">还没有实际生成记录。</p> : <>
      <p className="field-note">最近一次实际演员请求 · {expression.call_id} · {expression.status}。查看此处只读取原记录。</p>
      <p><strong>文风：</strong>{narrativeStyleLabel(expression.mode)}</p>
      {assembly ? <>
        <p><strong>场景积木：</strong>{presentation?.blocks?.length ? presentation.blocks.map(id => BLOCK_NAMES[id] || id).join(' → ') : '常驻基底'}</p>
        <p><strong>规模：</strong>{SCALE_NAMES[presentation?.scale] || '随当前材料'} · <strong>篇幅软目标：</strong>{LENGTH_NAMES[presentation?.length] || '随焦点与停点'}</p>
        {presentation?.narrative_stop && <p><strong>停点：</strong>{presentation.narrative_stop}</p>}
        <p><strong>演员模型：</strong>{assembly.model_match?.model || '未报告模型名'} · {assembly.adapter_ids?.includes('gpt_positive_actor') ? 'GPT 正向表达适配' : '未附加模型适配'}</p>
        <p><strong>指导版本：</strong>{assembly.guidance_id ? `${assembly.guidance_id} r${assembly.guidance_revision}` : '没有附加指导'} · 清单 {assembly.manifest_version}</p>
        <details><summary>表达来源与模型匹配依据</summary>
          <p>{assembly.model_match?.reason} · {assembly.model_match?.pattern}</p>
          <ul>{(assembly.sources || []).map(source => <li key={source.id}>{source.id} · {source.file}</li>)}</ul>
        </details>
      </> : <p className="muted">本次沿用原文风提示，没有场景积木装配。</p>}
    </>}
  </section>;
}

function Direction({ direction, v2 = false }) {
  if (!direction) return <p className="muted">当前没有可注入演员的有效指导。</p>;
  const id = direction.guidance_id || direction.direction_id;
  const revision = direction.guidance_revision ?? direction.direction_revision;
  return <div className="material-reference">
    <span>当前指导 · {direction.status || 'unknown'} · <code>{id}</code> · r{revision}</span>
    <p><strong>重心：</strong>{direction.focus}</p>
    {direction.scene_arrangement && <p><strong>场面安排：</strong>{direction.scene_arrangement}</p>}
    {(direction.techniques || []).length > 0 && <ul>{direction.techniques.map((row, index) => <li key={index}>{row}</li>)}</ul>}
    {direction.style && <p><strong>风格：</strong>{direction.style}</p>}
    <small>适用范围：{direction.scope?.kind || '未声明'} · 场景 {direction.scope?.scene_id || '—'} · 拍 {direction.scope?.beat_id || '—'}</small><br />
    <References refs={direction.basis?.source_refs || direction.source_refs || []} />
    {(direction.followup_conditions || []).length > 0 && <ul>{direction.followup_conditions.map((row, index) => <li key={index}>{row.text || row.kind}</li>)}</ul>}
    {direction.invalidated_reason && <p className="field-error">失效原因：{direction.invalidated_reason}</p>}
  </div>;
}

export function DirectorPanel({ state, client, onOpenSettings, onOpenDiscussion, embedded = false }) {
  const snapshot = state.director;
  const detailsRef = useRef(null);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [message, setMessage] = useState('');
  const [taskId, setTaskId] = useState('');
  const [taskDetail, setTaskDetail] = useState(null);
  const [probeId, setProbeId] = useState('');
  const [probeDetail, setProbeDetail] = useState(null);
  const [feedback, setFeedback] = useState('');
  const [feedbackScope, setFeedbackScope] = useState('scene');
  const [legacyId, setLegacyId] = useState('');
  const [legacyDetail, setLegacyDetail] = useState(null);
  const pending = state.directorPending;
  const mode = snapshot?.mode || state.settings?.director?.mode || 'off';
  const scopeKey = JSON.stringify([mode, state.game?.game_id || null, state.game?.branch_id || null, client.epoch]);
  const lastScope = useRef(scopeKey);

  const tasks = useMemo(() => snapshot?.v2_tasks || [], [snapshot?.v2_tasks]);
  const probes = useMemo(() => snapshot?.probe_tasks || [], [snapshot?.probe_tasks]);
  const reviews = useMemo(() => snapshot?.reviews || [], [snapshot?.reviews]);
  const probe = snapshot?.probe || state.settings?.director?.probe || { enabled: false };
  const guidance = snapshot?.v2_guidance || snapshot?.current_direction || null;
  const notes = snapshot?.v2_notes?.effective || [];

  const pendingTaskId = state.directorPending?.taskId || state.directorPending?.reviewId;
  const effectiveTaskId = (taskId && tasks.some(row => row.task_id === taskId))
    ? taskId
    : (pendingTaskId && tasks.some(row => row.task_id === pendingTaskId) ? pendingTaskId : tasks.at(-1)?.task_id || '');
  const pendingProbeId = state.directorPending?.probeId;
  const effectiveProbeId = (probeId && probes.some(row => row.probe_id === probeId))
    ? probeId
    : (pendingProbeId && probes.some(row => row.probe_id === pendingProbeId) ? pendingProbeId : probes.at(-1)?.probe_id || '');

  useEffect(() => {
    if (!embedded && state.directorPending?.blocking && detailsRef.current) detailsRef.current.open = true;
  }, [embedded, state.directorPending?.phase, state.directorPending?.reviewId, state.directorPending?.blocking]);
  useEffect(() => { setTaskDetail(null); }, [effectiveTaskId]);
  useEffect(() => { setProbeDetail(null); }, [effectiveProbeId]);

  const listedTask = tasks.find(row => row.task_id === effectiveTaskId) || null;
  const selectedTask = taskDetail?.task?.task_id === effectiveTaskId ? { ...listedTask, ...taskDetail.task } : listedTask;
  const selectedReply = discussionReply(selectedTask) || selectedTask?.reply;
  const manualTask = selectedTask?.requested_by === 'ada' || Boolean(selectedTask?.user_target || selectedTask?.resolved_target);
  const retryBlocked = !manualTask && TASK_RETRYABLE.has(selectedTask?.status)
    ? Object.hasOwn(listedTask || {}, 'retry_blocked') ? listedTask.retry_blocked : selectedTask?.retry_blocked : null;
  const taskRetryable = !manualTask && TASK_RETRYABLE.has(selectedTask?.status) && !retryBlocked;
  const selectedProbe = probes.find(row => row.probe_id === effectiveProbeId) || null;
  const selectedLegacy = reviews.find(row => row.review_request_id === legacyId) || reviews.at(-1) || null;
  const lastPlayer = state.events.findLast(event => event.type === 'player.action');
  const hasNarration = Boolean(selectedLegacy?.beat_id && state.events.some(event => event.type === 'narration.rendered' && event.beat_id === selectedLegacy.beat_id));
  const legacyNeedsChoice = Boolean(selectedLegacy && (V1_BLOCKED.has(selectedLegacy.status) || selectedLegacy.status === 'continuation_failed')
    && lastPlayer?.event_id === selectedLegacy.trigger_event_id && !hasNarration && !state.call);

  const run = async (operation, success = '') => {
    if (busyRef.current || busy) return null;
    const epoch = client.epoch;
    busyRef.current = true; setBusy(true); setMessage('');
    try {
      const result = await operation();
      if (client.epoch !== epoch) return null;
      if (success) setMessage(result?.synced === false ? '已保存在本机；引擎同步仍待完成。' : success);
      return result;
    } catch (failure) { if (client.epoch === epoch) setMessage(text(failure)); return null; }
    finally { if (client.epoch === epoch) { busyRef.current = false; setBusy(false); } }
  };
  useEffect(() => {
    if (lastScope.current === scopeKey) return;
    lastScope.current = scopeKey;
    busyRef.current = false; setBusy(false); setMessage('');
    setTaskId(''); setTaskDetail(null); setProbeId(''); setProbeDetail(null); setLegacyId(''); setLegacyDetail(null);
  }, [scopeKey]);

  const Panel = embedded ? 'section' : 'details';
  const heading = <><strong>导演资料与记录</strong><span className="muted"> · {MODES.find(row => row[0] === mode)?.[1] || mode}{snapshot?.probe?.enabled ? ' · 探针开' : ''}{pending ? ` · ${PHASE[pending.phase] || pending.phase}` : ''}</span></>;
  return <Panel ref={detailsRef} className="director-work notice" aria-label="导演工作">
    {embedded ? <div className="director-heading">{heading}</div> : <summary>{heading}</summary>}
    <div className="detail-body">
      <div className="row wrap"><button type="button" className="text-button" disabled={busy || !state.game || state.readOnly} onClick={() => void run(() => client.refreshDirector(), '导演记录已刷新。')}>刷新记录</button>{onOpenSettings && <button type="button" className="text-button" onClick={onOpenSettings}>导演与探针设置</button>}{onOpenDiscussion && <button type="button" className="text-button" onClick={onOpenDiscussion}>打开导演聊天</button>}</div>
      {(state.directorError || message) && <p className={state.directorError ? 'field-error' : 'field-note'} role="status">{state.directorError || message}</p>}
      {pending && <div className="notice" role="status"><strong>{PHASE[pending.phase] || pending.phase}</strong>
        <span className="muted"> · {TASK_STATUS[pending.status] || pending.status}</span>
        {pending.phase === 'waiting_next_input' && <p>请求已保存；你现在可以继续落笔，导演会在下一句输入到来后判断。</p>}
        {pending.phase === 'current_beat_blocked' && <p>当前拍没有提交正文；同一输入只会在导演答复后演一次。</p>}
        {pending.phase === 'continuation_pending' && <p>导演已经答复；点击“继续这一拍”让演员沿答复续演，不会重发玩家输入或规则结果。</p>}
        {pending.phase === 'waiting_probe' && <p>下一句已经保存；本次探针检查完成后才继续，不会先用旧指导生成下一拍。</p>}
      </div>}
      {!snapshot && <p className="muted">{state.readOnly ? '只读文件回看暂不提供在线导演投影；可在时间线查看原导演事件。' : '正在读取导演工作视图…'}</p>}
      {snapshot && <>
        <section aria-label="导演版本与用途">
          <h4>底稿、笔记与当前指导</h4>
          <p><strong>{snapshot.prep?.prep_id || '这个模组尚未挂载手写底稿'}</strong>{snapshot.prep?.prep_version ? ` · ${snapshot.prep.prep_version}` : ''}</p>
          <p>笔记 r{snapshot.v2_notes?.notes_revision ?? snapshot.notes_revision} · 指导流 r{snapshot.v2_guidance_revision ?? snapshot.direction_revision} · 当前分支 {snapshot.branch_id}</p>
          <div className="row wrap">{Object.values(snapshot.model_purposes || {}).map(role => <small key={role.purpose} className="tag">
            {role.purpose === 'director' ? '主导演' : role.purpose === 'director_probe' ? '探针' : '轻指导'}：{role.mode === 'inherited' ? `沿用${role.effective_role}` : role.state === 'ready' ? `${role.provider?.id} · ${role.model || (role.provider?.kind === 'codex_cli' ? '受限进程内置默认' : '命令行默认')}` : '尚未配置'}
          </small>)}</div>
          <Direction direction={guidance} v2 />
          {notes.length > 0 && <details><summary>本局有效笔记（{notes.length} 条，历史另存）</summary><ul>{notes.map(row => <li key={row.note_id}><strong>{row.kind}</strong> · {row.text} <small className="muted">（{row.status} · {row.note_id}）</small></li>)}</ul></details>}
          {snapshot.prep && <details><summary>查看手写底稿与初始来源</summary><pre>{JSON.stringify(snapshot.prep, null, 2)}</pre></details>}
        </section>
        <Expression expression={snapshot.expression} />
        <section aria-label="导演任务">
          <div className="row between"><h4>导演任务</h4><span className="muted">{tasks.length} 条</span></div>
          {tasks.length === 0 ? <p className="muted">还没有导演任务。普通拍没有演员请求时不会生成任务。</p> : <>
            <label>选择任务 <select aria-label="导演任务" value={effectiveTaskId} disabled={busy} onChange={event => setTaskId(event.target.value)}>
              {tasks.map(row => <option key={row.task_id} value={row.task_id}>{row.task_id} · {row.timing === 'before_current' ? '当前拍' : '拍后'} · {discussionReplyStatus(row, TASK_STATUS[row.status] || row.status)}</option>)}
            </select></label>
            {selectedTask && <div className="material-reference">
              <p><strong>{discussionReplyStatus(selectedTask, TASK_STATUS[selectedTask.status] || selectedTask.status)}</strong> · {selectedTask.task_id} · {selectedTask.timing === 'before_current' ? '当前拍先请导演' : '拍后请求'}</p>
              {(selectedTask.questions || []).map((question, index) => <p key={index}><strong>问题：</strong>{question}</p>)}
              {selectedReply && <p><strong>答复：</strong>{selectedReply.text}</p>}
              {selectedReply?.gap && <p><strong>缺口：</strong>{selectedReply.gap}</p>}
              {selectedTask.chat_reply && <p className="field-note">{discussionUpdateNotice(selectedTask)}</p>}
              {selectedTask.chat_reply && <p>正式交付：{TASK_STATUS[selectedTask.status] || selectedTask.status}</p>}
              <References refs={selectedTask.reply?.evidence_refs || selectedTask.material_refs || []} />
              {(selectedTask.notes_applied || []).length > 0 && <p>笔记：{selectedTask.notes_applied.map(row => `${row.op}:${row.note_id}`).join('、')}</p>}
              <p>指导处理：{selectedTask.guidance_action || 'keep'}{selectedTask.guidance_id ? ` · ${selectedTask.guidance_id} r${selectedTask.guidance_revision}` : ''}</p>
              {(selectedTask.followup_conditions || []).length > 0 && <ul>{selectedTask.followup_conditions.map((row, index) => <li key={index}>{row.text}</li>)}</ul>}
              {(selectedTask.unresolved || []).length > 0 && <ul>{selectedTask.unresolved.map((row, index) => <li key={index}>{row.owner}：{row.text}</li>)}</ul>}
              {selectedTask.error && <p className="field-error">{selectedTask.error.code || 'ERROR'}：{text(selectedTask.error)}</p>}
              {selectedTask.usage && <p>用量：{formatUsageText(selectedTask.usage)}</p>}
              <div className="row wrap">
                <button type="button" className="button small" disabled={busy} onClick={() => void run(async () => {
                  const result = await client.getDirectorTask(selectedTask.task_id); setTaskDetail(result); return result;
                }, '已查询原任务与模型尝试；没有发起新调用。')}>查询原任务</button>
                {!manualTask && ((selectedTask.runtime && selectedTask.status !== 'running' && selectedTask.status !== 'queued')
                  || (selectedTask.status === 'answered' && selectedTask.timing === 'before_current')
                  || TASK_RETRYABLE.has(selectedTask.status))
                  ? <button type="button" className="button small" disabled={busy || snapshot.busy}
                      onClick={() => void run(() => client.continueDirectorTask(selectedTask.task_id), '已明确请求演员继续原挂起拍；不会重复规则动作。')}>继续 / 无指导继续</button> : null}
              </div>
              {manualTask && <p className="field-note">这是聊天讨论任务，请从右侧“导演”窗回到原讨论，查询、追问或继续。</p>}
              {retryBlocked && <div className="notice">
                <p>{retryBlocked.detail}</p>
                {onOpenDiscussion && <button type="button" className="button small" onClick={onOpenDiscussion}>对当前正文发起新判断</button>}
              </div>}
              {taskRetryable && <div className="notice">
                <p>重试会再次调用导演模型；原交付与用量保留。不会自动重试，也不会自动升级。</p>
                <button type="button" className="button small primary" disabled={busy || snapshot.busy || mode !== 'on'}
                  onClick={() => void run(() => client.retryDirectorTask(selectedTask.task_id), '重试已发起；演员会等本次答复。')}>明确重试（新模型调用）</button>
                {mode !== 'on' && <small className="field-note">重试前请先切换到按需导演。</small>}
              </div>}
              <details><summary>完整任务、补读覆盖与调用</summary><pre>{JSON.stringify({ task: selectedTask, read_results: taskDetail?.read_results, model_attempts: taskDetail?.model_attempts }, null, 2)}</pre></details>
            </div>}
          </>}
        </section>
        <section aria-label="报警探针记录">
          <div className="row between"><h4>探针记录</h4><span className="muted">{probes.length} 条 · {probe.enabled ? '记录中' : '未开启'}</span></div>
          <p className="field-note">探针只在正式正文提交后检查一次；流式草稿不触发，查看与重开不调用模型。失败或未知可查询、明确重试或跳过。</p>
          {probes.length === 0 ? <p className="muted">还没有探针记录。</p> : <>
            <label>选择记录 <select aria-label="探针记录" value={effectiveProbeId} disabled={busy} onChange={event => setProbeId(event.target.value)}>
              {probes.map(row => <option key={row.probe_id} value={row.probe_id}>{row.probe_id} · {PROBE_STATUS[row.status] || row.status}</option>)}
            </select></label>
            {selectedProbe && <div className="material-reference">
              <p><strong>{PROBE_STATUS[selectedProbe.status] || selectedProbe.status}</strong> · {selectedProbe.probe_id} · 目标 {selectedProbe.target?.event_id || '—'}</p>
              {selectedProbe.issue && <p><strong>判断：</strong>{selectedProbe.issue}</p>}
              {selectedProbe.director_question && <p><strong>待裁量 / 回查：</strong>{selectedProbe.director_question}</p>}
              {(selectedProbe.evidence || []).map((row, index) => <div key={index}><p>{row.quote}</p><References refs={[row.source_id]} /></div>)}
              {selectedProbe.source_coverage && <p>覆盖：{selectedProbe.source_coverage.sources ?? '—'} 个来源</p>}
              {selectedProbe.error && <p className="field-error">{selectedProbe.error.code || 'ERROR'}：{text(selectedProbe.error)}</p>}
              <p>处理：{selectedProbe.handled?.kind || 'none'}{selectedProbe.handled?.request_id ? ` · ${selectedProbe.handled.request_id}` : ''}</p>
              <div className="row wrap">
                <button type="button" className="button small" disabled={busy} onClick={() => void run(async () => {
                  const result = await client.getDirectorProbe(selectedProbe.probe_id); setProbeDetail(result); return result;
                }, '已查询原探针；没有发起新调用。')}>查询原探针</button>
                <button type="button" className="button small" disabled={busy || snapshot.busy}
                  onClick={() => void run(() => client.skipDirectorProbe(selectedProbe.probe_id), '已跳过本次检查；仍有效的指导可继续。')}>跳过本次检查</button>
              </div>
              {PROBE_RETRYABLE.has(selectedProbe.status) && <div className="notice">
                <p>重试会再次调用探针模型；原记录保留。</p>
                <button type="button" className="button small" disabled={busy || snapshot.busy}
                  onClick={() => void run(() => client.retryDirectorProbe(selectedProbe.probe_id), '探针重试已发起。')}>明确重试探针</button>
              </div>}
              <details><summary>完整探针记录与调用</summary><pre>{JSON.stringify({ probe: selectedProbe, model_attempts: probeDetail?.model_attempts }, null, 2)}</pre></details>
            </div>}
          </>}
        </section>
        <details aria-label="场外反馈"><summary>反馈历史与范围（高级）</summary>
          <p className="field-note">反馈按场外备注保存。拍与场景反馈限原场景，分支反馈可跨场景；来源仍有效且成功采用时才完成一次参考。失败、补读或保存未确认不消费；旧记录可回看或明确关联。</p>
          <label className="full">反馈内容<textarea value={feedback} disabled={busy || state.readOnly} onChange={event => setFeedback(event.target.value)} rows={2} /></label>
          <div className="row wrap">
            <label>适用范围 <select value={feedbackScope} disabled={busy || state.readOnly} onChange={event => setFeedbackScope(event.target.value)}>
              <option value="scene">当前场景</option><option value="beat">当前拍</option><option value="branch">整个分支</option>
            </select></label>
            <button type="button" className="button small" disabled={busy || !feedback.trim() || state.readOnly}
              onClick={() => void run(async () => {
                const result = await client.sendDirectorFeedback(feedback.trim(), { kind: feedbackScope,
                  scene_id: state.game?.scene?.scene_id || null,
                  beat_id: state.events.findLast(event => event.type === 'player.action')?.beat_id || null });
                setFeedback(''); return result;
              }, '反馈已记录，供后续相关判断；没有立即发起导演处理。')}>保存反馈，稍后参考</button>
          </div>
          {(snapshot.feedback || []).length > 0 && <ul>{snapshot.feedback.slice(-5).map(row => <li key={row.feedback_id}>{row.text} <small className="muted">（{row.scope?.kind} · {({ consumed: '已参考', pending_once: '待一次相关判断', explicit_link_required: '需明确关联' })[row.delivery_state] || '原记录'}{row.consumed_by_task_id ? ` · ${row.consumed_by_task_id}` : ''}）</small></li>)}</ul>}
        </details>
        {reviews.length > 0 && <section aria-label="旧拍前审核">
          <h4>旧拍前审核（director/1）</h4>
          <p className="field-note">旧记录按原语义显示；新的演员请求与探针在 director/2 任务中。</p>
          <label>选择旧记录 <select aria-label="旧导演审核记录" value={selectedLegacy?.review_request_id || ''} disabled={busy} onChange={event => setLegacyId(event.target.value)}>
            {reviews.map(row => <option key={row.review_request_id} value={row.review_request_id}>{row.review_request_id} · {row.status} · g{row.generation ?? 0}</option>)}
          </select></label>
          {selectedLegacy && <div className="material-reference">
            <p><strong>{selectedLegacy.status}</strong> · {(selectedLegacy.reasons || []).join('、') || '—'} · 模式 {selectedLegacy.execution_mode || '—'}</p>
            <References refs={selectedLegacy.material_refs || selectedLegacy.baseline?.source_refs || []} />
            {(selectedLegacy.rationale || []).map((row, index) => <p key={index}>{row.text}</p>)}
            {selectedLegacy.error && <p className="field-error">{text(selectedLegacy.error)}</p>}
            <div className="row wrap">
              <button type="button" className="button small" disabled={busy} onClick={() => void run(async () => {
                const result = await client.getDirectorReview(selectedLegacy.review_request_id); setLegacyDetail(result); return result;
              }, '已查询原审核；没有发起新调用。')}>查询旧原任务</button>
              {legacyNeedsChoice && <button type="button" className="button small" disabled={busy || snapshot.busy}
                onClick={() => void run(() => client.continueDirectorWithout(selectedLegacy.review_request_id), '已明确无指导继续；不会调用导演。')}>无指导继续</button>}
            </div>
            {legacyNeedsChoice && <div className="notice">
              <p>重试会再次调用轻指导模型。</p>
              <button type="button" className="button small" disabled={busy || snapshot.busy || mode !== 'pre_beat'}
                onClick={() => void run(() => client.retryDirectorReview(selectedLegacy.review_request_id), '旧审核重试已发起。')}>明确重试（新模型调用）</button>
            </div>}
            <details><summary>完整旧交付</summary><pre>{JSON.stringify(legacyDetail || selectedLegacy, null, 2)}</pre></details>
          </div>}
        </section>}
        <p className="field-note">本棒不含自动背团、新 Codex 适配、完整支线生成器或独立 CLI 产品界面。支线只读现有记录；没有框架时明确返回缺口。</p>
      </>}
    </div>
  </Panel>;
}
