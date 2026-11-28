import React, { useEffect, useId, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { catalogBindingMatches, catalogConnection, catalogIdentity } from './model-connection.js';
import { catalogOptions, selectedCatalogModel, consumeOpenPickerEscape } from './compact-model-state.js';
import { catalogUnsettled, kimiCatalogSlot } from './kimi-cli-ui.js';

export function ModelCatalog({ settings, host, purpose, draft, names = [], disabled = false, credentialRevision = '', onChoose, inputLabel = `${purpose}模型`, onCatalogChange }) {
  const [reply, setReply] = useState(null), [message, setMessage] = useState(''), [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false), [query, setQuery] = useState(''), [activeIndex, setActiveIndex] = useState(0);
  const generation = useRef(0), working = useRef(false), focused = useRef(false), listId = useId();
  const isKimi = draft.kind === 'kimi_cli';
  const identity = catalogIdentity(settings, purpose, draft, isKimi ? '' : credentialRevision);
  const directory = useMemo(() => kimiCatalogSlot(host, identity), [host, identity]);
  const cli = useSyncExternalStore(directory.subscribe, directory.getSnapshot, directory.getSnapshot);
  const directoryPending = isKimi && (catalogUnsettled(cli) || cli.postActive || cli.querying || cli.cancelling || cli.phase === 'not_found');
  const result = isKimi ? cli.result : reply?.identity === identity ? reply.value : null;
  useEffect(() => { onCatalogChange?.(isKimi ? result : null); }, [isKimi, result, onCatalogChange]);
  const activeIdentity = useRef(identity); activeIdentity.current = identity;
  const rows = catalogOptions(result?.models, query), selected = selectedCatalogModel(result?.models, draft.model);
  useEffect(() => { if (open) document.getElementById(`${listId}-${activeIndex}`)?.scrollIntoView({ block: 'nearest' }); }, [open, activeIndex, query, listId]);
  useEffect(() => { generation.current++; working.current = false; setBusy(false); setReply(null); setMessage(''); setOpen(false); setQuery(''); setActiveIndex(0);
    return () => { generation.current++; }; }, [identity]);
  const read = async () => {
    if (disabled || working.current) return;
    let payload; try { payload = catalogConnection(settings, purpose, draft, names); }
    catch (failure) { setMessage(failure.message); return; }
    if (!host.models?.catalog) { setMessage('当前桌面接口还不能读取列表，仍可手填型号；没有发起推理。'); return; }
    if (isKimi) {
      if (directoryPending) return;
      const value = await directory.start(payload);
      if (value && activeIdentity.current === identity) { setQuery(''); setActiveIndex(Math.max(0, catalogOptions(value.models).findIndex(row => row.id === draft.model))); setOpen(focused.current); }
      return;
    }
    working.current = true; setBusy(true); setReply(null); setMessage('');
    const epoch = generation.current, request_id = `catalog-${crypto.randomUUID()}`;
    try {
      const value = await host.models.catalog({ request_id, ...payload });
      if (epoch !== generation.current || activeIdentity.current !== identity) return;
      if (value?.ok === false) throw new Error(value.error?.detail || '型号列表请求未完成，仍可手填。');
      if (value?.request_id !== request_id || !['available', 'unsupported', 'failed'].includes(value.status) || !catalogBindingMatches(payload, value.binding)) throw new Error('型号列表回执未对应本次连接，请重新明确读取；可以继续手填。');
      setReply({ identity, value: { ...value, models: (Array.isArray(value.models) ? value.models : []).filter(row => typeof row?.id === 'string' && row.id && typeof row.label === 'string') } });
      setQuery(''); setActiveIndex(Math.max(0, catalogOptions(value.models).findIndex(row => row.id === draft.model))); setOpen(focused.current);
    } catch (failure) { if (epoch === generation.current && activeIdentity.current === identity) setMessage(failure?.message || '列表读取失败，仍可手填型号。'); }
    finally { if (epoch === generation.current) { working.current = false; setBusy(false); } }
  };
  const choose = row => { if (disabled || draft.inherit || !row || !onChoose) return; onChoose(row.id); setOpen(false); setQuery(''); };
  const toggle = () => { setQuery(''); setActiveIndex(Math.max(0, catalogOptions(result?.models).findIndex(row => row.id === draft.model))); setOpen(value => !value); };
  const keys = event => {
    if (event.nativeEvent?.isComposing) return;
    if (event.key === 'Escape' && open) { event.preventDefault(); event.stopPropagation(); setOpen(false); return; }
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      if (!open) { setQuery(''); setOpen(true); setActiveIndex(Math.max(0, catalogOptions(result?.models).findIndex(row => row.id === draft.model))); }
      else setActiveIndex(index => Math.max(0, Math.min(rows.length - 1, index + (event.key === 'ArrowDown' ? 1 : -1))));
    } else if (event.key === 'Enter' && open && rows[activeIndex]) { event.preventDefault(); event.stopPropagation(); choose(rows[activeIndex]); }
  };
  const detail = typeof result?.error === 'string' ? result.error : result?.error?.detail || result?.error?.message || '';
  const localDependencyDetail = result?.error?.code === 'LOCAL_SOCKS_SUPPORT_MISSING' && typeof result.error.detail === 'string' ? result.error.detail : '';
  return <section className="model-catalog compact-model-picker" aria-label={`${purpose}型号列表`}
    onKeyDownCapture={event => consumeOpenPickerEscape(event, open, () => setOpen(false))}
    onFocusCapture={() => { focused.current = true; }} onBlurCapture={event => { if (!event.currentTarget.contains(event.relatedTarget)) { focused.current = false; setOpen(false); } }}>
    <label htmlFor={`${listId}-input`}>模型 ID</label>
    <div className="compact-picker-input">
      <input id={`${listId}-input`} role="combobox" aria-label={inputLabel} aria-autocomplete="list" aria-expanded={open}
        aria-controls={open ? listId : undefined} aria-activedescendant={open && rows[activeIndex] ? `${listId}-${activeIndex}` : undefined}
        autoComplete="off" spellCheck={false} value={draft.model} maxLength={isKimi ? 256 : undefined} disabled={disabled || draft.inherit || !onChoose} onKeyDown={keys}
        placeholder={isKimi ? '留空用本次CLI会话当前型号；或填精确选项值' : draft.kind === 'codex_cli' ? '留空用受限进程内置默认；或填型号ID' : draft.kind === 'claude_cli' ? '留空用本机Claude Code默认' : '手填模型 ID，或读取列表后选择'}
        onChange={event => { onChoose?.(event.target.value); setQuery(event.target.value); setActiveIndex(0); setOpen(Boolean(result?.models.length)); }} />
      <button type="button" className="button small picker-toggle" disabled={disabled || !result?.models.length} aria-label={`${purpose}可用模型`} aria-expanded={open} onClick={toggle}>▾</button>
      <button type="button" className="button small" aria-label="读取模型列表（不推理）" disabled={disabled || busy || directoryPending} onClick={() => void read()}>{busy || isKimi && cli.postActive ? '读取中…' : '读取模型列表'}</button>
      {open && <div id={listId} role="listbox" aria-label={`${purpose}可用模型列表`} className="compact-model-options">
        {rows.map((row, index) => <button type="button" role="option" aria-selected={row.id === draft.model} id={`${listId}-${index}`} key={row.id}
          className={index === activeIndex ? 'highlighted' : ''} tabIndex={-1} disabled={disabled || draft.inherit || !onChoose}
          onMouseDown={event => event.preventDefault()} onMouseEnter={() => setActiveIndex(index)} onClick={() => choose(row)}>
          <span>{row.label}</span>{row.label !== row.id && <small>{row.id}</small>}{row.id === draft.model && <span className="model-selected-mark">✓</span>}
        </button>)}
        {rows.length === 0 && <p className="field-note">当前筛选无匹配，型号仍可手填。</p>}
      </div>}
    </div>
    <div className="compact-catalog-state" role="status">
      {result?.status === 'available' ? <span>{selected ? `已选择：${selected.label}` : draft.model ? '手填模型 ID' : '从列表选择模型'} · {catalogOptions(result.models).length}项{result.has_more ? '，尚有余项' : ''} · {isKimi ? '会话选项，未验证推理或套餐' : '未测试'}</span>
        : result?.status === 'unsupported' ? <span>此连接不提供列表，保留手填。</span>
          : result?.status === 'failed' ? <span className="field-error">{localDependencyDetail || `列表读取失败${result.error?.http_status ? ` · HTTP ${result.error.http_status}` : ''}，仍可手填。`}</span>
            : <span>选中列表项目会自动填入精确 ID。读取列表只查看目录。</span>}
      {(detail || message) && <><span className="field-error">列表尚未读到，仍可手填模型 ID。</span><details><summary>查看原因</summary><p>{message || detail}</p></details></>}
      {isKimi && cli.error && <details><summary>CLI 目录读取详情</summary><p className="field-error">{cli.error.detail}</p></details>}
    </div>
    {isKimi && cli.ticket && <div className="compact-catalog-ticket">
      {cli.phase === 'running' && <p className="field-note" role="status">CLI目录仍在处理，保留原编号；打开或保存不会重新读取。</p>}
      {['unknown', 'cancel_requested'].includes(cli.phase) && <p className="field-note" role="status">{cli.phase === 'cancel_requested' ? '已请求取消，最终状态仍需查询。' : '原目录结果未知，先查询原编号。'}</p>}
      {cli.phase === 'local_cancelled' && <p className="field-note" role="status">同步阶段已本地取消，模型调用0；没有Host目录记录。</p>}
      <div className="compact-model-actions"><button type="button" className="text-button" disabled={cli.querying || !host.models?.catalogStatus} onClick={() => void directory.query()}>查询原目录</button>
        {(catalogUnsettled(cli) || cli.postActive) && <button type="button" className="text-button" disabled={cli.cancelling || !host.models?.cancelCatalog} onClick={() => void directory.cancel()}>请求取消目录</button>}
        {cli.phase === 'not_found' && <button type="button" className="text-button" disabled={cli.postActive || cli.querying || cli.cancelling} onClick={() => directory.forget()}>放下无本机记录的回执</button>}</div>
      <details><summary>目录编号与说明</summary><code>{cli.ticket.request_id}</code>{result?.current_model && <p>本次CLI当前型号：{result.current_model}</p>}<p className="field-note">查询和取消不启动新CLI。Host重启后原目录记录可能不存在，不自动重新读取。</p>{cli.history.map(row => <p key={row.request_id}><code>{row.request_id}</code> · {row.phase}</p>)}</details>
    </div>}
  </section>;
}
