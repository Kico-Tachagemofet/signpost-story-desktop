import React, { useEffect, useRef, useState } from 'react';

export function ModelOutcomeNotice({ scope, requestId, delivery, onQuery, onRecover, onNew,
  disabled = false, newLabel = '重新生成（新请求）' }) {
  const key = `${scope?.game_id || ''}/${scope?.branch_id || ''}/${requestId || ''}`;
  const generation = useRef(0), working = useRef(false);
  const [result, setResult] = useState(null), [busy, setBusy] = useState(false);
  const [error, setError] = useState(''), [confirmed, setConfirmed] = useState(false);
  useEffect(() => {
    generation.current++; working.current = false;
    setResult(null); setError(''); setBusy(false); setConfirmed(false);
    return () => { generation.current++; };
  }, [key]);
  const unknown = (result?.model_outcome || delivery?.state || 'outcome_unknown') === 'outcome_unknown';
  const execute = async action => {
    if (disabled || working.current || typeof action !== 'function') return;
    const epoch = generation.current;
    working.current = true; setBusy(true); setError('');
    try {
      const response = await action(requestId);
      if (epoch !== generation.current) return;
      if (response) setResult(response);
    } catch (failure) {
      if (epoch === generation.current) setError(failure?.message || '原结果暂时无法读取，请稍后查询。');
    } finally {
      if (epoch === generation.current) { working.current = false; setBusy(false); }
    }
  };
  return <section className="narrator-pending" aria-label="原模型结果">
    <strong>{unknown ? '原调用结果未知' : result?.model_outcome === 'completed' ? '原调用已经结束' : '原调用记录可查'}</strong>
    <p>{unknown ? '模型可能已经执行或计费。查询只读取原结果；重新生成会另开一次调用。' : '本机记录与正文是否发布分开显示。查询和本地恢复都会保留原调用。'}</p>
    {result && <p role="status">{result.model_outcome === 'outcome_unknown' ? '仍未确认原模型结果。' : '已读取原调用记录。'}{result.recovery ? '有已保存的记录可在本地补齐。' : ''}</p>}
    <div className="row wrap">
      <button type="button" className="text-button" disabled={disabled || busy || !requestId || !onQuery}
        onClick={() => void execute(onQuery)}>{busy ? '正在查询或恢复…' : '查询原请求'}</button>
      {result?.recovery === 'game.open' && onRecover && <button type="button" className="text-button" disabled={disabled || busy}
        onClick={() => void execute(onRecover)}>仅补本地记录</button>}
    </div>
    {onNew && <div>
      {unknown && <label><input type="checkbox" checked={confirmed} disabled={disabled || busy}
        onChange={event => setConfirmed(event.target.checked)} />我知道新调用可能再次计费</label>}
      <button type="button" className="text-button" disabled={disabled || busy || unknown && !confirmed}
        onClick={() => { if (!unknown || confirmed) { setConfirmed(false); void execute(() => onNew()); } }}>{newLabel}</button>
    </div>}
    {error && <p role="alert">{error}</p>}
    <details><summary>查看排障详情</summary><code>{requestId || '原请求标识尚未同步'}</code>
      {result && <p>{result.model_outcome || '未确认'} · {result.model_attempts?.at(-1)?.phase || result.model_status || ''}</p>}</details>
  </section>;
}
