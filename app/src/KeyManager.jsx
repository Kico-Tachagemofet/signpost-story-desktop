import React, { useEffect, useRef, useState } from 'react';
import { createKeyPayload, keyOperationError, keyReceipt, keyRecoveryBody, keyRecoveryReceipt, keyReferenceLabel, keyWritePending, mayRemoveKey, renameKeyPayload, replaceKeyPayload } from './key-manager.js';

const operationId = () => 'key-manager-' + crypto.randomUUID();
const freshId = () => 'key-' + crypto.randomUUID().slice(0, 12);
function References({ rows }) { return rows?.length ? <ul className="key-references">{rows.map((row, index) => <li key={index}>{keyReferenceLabel(row)}</li>)}</ul> : <p className="field-note">没有已保存连接或声音引用。</p>; }

export function KeyManager({ host, Modal, metadata, reloadMetadata, keySaveReceipt, labelSaveReceipt, onReceipt, onClose, onSelected, initialId = '', initialMode = 'view' }) {
  const [selectedId, setSelectedId] = useState(initialId), [mode, setMode] = useState(initialMode), [filter, setFilter] = useState('');
  const [newId, setNewId] = useState(() => initialMode === 'create' ? freshId() : ''), [label, setLabel] = useState(''), [secret, setSecret] = useState('');
  const [ack, setAck] = useState(false), [busy, setBusy] = useState(false), [loading, setLoading] = useState(false), [fresh, setFresh] = useState(false);
  const [recoveryAck, setRecoveryAck] = useState(false);
  const [message, setMessage] = useState(''), [problem, setProblem] = useState(null), [pendingNavigation, setPendingNavigation] = useState(null);
  const active = useRef(true), working = useRef(false);
  const selected = metadata?.keys?.find(row => row.key_id === selectedId);
  const referencesKey = JSON.stringify([selectedId, selected?.references || []]);
  useEffect(() => { setAck(false); }, [referencesKey]);
  useEffect(() => { setRecoveryAck(false); }, [keySaveReceipt?.operation_id, JSON.stringify(keySaveReceipt?.pending_key_changes)]);
  const read = async () => {
    setLoading(true); setFresh(false);
    try { const value = await reloadMetadata(); if (active.current) { setFresh(Boolean(value)); setProblem(null); } return value; }
    catch { if (active.current) setProblem({ message: 'Key元数据尚未读到，请明确刷新。' }); return null; }
    finally { if (active.current) setLoading(false); }
  };
  useEffect(() => { active.current = true; void read(); return () => { active.current = false; }; }, [reloadMetadata]);
  const unsettled = keyWritePending(keySaveReceipt) || keyWritePending(labelSaveReceipt);
  const locked = busy || loading || !fresh || metadata?.usable !== true || unsettled;
  const dirty = Boolean(secret || mode === 'rename' && label !== (selected?.display_name || ''));
  const navigate = action => { if (busy) return; if (dirty) setPendingNavigation(() => action); else action(); };
  const closeGuard = () => { if (busy) return false; if (dirty) { setPendingNavigation(() => onClose); return false; } return true; };
  const edit = next => navigate(() => { setMode(next); setLabel(selected?.display_name || ''); setSecret(''); setAck(false); setProblem(null); if (next === 'create') setNewId(freshId()); });
  const submit = async (kind, scope, makeBody) => {
    if (locked || working.current) return;
    let body; const operation_id = operationId();
    try { body = makeBody(operation_id); } catch (error) { setProblem({ message: error.message }); return; }
    working.current = true; setBusy(true); setProblem(null); setMessage('');
    onReceipt(keyReceipt(null, operation_id, scope));
    try {
      const result = kind === 'remove' ? await host.secrets.remove(selectedId, { operation_id }) : await host.secrets[kind](body);
      if (!active.current) return;
      onReceipt(keyReceipt(result, operation_id, scope)); setSecret(''); setAck(false);
      if (result?.ok === false || result?.status !== 'committed' || result.usable === false) {
        setProblem(keyOperationError(result)); if (result?.status === 'not_started') setFresh(false);
        return;
      }
      setMode('view'); setLabel(''); setMessage(kind === 'rename' ? '显示名已保存，连接引用未变。' : kind === 'remove' ? 'Key已删除。' : 'Key已保存；连接草稿需另行选择并保存。');
      if (kind === 'set') setSelectedId(body.name);
      await read();
    } catch { if (active.current) { setSecret(''); setProblem({ message: '原操作结果未知，编号已保留；先查询原结果，不重发新操作。' }); } }
    finally { working.current = false; if (active.current) setBusy(false); }
  };
  const query = async (receipt, recover) => {
    let body;
    try { body = recover ? keyRecoveryBody(receipt, recoveryAck) : { operation_id: receipt.operation_id, scope: receipt.scope || 'keys' }; }
    catch (error) { setProblem({ message: error.message }); return; }
    if (working.current) return; working.current = true; setBusy(true); setProblem(null);
    try {
      const result = await host.secrets[recover ? 'recoverSave' : 'saveStatus'](body);
      if (!active.current) return;
      onReceipt(recover ? keyRecoveryReceipt(result, receipt) : keyReceipt(result, receipt.operation_id, receipt.scope || 'keys')); setRecoveryAck(false);
      if (result?.ok === false || result?.status !== 'committed' || result.usable === false) setProblem(keyOperationError(result));
      else { setMode('view'); setLabel(''); setMessage('原操作结果已确认。'); await read(); }
    } catch { if (active.current) setProblem({ message: '原结果仍未查回，继续保留原编号。' }); }
    finally { working.current = false; if (active.current) setBusy(false); }
  };
  const rows = (metadata?.keys || []).filter(row => (row.display_name + ' ' + row.key_id).toLowerCase().includes(filter.toLowerCase()));
  return <Modal title="软件Key管理" subtitle="只看名称、遮罩与真实用途；选择Key不会保存模型连接。" onClose={onClose} beforeClose={closeGuard} dismissible={!busy} wide className="key-manager-dialog">
    <div className="compact-model-actions"><input aria-label="搜索软件Key" value={filter} onChange={event => setFilter(event.target.value)} placeholder="搜索显示名或内部ID" />
      <button type="button" className="button" disabled={locked} onClick={() => edit('create')}>新建Key</button><button type="button" className="text-button" disabled={busy || loading} onClick={() => void read()}>刷新元数据</button></div>
    <div className="key-manager-layout"><div className="key-manager-list" aria-label="已保存Key">
      {rows.map(row => <button type="button" key={row.key_id} className={row.key_id === selectedId && mode !== 'create' ? 'selected' : ''} disabled={busy} onClick={() => navigate(() => { setSelectedId(row.key_id); setMode('view'); setLabel(''); setSecret(''); setProblem(null); })}>
        <strong>{row.display_name}</strong><small>•••••••• · {row.references.length ? '已被引用' : '未被引用'}</small></button>)}
      {!loading && rows.length === 0 && <p className="field-note">没有匹配的已保存Key。</p>}
    </div><section className="key-manager-detail">
      {mode === 'create' ? <><h3>新建独立Key</h3><p className="field-note">这是明确新建；已有Key可直接选用或改显示名。</p>
        <label>新Key<input type="password" autoComplete="new-password" aria-label="管理器新Key" value={secret} disabled={locked} onChange={event => setSecret(event.target.value)} /></label>
        <details><summary>内部ID（仅新建时生成）</summary><input aria-label="新Key内部ID" value={newId} disabled={locked} onChange={event => setNewId(event.target.value)} /></details>
        <button type="button" className="button" disabled={locked || !secret} onClick={() => void submit('set', 'keys', id => createKeyPayload(newId, secret, id, metadata))}>保存新Key</button>
        <p className="field-note">新建后可改中文显示名；这里不自动改用途连接。</p>
      </> : selected ? <><h3>{selected.display_name}</h3><p className="key-mask">••••••••</p><References rows={selected.references} />
        <details><summary>内部ID</summary><code>{selected.key_id}</code></details>
        <div className="compact-model-actions"><button type="button" className="button" disabled={locked} onClick={() => edit('rename')}>改显示名</button><button type="button" className="button" disabled={locked} onClick={() => edit('replace')}>替换Key值</button>
          <button type="button" className="text-button" disabled={locked || !mayRemoveKey(selected, metadata)} onClick={() => edit('delete')}>删除</button>
          {onSelected && <button type="button" className="button" disabled={locked || !selected.present} onClick={() => navigate(() => onSelected(selected.key_id))}>用于当前连接草稿</button>}</div>
        {!mayRemoveKey(selected, metadata) && selected.references.length > 0 && <p className="field-note">仍有连接或声音引用，不能删除。先在对应设置中换用Key或解绑后保存，再刷新这里。</p>}
        {mode === 'rename' && <><label>显示名<input aria-label="Key显示名" value={label} maxLength={80} disabled={locked} onChange={event => setLabel(event.target.value)} /></label><button type="button" className="button" disabled={locked || label === selected.display_name} onClick={() => void submit('rename', 'labels', id => renameKeyPayload(selected, label, id))}>保存显示名</button></>}
        {mode === 'replace' && <><label>新的Key值<input type="password" autoComplete="new-password" aria-label="替换Key值" value={secret} disabled={locked} onChange={event => setSecret(event.target.value)} /></label>
          <label className="setup-check"><input type="checkbox" checked={ack} disabled={locked} onChange={event => setAck(event.target.checked)} />确认替换会影响上面列出的全部引用</label>
          <button type="button" className="button" disabled={locked || !secret || !ack} onClick={() => void submit('set', 'keys', id => replaceKeyPayload(selected, secret, ack, id))}>确认替换</button></>}
        {mode === 'delete' && <><p>确认删除这份未被引用的Key？</p><button type="button" className="button" disabled={locked || !mayRemoveKey(selected, metadata)} onClick={() => void submit('remove', 'keys', id => ({ operation_id: id }))}>确认删除</button></>}
      </> : <p className="field-note">选择一份Key查看用途，或明确新建。</p>}
    </section></div>
    {metadata?.unresolved_references?.length > 0 && <details><summary>缺失的Key引用 · {metadata.unresolved_references.length}</summary>{metadata.unresolved_references.map(row => <div key={row.key_id}><code>{row.key_id}</code><References rows={row.references} /></div>)}</details>}
    {loading && <p role="status">正在读取Key元数据…</p>}{message && <p role="status">{message}</p>}
    {problem && <div className="field-error" role="alert"><p>{problem.message}</p>{problem.references?.length > 0 && <References rows={problem.references} />}</div>}
    {[keySaveReceipt, labelSaveReceipt].filter(keyWritePending).map(receipt => <div className="local-save-receipt" key={receipt.operation_id}><p>原{receipt.scope === 'labels' ? '显示名' : 'Key'}操作尚待确认</p>
      {receipt.pending_key_changes?.map(change => <div key={change.key_id}><strong>{change.key_id} · {change.kind === 'remove' ? '待删除' : '待替换'}</strong><References rows={change.references} /></div>)}
      {receipt.pending_key_changes?.some(change => change.references?.length) && <label className="setup-check"><input type="checkbox" checked={recoveryAck} disabled={busy} onChange={event => setRecoveryAck(event.target.checked)} />确认补完替换会影响上面列出的当前引用</label>}
      <button type="button" className="text-button" disabled={busy} onClick={() => void query(receipt, false)}>查询原操作</button><button type="button" className="button small" disabled={busy} onClick={() => void query(receipt, true)}>补完原操作</button></div>)}
    {pendingNavigation && <section className="notice" role="alert"><p>有尚未保存的编辑，关闭会放弃这份草稿。</p><button type="button" className="button" onClick={() => setPendingNavigation(null)}>继续编辑</button><button type="button" className="text-button" onClick={() => { const action = pendingNavigation; setPendingNavigation(null); setSecret(''); setLabel(''); action(); }}>放弃草稿并继续</button></section>}
    <div className="dialog-actions"><button type="button" className="button" disabled={busy} onClick={() => { if (closeGuard()) onClose(); }}>关闭Key管理</button></div>
  </Modal>;
}
