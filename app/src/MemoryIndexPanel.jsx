import React, { useEffect, useState } from 'react';

export function MemoryIndexPanel({ controller, state }) {
  const [confirmed, setConfirmed] = useState(false);
  const view = state.view, index = view?.index, ticket = state.indexAttempt;
  const key = JSON.stringify([view?.scope?.game_id, view?.scope?.branch_id, view?.scope?.session_id, index?.index_version]);
  useEffect(() => setConfirmed(false), [key]);
  if (!index) return null;
  const submitting = ticket?.state === 'submitting';
  const canRun = index.can_reindex === true && !view.read_only && !view.busy && !submitting;
  return <section className="memory-receipt" aria-label="当前检索索引">
    <strong>当前检索空间</strong>
    <p>{index.provider || '尚未选择连接'} · {index.model || '尚未选择模型'}{index.dimensions ? ` · ${index.dimensions}维` : ''}</p>
    <p>{index.requires_reindex ? '这份检索空间需要明确重建。旧索引仍保留，当前不会用旧空间的向量冒充新连接。'
      : `当前空间已有${index.entries || 0}条，待处理${index.pending || 0}条。`}</p>
    {index.block_reason && <p>当前有原请求或本地保存待处理，请先查询下方原记录并完成本地恢复。</p>}
    <label><input type="checkbox" checked={confirmed} disabled={!canRun} onChange={e => setConfirmed(e.target.checked)} />我确认按当前连接重建检索资料，可能产生模型费用</label>
    <button type="button" className="button small" disabled={!canRun || !confirmed} onClick={() => { setConfirmed(false); void controller.reindexNew(); }}>明确重建当前索引</button>
    {ticket?.kind === 'rebuild' && <div role="status"><p>{submitting ? '重建请求已提交，等待原结果。' : ticket.queryResult?.model_outcome === 'completed'
      ? '原模型调用已经结束；索引文件是否保存请看下方本地保存状态。' : ticket.state === 'complete' ? '原处理已有记录，请以当前索引和本地保存状态为准。' : '原重建结果仍待确认，查询只读取同一次请求。'}</p>
      <button type="button" className="text-button" disabled={submitting} onClick={() => void controller.checkIndexResult()}>查询原重建请求</button>
      <details><summary>查看原请求详情</summary><code>{ticket.request_id}</code></details></div>}
  </section>;
}
