import React, { useEffect, useMemo, useRef, useState } from 'react';
import { requestId } from './client.js';
import { deriveSession } from './events.js';
import { currentDirectorWork, directorStatusName } from './beat-trace-client.js';
import { allowedDiscussionActions, createDiscussionTicket, discussionCanRetry, discussionContextChanged, discussionContinuationPending, discussionReply, discussionReplyStatus, discussionScope, discussionTargetKey,
  discussionTargets, discussionUpdateNotice, hasDiscussionReply, publicAttemptRows, readDiscussionTickets, sameDiscussionGame, sameDiscussionScene,
  settleDiscussionTicket, storedDiscussionFromEvents, storeDiscussionTicket } from './director-user.js';

const statusName = status => ({ prepared: '原请求已保留', queued: '已排队', running: '导演处理中', answered: '导演已答复',
  outcome_unknown: '原结果尚未确认', recorded: '原记录可查', rejected: '本次未完成', stale: '原目标已失效',
  failed: '导演处理失败', invalid_output: '导演回复格式不正确', insufficient_context: '仍需材料', awaiting_main_director: '等待主导演配置',
  cancelled: '已取消', interrupted: '已中断', save_pending: '本地结果待收好' })[status] || status || '尚未读回';
const safeStorage = () => { try { return globalThis.localStorage; } catch { return null; } };
const readTask = result => result?.task ? { ...result.task, resolved_target: result.task.resolved_target || result.resolved_target } : null;
const staleError = value => value?.code === 'DIRECTOR_USER_TARGET_STALE' || value?.code === 'DIRECTOR_USER_REQUEST_REUSED';
const resultStaleForTask = task => task?.target_state === 'stale' || task?.status === 'stale' || staleError(task?.error);
const knownRejection = failure => failure?.status >= 400 && failure.status < 500 && !String(failure.code || '').includes('SAVE_PENDING');
const hasUsableReply = hasDiscussionReply;
const replyFormatFailure = task => {
  if (task?.status !== 'invalid_output' && task?.error?.code !== 'DIRECTOR_CONTRACT_INVALID') return null;
  const detail = typeof task?.error?.detail === 'string' ? task.error.detail : '';
  return { summary: '导演回复格式不正确，尚未得到可用答复。',
    reason: detail.includes('notes_ops') && detail.includes('kind') ? '导演提交的场景笔记用了当前不支持的操作，因此这条答复还不能使用。' : '这次返回的内容没有按需要的回复格式填写，需要重新生成。' };
};

const formatUsageText = usage => {
  if (!usage || typeof usage !== 'object') return '供应商未报告用量';
  const parts = [];
  if (usage.input_tokens != null) parts.push(`输入 ${usage.input_tokens}`);
  if (usage.output_tokens != null) parts.push(`输出 ${usage.output_tokens}`);
  if (usage.cache_read_input_tokens) parts.push(`缓存命中 ${usage.cache_read_input_tokens}`);
  if (usage.reasoning_tokens) parts.push(`思考 ${usage.reasoning_tokens}`);
  return parts.length ? `${parts.join(' · ')} tokens` : '已记录用量';
};

function Calls({ detail, task }) {
  const calls = task?.director_calls || detail?.director_calls || [], attempts = publicAttemptRows(detail?.model_attempts);
  return <details className="director-discussion-calls"><summary>导演实际调用与用量 · {calls.length ? `${calls.length}条已记录调用` : '查看原尝试状态'}</summary>
    <p>这里是导演调用。返回的演员编号为空，只表示尚未启动演员；排队或运行中尚无记录，不代表没有发送或不计费。</p>
    {calls.length > 0 && <ul>{calls.map((row, index) => <li key={row.call_id || index}><strong>{row.purpose || '用途未报告'} · {row.model || '模型未报告'}</strong><span>{row.status} · {row.call_id}</span><span>{row.usage ? formatUsageText(row.usage) : '供应商未报告用量'}</span></li>)}</ul>}
    {attempts.length > 0 ? <ul>{attempts.map((row, index) => <li key={row.id || index}>{row.id || '尝试编号未报告'} · {row.phase || '状态未报告'} · {row.delivery?.state || '交付状态未报告'}{row.usage && <span> · {formatUsageText(row.usage)}</span>}</li>)}</ul>
      : <p>原模型尝试详情尚未读回，可查询原任务；不会在这里自动重试。</p>}
  </details>;
}

