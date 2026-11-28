import React from 'react';

function openingPresentation(view) {
  const directorStatus = view?.director_task_status, directorError = view?.director_task_error;
  if (view?.actor_busy === true) return { title: '演员正在写开场', description: '演员正在把开场安排写成正文，完成后会显示在手札中。' };
  if (view?.director_busy === true) return { title: '导演正在准备开场', description: '导演正在整理开场安排，可刷新查看进度。' };
  if (view?.status === 'awaiting_director' && (directorStatus === 'invalid_output' || directorError?.code === 'DIRECTOR_CONTRACT_INVALID')) return {
    title: '导演回复格式不正确', description: '导演已经回复，但格式不正确；可以查看问题，或暂时跳过导演继续开场。',
  };
  if (view?.status === 'awaiting_director' && (directorError || ['failed', 'interrupted', 'outcome_unknown', 'cancelled', 'stale', 'save_pending', 'unconfigured'].includes(directorStatus))) return {
    title: directorError?.summary || '导演没有完成开场准备', description: '可以查看导演问题，再决定修好后生成开场，或暂时跳过导演。',
  };
  if (view?.status === 'awaiting_director' && view?.continuation_kind === 'resume_after_director') return {
    title: '导演已准备好开场', description: '点击“生成开场正文”，让演员把导演安排写成正文。',
  };
  const messages = {
    not_started: ['开场尚未生成', '点击“生成开场正文”，开始这一局的故事。'],
    running: ['开场状态待刷新', '刷新后可查看这次开场是否已经完成。'],
    awaiting_director: ['开场安排待确认', '查看导演问题后，可按页面提供的下一步继续开场。'],
    cancelling: ['正在取消开场', '正在停止这次开场，稍后可刷新查看结果。'],
    failed: ['开场生成失败', '这次没有生成开场正文，可重新生成开场或先检查演员连接。'],
    cancelled: ['开场已取消', '可以重新生成开场，或先回到手札。'],
    completed: ['开场正文已生成', '开场已保存到手札，可回到正文继续。'],
    stale: ['场景已变化', '这份开场属于之前的场景，可在记录详情中查看当前场景。'],
    unavailable: ['暂时不能生成开场', '先检查演员连接，再刷新开场状态。'],
  };
  const [title, description] = messages[view?.status] || ['从首场景开始', '刷新状态后，可查看当前是否能生成开场正文。'];
  return { title, description };
}

export function OpeningSceneCard({ view, moduleLabel, locationLabel, actors = [], modelStatus, busy = false, disabled = false,
  message = '', onStart, onContinue, onRetryDirector, onCancel, onQuery, onOpenSettings, onOpenDirector }) {
  const actions = Array.isArray(view?.allowed_actions) ? view.allowed_actions : [];
  const error = typeof view?.error === 'string' ? view.error : view?.error?.detail || view?.error?.message;
  const start = view?.status === 'not_started' && view.can_start === true && actions.includes('start');
  const presentation = openingPresentation(view);
  const continuation = { actor_retry: '重新生成开场', resume_after_director: '生成开场正文', continue_without_direction: '暂时跳过导演，继续开场' }[view?.continuation_kind];
  const canContinue = ['failed', 'cancelled', 'awaiting_director'].includes(view?.status) && actions.includes('continue') && view?.opening_request_id && continuation;
  const canRetryDirector = Boolean(view?.status === 'awaiting_director' && !view?.director_busy && view?.director_task_id && onRetryDirector
    && ['invalid_output', 'failed', 'interrupted', 'outcome_unknown', 'insufficient_context'].includes(view?.director_task_status));
  return <section className="opening-scene-card" aria-label="首场景载入引导">
    <h2>{presentation.title}</h2><p>{presentation.description}</p>
    <dl><dt>模组</dt><dd>{moduleLabel || '当前模组尚未读回'}</dd><dt>地点</dt><dd>{locationLabel || '当前地点尚未读回'}</dd>
      <dt>同行角色</dt><dd>{actors.length ? actors.map(actor => actor.name || actor.actor_id).join('、') : '队伍资料尚未读回'}</dd>
      <dt>演员连接</dt><dd>{modelStatus || '演员配置尚未读回'}</dd></dl>
    {message && <p className="field-note" role="status">{message}</p>}
    <div className="row wrap opening-scene-actions">
      {start && <button type="button" className="button primary" disabled={disabled || busy} onClick={onStart}>生成开场正文</button>}
      {canRetryDirector && <button type="button" className="button primary" disabled={disabled || busy} onClick={onRetryDirector}>重试导演开场</button>}
      {canContinue && <button type="button" className={canRetryDirector ? 'button' : 'button primary'} disabled={disabled || busy} onClick={onContinue}>{continuation}</button>}
      {(start || canContinue || canRetryDirector) && <span className="field-note">生成开场会调用模型</span>}
      {view?.director_task_id && onOpenDirector && <button type="button" className="text-button" disabled={busy} onClick={onOpenDirector}>查看导演问题</button>}
      {actions.includes('cancel') && view?.opening_request_id && <button type="button" className="button" disabled={disabled || busy} onClick={onCancel}>取消这次开场</button>}
      <button type="button" className="text-button" disabled={disabled || busy} onClick={onQuery}>{busy ? '正在刷新…' : '刷新状态'}</button><span className="field-note">刷新不调用模型</span>
      {onOpenSettings && <button type="button" className="text-button" disabled={busy} onClick={onOpenSettings}>检查演员连接</button>}
    </div>
    <details className="opening-scene-details"><summary>开场记录与错误详情</summary>
      {view?.opening_request_id && <p>开场请求：<code>{view.opening_request_id}</code></p>}
      {view?.call_id && <p>演员调用：{view.call_id}</p>}
      {view?.director_task_id && <p>导演任务：{view.director_task_id} · {view.director_task_status || '状态未记录'}</p>}
      {view?.narration_event_id && <p>正文记录：{view.narration_event_id}</p>}
      {view?.source && <p>开场来源：{view.source.game_id} / {view.source.branch_id} / {view.source.scene_id || '未记录场景'} · 规则版本 {view.source.engine_revision ?? '未记录'}</p>}
      {view?.director_task_error?.detail && <p className="field-error">导演错误：{view.director_task_error.detail}</p>}
      {error && <p className="field-error">{error}</p>}
    </details>
  </section>;
}
