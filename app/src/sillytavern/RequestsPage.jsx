import React, { useEffect, useRef, useState } from 'react';
import { OPERATION_LABELS, STATUS } from './labels.js';
import { Issues, RawDataFold, WorldbookLayers } from './shared.jsx';
import { display } from './model.js';
import { sillytavernJobRunning } from '../sillytavern-controller.js';

function formatSourcesSummary(sources) {
  if (!Array.isArray(sources) || !sources.length) return '';
  return sources.map(item => {
    if (typeof item === 'string') return item;
    return item?.name || item?.filename || item?.title || item?.kind || '';
  }).filter(Boolean).join('、');
}

export function RequestsPage({ state, controller }) {
  const active = state.attempt || state.view?.active_job;
  const activeId = active?.request_id || '';
  const [selectedId, setSelectedId] = useState('');
  const history = state.requestHistory;
  const selected = (history?.items || []).find(item => item.request_id === selectedId);
  const value = state.requestDetail?.job?.request_id === (selectedId || activeId || state.request?.job?.request_id)
    ? state.requestDetail : state.request;
  const job = selectedId
    ? state.requestDetail?.job?.request_id === selectedId ? state.requestDetail.job : selected
    : active || state.request?.job || value?.job;
  const currentValue = value && job && value.job?.request_id === job.request_id ? value : null;
  const partialText = typeof currentValue?.result?.raw_text === 'string' ? currentValue.result.raw_text : '';
  const hasPartial = job?.operation !== 'discuss' && partialText.trim().length > 0;
  const [confirmPartial, setConfirmPartial] = useState(false);
  const loaded = useRef('');
  const latest = [...(state.view?.receipts || [])].reverse()
    .find(item => ['send', 'discuss', 'reroll'].includes(item.operation));
  const targetId = activeId || latest?.request_id || '';
  useEffect(() => {
    setSelectedId(''); loaded.current = '';
    void controller.loadRequestHistory(0);
  }, [state.view?.scope?.theater_id, state.view?.scope?.branch_id]);
  useEffect(() => {
    if (selectedId || !targetId || loaded.current === targetId) return;
    loaded.current = targetId;
    void controller.checkRequest(targetId, { detail: true });
  }, [targetId, selectedId]);
  return <div className="st-page">
    <p className="st-note">这里可以查看本分支的发送记录。已完成记录只读；查询排队中的任务会继续已登记的请求。</p>
    {activeId && selectedId && <button type="button" className="button small" onClick={() => {
      setSelectedId(''); void controller.checkRequest(activeId, { detail: true });
    }}>查看正在处理的请求</button>}
    <div className="st-request-history" aria-label="发送记录">
      <div className="st-actions"><strong>发送记录（{history?.total || 0}）</strong>
        <button type="button" className="text-button" disabled={state.requestHistoryLoading}
          onClick={() => controller.loadRequestHistory(history?.offset || 0)}>刷新记录</button></div>
      {state.requestHistoryError && <p className="st-error-text" role="alert">{state.requestHistoryError}</p>}
      {(history?.items || []).map((item, index) => <p key={item.request_id || index}>
        <button type="button" className="text-button" aria-pressed={selectedId === item.request_id}
          onClick={() => { setSelectedId(item.request_id); void controller.loadRequestDetails(item.request_id); }}>
          {OPERATION_LABELS[item.operation] || '请求'} · {item.created_at || `记录 ${index + 1}`} · {STATUS[item.status] || item.status}
        </button>
      </p>)}
      {history && <div className="st-actions">
        <button type="button" className="button small" disabled={state.requestHistoryLoading || history.offset <= 0}
          onClick={() => controller.loadRequestHistory(Math.max(0, history.offset - 20))}>上一页</button>
        <span>{history.total ? history.offset + 1 : 0}–{Math.min(history.total, history.offset + history.items.length)} / {history.total}</span>
        <button type="button" className="button small" disabled={state.requestHistoryLoading || history.offset + history.items.length >= history.total}
          onClick={() => controller.loadRequestHistory(history.offset + 20)}>下一页</button>
      </div>}
    </div>
    {job && <div className="st-job">
      <strong>{OPERATION_LABELS[job.operation] || '请求'} · {STATUS[job.status] || job.status}</strong>
      <small>{job.created_at || ''}</small>
      {sillytavernJobRunning(job) && <button type="button" className="button small danger" onClick={() => controller.cancelRequest(job.request_id)}>停止生成</button>}
      <button type="button" className="button small" onClick={() => selectedId
        ? controller.loadRequestDetails(job.request_id) : controller.checkRequest(job.request_id, { detail: true })}>查这次结果</button>
    </div>}
    {state.request?.persistence?.state === 'pending' && <p className="st-warning" role="status">{state.request.persistence.detail}</p>}
    {job?.error && <p className="st-error-text" role="alert">{
      job.error.detail === 'RemoteProtocolError'
        ? '模型连接被远端提前断开，没有收到完整回复；可以重试，但可能重复计费。'
        : String(job.error.detail || '').startsWith('超过 ') && hasPartial
          ? `模型生成超时；已经收到 ${partialText.length} 字，但还没有完整的收尾。可以保存这段未完成回复。`
          : job.error.detail || display(job.error)
    }</p>}
    {hasPartial && (job?.status === 'failed' || job?.status === 'interrupted') && <>
      {confirmPartial ? <div className="st-delete-confirm" role="alertdialog" aria-label="保存部分回复">
        <p>把已经收到的 {partialText.length} 字保存为这一拍？它可能停在半句，之后仍可从这条消息分支或重 Roll。</p>
        <div className="st-actions">
          <button type="button" className="button primary" disabled={state.pending}
            onClick={async () => { const result = await controller.acceptPartial(job.request_id); if (result) setConfirmPartial(false); }}>保存这段未完成回复</button>
          <button type="button" className="button" onClick={() => setConfirmPartial(false)}>取消</button>
        </div>
      </div> : <button type="button" className="button small" disabled={state.pending}
        onClick={() => setConfirmPartial(true)}>保存已收到的 {partialText.length} 字（未完成）</button>}
    </>}
    {!hasPartial && (job?.status === 'failed' || job?.status === 'interrupted')
      && ['ST_JOB_START_FAILED', 'ST_JOB_RESUME_FAILED', 'ST_WORKER_LOST', 'ST_RESULT_UNKNOWN', 'ST_MODEL_FAILED', 'ST_CANCELLED_BY_USER'].includes(job.error?.code)
      && <button type="button" className="button small" disabled={state.pending}
        onClick={() => void controller.retryUnsent(job.request_id)}>
        {['ST_WORKER_LOST', 'ST_RESULT_UNKNOWN', 'ST_MODEL_FAILED'].includes(job.error?.code)
          ? '重试这条（连接/结果未知，可能重复计费；不会多一条输入）'
          : '重试这条（未发送，不会多一条输入；会再调用模型）'}
      </button>}
    {currentValue?.assembly && <>
      <dl className="st-facts"><dt>送入模型</dt><dd>{currentValue.assembly.character_count ?? '未提供'} 字 · {currentValue.assembly.messages?.length || 0} 条消息</dd><dt>模型回复</dt><dd>{typeof currentValue.result?.raw_text === 'string' ? `${currentValue.result.raw_text.length} 字` : '未提供'}</dd></dl>
      <Issues values={currentValue.assembly.unsupported} />
      <WorldbookLayers records={currentValue.assembly.worldbook} />
      <details><summary>实际发出去的消息（{currentValue.assembly.messages?.length || 0} 条）</summary>
        {(currentValue.assembly.messages || []).map((message, index) => {
          const sourceSummary = formatSourcesSummary(message.sources);
          return <details className="st-assembly-message" key={index}><summary>{index + 1}. {message.role} · {message.slot || '正文'}</summary>
            <pre>{display(message.content)}</pre>
            {sourceSummary && <small>来源：{sourceSummary}</small>}
            {message.sources?.length > 0 && <RawDataFold data={message.sources} label="查看来源数据" />}
          </details>;
        })}
      </details>
      <RawDataFold data={{ job, sources: currentValue.assembly.sources, marker_status: currentValue.assembly.marker_status, author_note: currentValue.assembly.author_note, macro_replacements: currentValue.assembly.macro_replacements, parameters: currentValue.assembly.parameters }} />
    </>}
    {currentValue?.result && (typeof currentValue.result.raw_text === 'string'
      ? <details><summary>模型原文</summary><pre>{currentValue.result.raw_text}</pre></details>
      : <RawDataFold data={currentValue.result} label="查看模型返回数据" />)}
    {!job && <p className="st-empty">还没有发送过。导入、保存、接续和查看资料都不会调用模型。</p>}
    {(state.view?.receipts || []).length > 0 && <details><summary>这个分支的保存记录（{state.view.receipts.length} 条）</summary>
      <ul className="st-diff-list">
        {state.view.receipts.map((receipt, idx) => <li key={idx}>
          {OPERATION_LABELS[receipt.operation] || receipt.operation || '保存'}{receipt.revision != null ? ` · r${receipt.revision}` : ''}{receipt.created_at ? ` · ${receipt.created_at}` : ''}
        </li>)}
      </ul>
      <RawDataFold data={state.view.receipts} />
    </details>}
  </div>;
}