export function DirectorDiscussion({ state, client, onOpenSettings, onOpenRecords, onLocate, onOpenBeatTrace, visible = true, compact = false }) {
  const choices = useMemo(() => discussionTargets(state), [state.events, state.director, state.game]);
  const scopeKey = JSON.stringify([state.game?.game_id, state.game?.branch_id, client.epoch]);
  const [choice, setChoice] = useState(null), [text, setText] = useState(''), [replyTo, setReplyTo] = useState(null);
  const [ticket, setTicket] = useState(null), [history, setHistory] = useState([]), [detail, setDetail] = useState(null);
  const [drafting, setDrafting] = useState(true), [busy, setBusy] = useState(false), [message, setMessage] = useState('');
  const [errorDetail, setErrorDetail] = useState('');
  const [retryAck, setRetryAck] = useState(false), [newAck, setNewAck] = useState(false), [feedbackIds, setFeedbackIds] = useState([]);
  const active = useRef(true), working = useRef(false), generation = useRef(0);
  const acceptedSnapshot = useRef(null);
  const eventRecovery = useRef({ scopeKey: null, allowed: false });
  const messagesRef = useRef(null), followTail = useRef(true);
  useEffect(() => { active.current = true; return () => { active.current = false; generation.current++; }; }, []);
  const persist = (value, source = state) => {
    eventRecovery.current.allowed = false;
    storeDiscussionTicket(source, value, safeStorage());
    if (active.current && sameDiscussionGame(state, value.binding)) {
      setTicket(value); setHistory(old => { const index = old.findIndex(row => row.body.request_id === value.body.request_id); return index < 0 ? [...old, value] : old.map((row, i) => i === index ? value : row); });
    }
  };
  const selectTicket = value => { eventRecovery.current.allowed = false; generation.current++; setErrorDetail(''); setTicket(value); setText(value.body.text); setChoice({ target: value.target, label: value.label, excerpt: value.excerpt, key: discussionTargetKey(value.target) });
    setDrafting(false); setReplyTo(value.body.reply_to_task_id || null); setDetail(null); setMessage('已选择这条讨论。'); setRetryAck(false); setNewAck(false); };
  useEffect(() => {
    generation.current++; working.current = false; followTail.current = true; acceptedSnapshot.current = null; setBusy(false); setMessage(''); setErrorDetail(''); setDetail(null); setRetryAck(false); setNewAck(false); setFeedbackIds([]);
    const records = readDiscussionTickets(state, safeStorage()), saved = records.at(-1) || storedDiscussionFromEvents(state);
    eventRecovery.current = { scopeKey, allowed: !saved && records.length === 0 };
    setHistory(saved && !records.some(row => row.body.request_id === saved.body.request_id) ? [...records, saved] : records); setTicket(saved); setText(saved?.body.text || ''); setReplyTo(saved?.body.reply_to_task_id || null);
    setChoice(saved ? { target: saved.target, label: saved.label, excerpt: saved.excerpt, key: discussionTargetKey(saved.target) } : choices[0] || null); setDrafting(!saved);
  }, [scopeKey]);
  useEffect(() => {
    if (eventRecovery.current.scopeKey !== scopeKey || !eventRecovery.current.allowed
        || !state.game || state.loading || ticket || history.length || text.trim() || busy || working.current) return;
    const saved = storedDiscussionFromEvents(state);
    if (!saved) return;
    eventRecovery.current.allowed = false;
    setHistory([saved]); setTicket(saved); setText(saved.body.text); setReplyTo(saved.body.reply_to_task_id || null);
    setChoice({ target: saved.target, label: saved.label, excerpt: saved.excerpt, key: discussionTargetKey(saved.target) }); setDrafting(false);
  }, [scopeKey, state.events, state.game, state.loading, ticket, history.length, text, busy]);
  useEffect(() => { if (!choice && !ticket && !text.trim() && choices.length) setChoice(choices[0]); }, [choices, choice, ticket, text]);
  const task = readTask(detail) || state.director?.v2_tasks?.find(row => row.task_id === ticket?.task_id) || null, allowed = allowedDiscussionActions(task);
  const continuationPending = discussionContinuationPending(task, ticket);
  useEffect(() => { const element = messagesRef.current; if (visible && followTail.current && element) element.scrollTop = history.length ? element.scrollHeight : 0; }, [visible, history.length, task?.chat_reply?.text, task?.reply?.text]);
  const retryPending = ticket?.retry?.phase === 'outcome_unknown';
  useEffect(() => {
    if (!task?.task_id || acceptedSnapshot.current === state.director) return;
    acceptedSnapshot.current = state.director;
    const live = state.director?.v2_tasks?.find(row => row.task_id === task.task_id);
    if (live) setDetail(old => old?.task ? { ...old, task: { ...old.task, ...live,
      allowed_actor_actions: Array.isArray(live.allowed_actor_actions) ? live.allowed_actor_actions : [] } } : old);
  }, [state.director, task?.task_id]);
  const sameScope = !ticket || sameDiscussionScene(state, ticket.binding);
  const localContextChanged = discussionContextChanged(state, ticket);
  const usableReply = hasUsableReply(task);
  useEffect(() => {
    if (usableReply && !drafting && !resultStaleForTask(task)) { setReplyTo(task.task_id); setText(''); setDrafting(true); }
  }, [task?.task_id, usableReply, drafting]);
  const sourceCurrent = Boolean(choice && choices.some(row => row.key === discussionTargetKey(choice.target)))
    || Boolean(replyTo && task?.task_id === replyTo && task.target_state === 'current' && sameScope && !localContextChanged);
  const available = Boolean(state.game && state.connected && !state.readOnly && state.endpoint?.status === 'ready' && !state.loading);
  const actorBusy = Boolean(state.call || state.submitting || state.narratorPending);
  const directorBusy = Boolean(state.director?.busy);
  const modeOn = (state.director?.mode || state.settings?.director?.mode) === 'on';
  const resultStale = task?.target_state === 'stale' || task?.status === 'stale' || staleError(task?.error) || !sameScope || localContextChanged;
  const unconfirmed = Boolean(ticket && (['prepared', 'outcome_unknown'].includes(ticket.phase) || retryPending || ticket.continuation?.phase === 'outcome_unknown'));
  const guarded = async operation => {
    if (working.current || busy) return;
    working.current = true; setBusy(true); setMessage(''); setErrorDetail('');
    const epoch = client.epoch, gen = generation.current;
    try { await operation(() => active.current && epoch === client.epoch && gen === generation.current); }
    catch (failure) { if (active.current && epoch === client.epoch && gen === generation.current) { setErrorDetail(failure?.message || '操作结果未确认'); setMessage('这次操作尚未确认，请查询原记录。'); } }
    finally { if (active.current && epoch === client.epoch && gen === generation.current) { working.current = false; setBusy(false); } }
  };
  const accept = (response, original) => {
    if (original.kind === 'feedback') {
      const feedback = response?.feedback;
      if (!feedback) { setMessage('尚未查回原反馈，保留原文本和编号。'); return; }
      const saved = { ...original, phase: 'recorded', feedback_id: feedback.feedback_id };
      persist(saved); setDetail(response); setDrafting(false); setMessage('反馈已保存，供后续相关判断参考。'); return;
    }
    const value = readTask(response);
    if (!value) { setMessage('这条讨论还没查到，原请求已保留。'); return; }
    const resolved = value.resolved_target;
    if (resolved && (resolved.game_id !== original.binding.game_id || resolved.branch_id !== original.binding.branch_id)) throw new Error('返回目标不属于原手札，结果没有带入当前页。');
    acceptedSnapshot.current = state.director;
    const preserveDraft = drafting && Boolean(text.trim()) && (replyTo === value.task_id || text.trim() !== original.body.text);
    persist({ ...settleDiscussionTicket(original, value), phase: value.status || response.status || 'recorded', task_id: value.task_id }); setDetail(response); setDrafting(preserveDraft);
    if (hasUsableReply(value) && !preserveDraft) setText('');
    setMessage(discussionReplyStatus(value, value.status === 'answered' && !hasUsableReply(value) ? '导演已完成处理，但尚未读到聊天答复。' : statusName(value.status)));
  };
  const submit = kind => void guarded(async current => {
    followTail.current = true;
    const original = createDiscussionTicket(state, choice, text, requestId(), { kind, replyTo, feedbackIds });
    persist(original); setDrafting(false); setRetryAck(false); setNewAck(false);
    try {
      const response = kind === 'feedback' ? await client.saveDirectorUserFeedback(original.body, original.binding) : await client.requestDirectorUser(original.body);
      if (!current() || !response) return;
      accept(response, original);
    } catch (failure) {
      const value = { ...original, phase: staleError(failure) ? 'stale' : knownRejection(failure) ? 'rejected' : 'outcome_unknown', error: { code: failure?.code || '', detail: failure?.message || '原结果未知' } };
      storeDiscussionTicket(state, value, safeStorage());
      if (current()) { persist(value); setMessage(value.phase === 'outcome_unknown' ? '答复尚未确认，请查询原记录。' : '这次未能处理，可在讨论详情查看原因。'); }
    }
  });
  const query = () => void guarded(async current => { const value = await client.queryDirectorUser(ticket); if (current() && value) accept(value, ticket); });
  const selectCurrent = () => { eventRecovery.current.allowed = false; generation.current++; setErrorDetail(''); setChoice(choices[0] || null); setReplyTo(null); setText(''); setFeedbackIds([]); setDrafting(true); setDetail(null); setRetryAck(false); setNewAck(false);
    setMessage('已选择当前正文。'); };
  const followUp = () => { if (!hasUsableReply(task)) return; eventRecovery.current.allowed = false; setChoice({ target: ticket.target, key: discussionTargetKey(ticket.target), label: ticket.label, excerpt: ticket.excerpt }); setReplyTo(task.task_id); setText(''); setFeedbackIds([]); setDrafting(true); setRetryAck(false); setMessage('继续讨论这条答复。'); };
  const taskOperation = kind => void guarded(async current => {
    const operation = { request_id: requestId(), phase: 'outcome_unknown', generation: task.generation ?? 0 };
    const original = { ...ticket, [kind]: operation };
    persist(original); setRetryAck(false);
    try {
      const response = kind === 'continuation' ? await client.continueDirectorTask(task.task_id, operation.request_id)
        : await client.retryDirectorTask(task.task_id, operation.request_id);
      if (!current() || !response) return;
      if (response.task) accept(response, original);
      else setMessage('原操作已返回；请查询原任务核对结果，不会自动再开调用。');
    } catch (failure) {
      const rejected = knownRejection(failure);
      const saved = { ...original, [kind]: { ...operation, phase: rejected ? 'rejected' : 'outcome_unknown' } };
      storeDiscussionTicket(state, saved, safeStorage());
      if (current()) { persist(saved); setErrorDetail(failure?.message || '原操作结果未确认'); setMessage(rejected ? '这次操作未能完成，可以查看讨论详情。' : '操作结果尚未确认，先查询这条讨论。'); }
    }
  });
  const visibleHistory = history.filter(row => sameDiscussionGame(state, row.binding));
  const pending = state.director?.v2_pending;
  const pendingTask = pending?.task_id ? state.director?.v2_tasks?.find(row => row.task_id === pending.task_id) : null;
  const chatTask = row => task?.task_id && task.task_id === row.task_id ? task : state.director?.v2_tasks?.find(value => value.task_id === row.task_id || value.user_operation_id === row.body.request_id);
  const preserveQuestion = ticket?.kind !== 'feedback' && !usableReply;
  const sendDisabled = busy || !available || actorBusy || directorBusy || !modeOn || !choice || !text.trim() || !sourceCurrent || !drafting || unconfirmed && !newAck;
  const feedbackButton = <button type="button" className="text-button" disabled={busy || !available || !drafting || !choice || !text.trim() || !sourceCurrent || unconfirmed && !newAck} onClick={() => submit('feedback')}>只存为反馈</button>;
  const retryControls = ticket && discussionCanRetry(task) && !resultStale ? <div className="director-explicit-retry"><label className="setup-check"><input type="checkbox" disabled={busy} checked={retryAck} onChange={event => setRetryAck(event.target.checked)} />{task.status === 'outcome_unknown' ? '我知道原结果未确认，重试可能再次执行或计费' : '重试会重新调用导演'}</label><button type="button" className="button small" disabled={busy || !available || !retryAck || actorBusy || directorBusy || !modeOn || retryPending || continuationPending} onClick={() => taskOperation('retry')}>{usableReply ? '重新处理这次讨论 · 会调用模型' : '重试导演 · 会调用模型'}</button></div> : null;
  const effective = deriveSession(state.events || []).effective;
  const source = effective.find(event => event.event_id === choice?.target?.event_id);
  const targetTask = state.director?.v2_tasks?.find(row => row.task_id === choice?.target?.task_id) || task;
  const pendingSource = !source && effective.find(event => event.event_id === targetTask?.trigger_event_id || event.event_id === targetTask?.new_input_event_id);
  const sourceText = source?.payload?.prose || pendingSource?.payload?.text || '';
  const sourceNumber = source ? effective.filter(event => event.type === 'narration.rendered').findIndex(event => event.event_id === source.event_id) + 1 : null;
  const targetScene = source?.scene_id || pendingSource?.scene_id || ticket?.binding.expected_scene_id || state.game?.scene?.scene_id;
  const workLog = currentDirectorWork(state);
  return <section className="director-discussion chat-discussion" aria-label="导演讨论">
    <div className="director-chat-transcript" ref={messagesRef} aria-label="导演讨论内容" tabIndex={0} onScroll={() => { const element = messagesRef.current; if (element) followTail.current = element.scrollHeight - element.scrollTop - element.clientHeight < 60; }}>
    <div className="chat-current-target">
      <span>讨论对象</span><strong>{sourceNumber ? `围绕第 ${String(sourceNumber).padStart(2, '0')} 拍 · 已发表` : choice?.target?.task_id ? '围绕当前挂起拍 · 尚待续演' : choice?.label || '还没有可讨论的正文'}</strong>
      {targetScene && <small className="chat-target-scene">场景 {targetScene}</small>}
      {source && <div className="chat-target-actions"><button type="button" className="text-button" onClick={() => onLocate?.(source.event_id)}>定位正文</button><button type="button" className="text-button" onClick={() => onOpenBeatTrace?.(source.event_id, 'director')}>查看这一拍的原记录</button></div>}
      {(sourceText || choice?.excerpt) && <details><summary>正文节选 · 前 180 字符</summary><blockquote>{Array.from(sourceText || choice.excerpt).slice(0, 180).join('')}</blockquote>{sourceText && <details><summary>展开本次目标全文</summary><p className="chat-target-full">{sourceText}</p></details>}</details>}
      {drafting && choices.length > 1 && <label>切换对象<select aria-label="本次导演目标" disabled={busy || Boolean(replyTo)} value={discussionTargetKey(choice?.target)} onChange={event => { const value = choices.find(row => row.key === event.target.value); if (value) { eventRecovery.current.allowed = false; setChoice(value); } }}>
        {!sourceCurrent && choice && <option value={discussionTargetKey(choice.target)}>原讨论对象</option>}{choices.map(row => <option value={row.key} key={row.key}>{row.label}</option>)}
      </select></label>}
      {(!sameScope || localContextChanged || resultStale) && <p className="field-note">{!sameScope ? '原讨论所属的场景已变化。' : localContextChanged ? '原讨论之后已有新输入或新正文。' : '原目标已失效，现有讨论保留供回看。'}<button type="button" className="text-button" disabled={busy || !choices.length} onClick={selectCurrent}>另选当前正文</button></p>}
    </div>
    <details className="chat-live-work"><summary>导演工作记录{state.directorPending ? ` · ${directorStatusName(state.directorPending.status)}` : ''}</summary>
      <p className="field-note">从本局真实任务、资料读取和采用事件更新；查看只读取记录。</p>
      {state.directorPending && <p role="status">当前：{directorStatusName(state.directorPending.status)}{state.directorPending.beatId ? ` · ${state.directorPending.beatId}` : ''}</p>}
      {workLog.length ? <ol className="director-work-log">{workLog.map(row => <li key={row.event_id}><strong>{row.name}{row.status ? ` · ${directorStatusName(row.status)}` : ''}</strong>{row.detail && <p>{row.detail}</p>}<small>记录 #{row.seq}{row.beat_id ? ` · ${row.beat_id}` : ''}</small><details><summary>原事件详情</summary><pre>{JSON.stringify(row.record, null, 2)}</pre></details></li>)}</ol> : <p className="field-note">本局尚未记录导演工作事件。</p>}
    </details>
    {pending?.blocking && <div className="chat-pending-beat"><strong>{pending.phase === 'continuation_pending' ? '当前一拍等待继续' : pending.kind === 'probe' ? '正文检查待处理' : '当前一拍等待导演'}</strong>{pendingTask?.reply?.text && <p>{pendingTask.reply.text}</p>}{onOpenRecords && <button type="button" className="text-button" onClick={onOpenRecords}>处理原任务</button>}</div>}
    <div className="director-chat-messages" role="log" aria-label="导演聊天记录" aria-live="polite">
      {visibleHistory.length === 0 && <p className="chat-empty">想调整节奏、核对人物表现，或讨论刚才的正文，都可以在这里告诉导演。</p>}
      {visibleHistory.map(row => { const answer = chatTask(row), reply = discussionReply(answer), failure = replyFormatFailure(answer); return <article className="director-chat-exchange" key={row.body.request_id}>
        <div className="chat-bubble from-user"><small>你{row.kind === 'feedback' ? ' · 反馈' : ''}</small><p>{row.body.text}</p></div>
        <div className="chat-bubble from-director"><small>{row.kind === 'feedback' ? '反馈记录' : '导演'}</small>{reply ? <p>{reply.text}</p> : failure ? <><p className="field-error">{failure.summary}</p><p>{failure.reason}</p></> : <p className="field-note">{row.kind === 'feedback' && row.phase === 'recorded' ? '已保存，供后续相关判断参考。' : answer?.status === 'answered' ? '导演已完成处理，尚未读到聊天答复。' : statusName(answer?.status || row.phase)}</p>}
          {reply?.gap && <p>还需要：{reply.gap}</p>}
          {reply && answer?.chat_update_status === 'not_applied' && <p className="field-note">{discussionUpdateNotice(answer)}</p>}
          <button type="button" className="text-button" disabled={busy} aria-pressed={ticket?.body.request_id === row.body.request_id} onClick={() => selectTicket(row)}>查看这条讨论</button>
        </div>
      </article>; })}
    </div>
    {ticket && <div className="chat-request-actions">
      <button type="button" className="text-button" disabled={busy || !available} onClick={query}>{busy ? '处理中…' : '查询答复'}</button>
      <button type="button" className="text-button" disabled={busy || !choices.length} onClick={selectCurrent}>新话题</button>
      {usableReply && !drafting && <button type="button" className="text-button" disabled={busy || !available || resultStale || actorBusy || directorBusy} onClick={followUp}>继续聊这条答复</button>}
      {allowed.includes('resume_current') && <button type="button" className="button primary" disabled={busy || !available || actorBusy || directorBusy || resultStale || continuationPending || retryPending} onClick={() => taskOperation('continuation')}>按答复继续这一拍</button>}
      {allowed.includes('continue_without_direction') && <button type="button" className="button" disabled={busy || !available || actorBusy || directorBusy || resultStale || continuationPending || retryPending} onClick={() => taskOperation('continuation')}>继续原来的一拍</button>}
    </div>}
    {!usableReply && retryControls}
    {message && <p role="status" className="chat-status">{message}</p>}
    {ticket && <details className="chat-request-details"><summary>讨论详情与恢复</summary>
      <p>讨论：{discussionReplyStatus(task, statusName(task?.status || ticket.phase))} · <code>{ticket.body.request_id}</code></p>
      {discussionUpdateNotice(task) && <p className="field-note">{discussionUpdateNotice(task)}</p>}
      {usableReply && <p>正式交付：{statusName(task?.status || ticket.phase)}</p>}
      {task?.task_id && <p>导演任务：<code>{task.task_id}</code></p>}
      <p>对象：{discussionTargetKey(ticket.target)} · 场景 {ticket.binding.expected_scene_id || '未命名'}</p>
      {errorDetail && <p className="field-error">{errorDetail}</p>}
      {(task?.error || ticket.error) && <p className="field-error">{(task?.error || ticket.error).detail || (task?.error || ticket.error).message || (task?.error || ticket.error).code}</p>}
      {task?.target_detail && <p>{task.target_detail}</p>}
      {task?.guidance && <details><summary>本次指导</summary><p>{task.guidance.focus}</p>{task.guidance.scene_arrangement && <p>{task.guidance.scene_arrangement}</p>}</details>}
      {(task?.material_refs || task?.read_coverage || task?.discussion_context) && <details><summary>这次任务的资料与上下文状态</summary>
        <p>这里保留原任务已记录的材料范围。可发现目录和实际补读分别显示；完整实际请求可从对应正文的“本拍来源”查看。</p>
        {task.material_refs && <details><summary>原任务记录的来源范围</summary><p>来源被记录不等于该原件已全文读取，实际读取以补读回执为准。</p><pre>{JSON.stringify(task.material_refs, null, 2)}</pre></details>}
        {task.read_coverage && <details><summary>原任务实际补读回执</summary><pre>{JSON.stringify(task.read_coverage, null, 2)}</pre></details>}
        {task.discussion_context && <details><summary>原讨论关联的上下文</summary><pre>{JSON.stringify(task.discussion_context, null, 2)}</pre></details>}
      </details>}
      {ticket.continuation && <p>原继续操作：{ticket.continuation.request_id} · {ticket.continuation.phase}。最终结果以查询为准。</p>}
      {ticket.retry && <p>原重试：{ticket.retry.request_id} · {ticket.retry.phase}</p>}
      {task?.actor_start_error && <p className="field-error">演员启动结果待确认，请从原演员请求恢复。</p>}
      {usableReply && retryControls}
      <Calls detail={detail} task={task} />
      {drafting && <details><summary>关联已有反馈</summary>{(state.director?.feedback || []).map(row => <label className="setup-check" key={row.feedback_id}><input type="checkbox" disabled={busy || row.delivery_state === 'consumed' || !feedbackIds.includes(row.feedback_id) && feedbackIds.length >= 16} checked={feedbackIds.includes(row.feedback_id)} onChange={event => setFeedbackIds(old => event.target.checked ? [...old, row.feedback_id] : old.filter(id => id !== row.feedback_id))} />{row.text}</label>)}</details>}
    </details>}
      {!choice && <p className="field-note">先提交一段正文，或等待当前拍需要导演处理。</p>}
      {!modeOn && <p className="field-note">先开启按需导演，才能收到答复。{onOpenSettings && <button type="button" className="text-button" onClick={onOpenSettings}>打开设置</button>}</p>}
      {!available && <p className="field-note">{state.readOnly ? '当前手札只读，可回看讨论。' : '连接就绪后可以发送。'}</p>}
      {(compact || unconfirmed && drafting) && <details className="chat-message-options" open={Boolean(unconfirmed && drafting)}><summary>留言选项</summary>{compact && feedbackButton}
        {unconfirmed && drafting && <label className="setup-check"><input type="checkbox" checked={newAck} disabled={busy} onChange={event => setNewAck(event.target.checked)} />原结果未确认，另开新讨论</label>}
        {compact && <small className="field-note">发送给导演会调用模型，也可只保存为反馈。</small>}
      </details>}
      <small className="field-note chat-composer-note">{choice?.target?.task_id ? '正在讨论当前挂起的一拍；答复后的继续入口在这条讨论或原任务中。' : '讨论已发表正文用于后续指导。原正文保持原样；继续故事请在主输入落笔。'}</small>
    </div>
    <div className="director-chat-compose">
      <div className="chat-composer-fields">
      <label className="chat-input-label"><span className="chat-input-caption">{!drafting && preserveQuestion ? '原问题已保留' : '给导演留言'}</span><textarea aria-label="给导演的问题或反馈" rows={3} maxLength={4000} disabled={busy || !drafting} value={drafting || preserveQuestion ? text : ''} placeholder={drafting ? '说说你想讨论或调整的地方…' : usableReply ? '选择新话题或继续聊这条答复' : preserveQuestion ? '尚未得到可用答复，可查询状态或重试导演' : '选择新话题，开始新的讨论'} onChange={event => { eventRecovery.current.allowed = false; setText(event.target.value); }} onKeyDown={event => { if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !event.nativeEvent?.isComposing && !sendDisabled) { event.preventDefault(); submit('request'); } }} /></label>
      </div>
      <div className="chat-send-row">{!compact && feedbackButton}{!compact && <span className="field-note">会调用模型</span>}<button type="button" className="button primary" title="发送给导演（会调用模型）" disabled={sendDisabled} onClick={() => submit('request')}>{busy ? '发送中…' : '发送'}</button></div>
    </div>
  </section>;
}
