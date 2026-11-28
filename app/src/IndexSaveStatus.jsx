import React, { useEffect, useRef, useState } from 'react';
import { ModelOutcomeNotice } from './ModelOutcomeNotice.jsx';

const ModelResultNotice = typeof ModelOutcomeNotice === 'function' ? ModelOutcomeNotice : () => null;

export function IndexSaveStatus({ controller, view }) {
  const api = controller.api;
  const scope = view?.scope;
  const key = JSON.stringify(scope ? [scope.game_id, scope.branch_id, scope.session_id] : null);
  const [rows, setRows] = useState([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const epoch = useRef(0);
  const inflight = useRef(false);
  const read = async generation => {
    if (!scope || !api?.indexSaveStatus) return;
    setBusy(true);
    try {
      const result = await api.indexSaveStatus({ scope });
      if (generation === epoch.current) {
        if (result.ok === false || !['game_id', 'branch_id', 'session_id'].every(field => result.scope?.[field] === scope[field])) throw new Error();
        setRows(result.saves || []);
      }
    } catch { if (generation === epoch.current) setMessage('索引保存状态暂未确认。查询不会调用模型。'); }
    finally { if (generation === epoch.current) setBusy(false); }
  };
  useEffect(() => { const generation = ++epoch.current; setRows([]); setMessage(''); void read(generation);
    return () => { epoch.current++; }; }, [key, view?.busy, view?.task?.call_id]);
  if (!scope || !api?.indexSaveStatus) return null;
  return <section className="memory-receipt" aria-label="索引本地保存">
    <div className="memory-heading"><strong>记忆检索资料 · 本地保存</strong><button type="button" className="button small" disabled={busy} onClick={() => void read(epoch.current)}>查询保存状态</button></div>
    {!rows.length && <p>未发现待保存的检索资料。查询只读取本机状态。</p>}
    {rows.map(row => {
      const owner = row.scope?.game_id === scope.game_id && row.scope?.branch_id === scope.branch_id;
      const proofPending = ['INDEX_PRODUCER_COMPLETION_UNCONFIRMED', 'INDEX_PRODUCER_REFERENCE_INVALID'].includes(row.reason);
      const localTarget = owner && !proofPending ? row.local_recovery : null;
      const recoverable = owner && !proofPending && (localTarget || row.status === 'pending' || (['committed', 'not_committed'].includes(row.status) && row.cleanup_pending));
      const remote = (view.model_attempts || []).find(item => item.owner === 'memory.embedding.index'
        && (item.model_outcome === 'outcome_unknown' || proofPending) && (item.operation_id === row.model_operation_id || item.correlation?.index_operation_id === row.operation_id)
        && item.correlation?.index_version === row.index_version);
      const unknown = row.status === 'unknown' || row.status === 'remote_unknown_handed_off' && !row.completion;
      return <div key={`${row.index_version}/${row.operation_id}`} className="memory-warning"><strong>{proofPending ? '索引本地材料仍待核对'
        : row.status === 'pending' ? '检索资料已生成，文件待保存'
        : row.status === 'committed' ? row.cleanup_pending ? '检索资料已保存，清理待完成' : '检索资料已保存'
          : unknown ? view.busy ? '原索引调用仍在进行' : '原索引调用结果未知'
            : row.status === 'remote_unknown_handed_off' ? '原未知调用已保留，新操作另有记录' : '保存状态待核对'}</strong>
        <details><summary>查看排障详情</summary><small>{row.operation_id || '尚未确认'} · {row.index_version}</small>{controller.client?.host?.clipboard?.writeText && <button type="button" className="text-button" onClick={async () => { try { await controller.client.host.clipboard.writeText(JSON.stringify(row)); } catch { setMessage('详情暂未复制，原保存状态不变。'); } }}>复制详情</button>}</details>
        <p>{!owner ? '当前手札已变化，这次保存暂不恢复。' : row.status === 'conflict' ? '本地文件已变化，请保留原资料并核对诊断。'
          : proofPending ? '原调用完成记录或本地材料的对应关系尚未确认。请查询原记录，已有文件继续保留。'
            : localTarget ? '索引结果已生成，只补本地文件与完成记录，不再调用模型。'
            : unknown ? '原调用可能已执行或计费，本机没有完整向量可恢复。查询保留原记录；明确新调用可能再次计费。'
            : row.status === 'remote_unknown_handed_off' ? '原结果仍保留为未知；另开的操作请按其原请求查询。'
              : row.status === 'not_committed' ? '本次没有写入新的检索资料，原有文件保持。' : '仅补本地文件，使用已有内容，不再调用模型。'}</p>
        {owner && (unknown || proofPending) && remote && <ModelResultNotice scope={scope} requestId={remote.correlation?.request_id} delivery={remote.delivery}
          disabled={busy} onQuery={id => controller.client.lookupRequest(id)} onRecover={id => controller.client.recoverModelRequest(id)}
          onNew={row.can_start_new === true && !proofPending && !localTarget && !view.busy && !view.read_only && api.reindexUnknown ? () => controller.reindexUnknown({
            index_version: row.index_version, operation_id: row.operation_id, model_operation_id: remote.operation_id }) : null}
          newLabel="另开一次索引（新调用）" />}
        {owner && unknown && !remote && <p>原模型记录尚未核对，本页保留状态，不猜测或清除旧操作。</p>}
        {row.persistence === 'memory_only' && <p>当前只在本次会话保留，重开后无法保证恢复；请先处理这一项。</p>}
        {recoverable && <button type="button" className="button small" disabled={busy} onClick={async () => {
          if (inflight.current) return;
          inflight.current = true;
          const generation = epoch.current; setBusy(true);
          try {
            const result = await api.recoverIndexSave({ scope, operation_id: localTarget?.operation_id || row.operation_id,
              index_version: localTarget?.index_version || row.index_version });
            if (generation !== epoch.current) return;
            setMessage(result.ok === false ? '本次保存仍待完成，请查询原结果。'
              : result.save?.handoff_completion?.status === 'pending' ? '索引文件已保存，完成记录仍待补齐；本地恢复不会再次调用模型。'
                : '原结果已保存，没有再次调用模型。');
            await read(generation);
          } catch { if (generation === epoch.current) setMessage('恢复结果尚未确认，请查询原操作；不要重新调用模型。'); }
          finally { inflight.current = false; if (generation === epoch.current) setBusy(false); }
        }}>{row.cleanup_pending ? '清理保存待办' : '仅补本地文件'}</button>}
      </div>;
    })}
    {message && <p role="status">{message}</p>}
  </section>;
}
