import React from 'react';
import { ModelOutcomeNotice } from './ModelOutcomeNotice.jsx';

export function MemoryModelStatus({ controller, state, action }) {
  const view = state.view;
  const client = controller.client;
  const rows = view?.model_attempts || [], materials = view?.producer_materials || [];
  const local = state.materialAttempt;
  const busy = state.loading || action.busy || action.readOnly;
  return <div aria-label="记忆原调用与本地材料">
    {rows.filter(row => row.model_outcome === 'outcome_unknown' || row.audit_pending || row.cleanup_pending).map(row =>
      <ModelOutcomeNotice key={row.operation_id} scope={view.scope} requestId={row.correlation?.request_id}
        delivery={row.delivery} disabled={busy} onQuery={id => client.lookupRequest(id)} onRecover={id => client.recoverModelRequest(id)}
        onNew={row.owner === 'memory.extract' && view.model?.adapter
          ? () => controller.passNew() : null} newLabel="另开一次记忆处理（新调用）" />)}
    {materials.map(material => <section key={`${material.model_operation_id}/${material.attempt_id}`} className="memory-receipt">
      <strong>{material.can_recover_locally ? '原记忆页已生成，等待本地补齐' : material.reason === 'already_written' ? '原记忆页已保存' : '原记忆材料暂不可恢复'}</strong>
      <p>{material.can_recover_locally ? '使用当时已校验的固定记忆页，只补本地记录，不再调用模型。'
        : material.reason === 'already_written' ? '原页保持，不重复写入或调用模型。' : '保留原调用记录；没有已校验材料时，不把旧回复重新解释成新记忆页。'}</p>
      {material.can_recover_locally && <button type="button" className="button small" disabled={busy || local && local.state !== 'complete'}
        onClick={() => void controller.recoverMaterial(material)}>仅恢复原记忆页</button>}
      <details><summary>查看排障详情</summary><small>{material.page_id || '原页'} · {material.attempt_id} · {material.reason}</small></details>
    </section>)}
    {local && <section className="memory-receipt" role="status"><strong>{local.state === 'complete' ? '原记忆页的本地处理已确认' : local.state === 'submitting' ? '正在补齐原记忆页…' : '本地恢复结果待查回'}</strong>
      <p>这项处理不会调用模型。</p>{local.error && <p>{local.error}</p>}
      {local.state === 'unknown' && <button type="button" className="button small" disabled={busy} onClick={() => void controller.checkMaterialResult().catch(() => {})}>查询原恢复请求</button>}
    </section>}
    {[state.indexAttempt, state.passAttempt].filter(Boolean).map(ticket => {
      const remote = rows.filter(row => row.correlation?.request_id === ticket.request_id);
      const delivery = remote.some(row => row.model_outcome === 'outcome_unknown') ? { state: 'outcome_unknown' }
        : remote.at(-1)?.delivery || { state: 'outcome_unknown' };
      return <ModelOutcomeNotice key={ticket.request_id} scope={view.scope} requestId={ticket.request_id}
        delivery={delivery} disabled={busy || ticket.state === 'submitting'} onQuery={id => client.lookupRequest(id)}
        onRecover={id => client.recoverModelRequest(id)} />;
    })}
  </div>;
}
