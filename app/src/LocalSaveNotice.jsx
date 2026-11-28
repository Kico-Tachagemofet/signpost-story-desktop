import React, { useEffect, useRef, useState } from 'react';

export function LocalSaveNotice({ api, label, receipt, onSaved, onStatus, sync, copyDetails }) {
  const [state, setState] = useState(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const epoch = useRef(0);
  const inflight = useRef(false);
  const operation = receipt?.operation_id;
  const read = async generation => {
    if (!api?.saveStatus) return;
    setBusy(true);
    try {
      const value = await api.saveStatus(operation ? { operation_id: operation } : {});
      if (generation === epoch.current) {
        const current = value.reason === 'operation_not_recorded' && receipt?.status === 'not_started' ? receipt : value;
        setState(current); onStatus?.(current);
      }
    } catch { if (generation === epoch.current) setState({ status: 'unknown', operation_id: operation }); }
    finally { if (generation === epoch.current) setBusy(false); }
  };
  useEffect(() => { const generation = ++epoch.current; void read(generation); return () => { epoch.current++; }; }, [api, operation, receipt?.status, receipt?.synced, receipt?.warning]);
  if (!api?.saveStatus || !state || state.status === 'idle') return null;
  const saved = state.status === 'committed';
  const canRecover = state.status === 'pending' || (saved && (state.cleanup_pending || state.usable === false));
  const detail = saved ? '已保存在本机。' : state.status === 'pending' ? '这次保存的内容已经固定，文件仍待写入。'
    : state.status === 'conflict' ? '本机文件已变化，请保留原状态并核对诊断。'
      : state.status === 'not_started' ? '这次保存尚未开始，原设置仍保留。'
        : state.status === 'superseded' ? '较新的保存或删除操作已经取代这次请求。'
          : '结果尚未确认，请查询原操作；本页不会自动重新保存。';
  const recover = async () => {
    if (inflight.current) return;
    inflight.current = true;
    const generation = epoch.current;
    setBusy(true); setMessage('');
    let result;
    try { result = await api.recoverSave({ operation_id: state.operation_id }); }
    catch { if (generation === epoch.current) setMessage('恢复结果尚未确认，请查询原操作。'); }
    if (generation === epoch.current && result) {
      setState(result);
      onStatus?.(result);
      if (result.status === 'committed') {
        setMessage(result.usable === false ? '文件已保存，系统钥匙串仍待重新读取。' : '本地保存已完成，没有重新生成内容。');
        try { await onSaved?.(result); } catch { setMessage('文件已保存，界面状态待刷新。'); }
      }
    }
    if (generation === epoch.current) setBusy(false);
    inflight.current = false;
  };
  return <section className="notice full" aria-label={`${label}保存状态`} role="status">
    <strong>{label} · {saved ? '已保存' : state.status === 'pending' ? '待本地恢复' : '保存状态'}</strong><p>{detail}</p>
    {state.operation_id && <details><summary>查看排障详情</summary><small>保存编号 {state.operation_id}</small>{copyDetails && <button type="button" className="text-button" onClick={async () => { try { await copyDetails(JSON.stringify(state)); } catch { setMessage('详情暂未复制，原保存状态不变。'); } }}>复制详情</button>}</details>}
    {saved && (receipt?.synced === false || resultWarning(receipt)) && <p>{resultWarning(receipt) || '已保存在本机，引擎同步尚未完成。'}</p>}
    {message && <p>{message}</p>}
    <div className="row"><button type="button" className="button small" disabled={busy} onClick={() => void read(epoch.current)}>查询原操作</button>
      {canRecover && <button type="button" className="button small" disabled={busy} onClick={() => void recover()}>{saved && state.usable === false ? '重新读取本机保存' : saved ? '清理保存待办' : '只恢复本地保存'}</button>}
      {saved && receipt?.synced === false && sync && <button type="button" className="button small" disabled={busy} onClick={async () => {
        setBusy(true); try { const value = await sync(); setMessage(value?.synced === true ? '引擎已同步。' : '本机文件已保存，引擎同步仍待完成。'); }
        catch { setMessage('本机文件已保存，引擎同步仍待完成。'); } finally { setBusy(false); }
      }}>同步已保存设置</button>}
    </div>
  </section>;
}

function resultWarning(value) {
  return value?.warning === 'LOCAL_LOG_PENDING' ? '文件已保存，日志写入待处理。'
    : value?.warning === 'LOCAL_SAVE_STATUS_PENDING' ? '文件已保存，保存回执或清理仍待完成。' : '';
}
