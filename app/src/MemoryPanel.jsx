import React, { useEffect, useSyncExternalStore } from 'react';
import { memoryActions, memoryResult, memoryOutcomeUnknown } from './memory-controller.js';
import './memory.css';
import { IndexSaveStatus } from './IndexSaveStatus.jsx';
import { MemoryModelStatus } from './MemoryModelStatus.jsx';
import { MemoryIndexPanel } from './MemoryIndexPanel.jsx';

const IndexSavePanel = typeof IndexSaveStatus === 'function' ? IndexSaveStatus : () => null;
const ModelStatusPanel = typeof MemoryModelStatus === 'function' ? MemoryModelStatus : () => null;
const ReindexPanel = typeof MemoryIndexPanel === 'function' ? MemoryIndexPanel : () => null;

const readiness = {
  ready: ['可修复', '存活正文已经就绪，可以补写这一组记忆。'],
  abandoned: ['可修复', '后续正文已经写下，可以按仍有效的记录修复。'],
  closed_empty: ['可清理', '这一组已无存活正文，清理旧页不需要模型。'],
  awaiting_replacement: ['等待正文', '重新生成尚未写下替换正文，暂时保留待办。'],
  needs_review: ['待核对', '仍有无法确定的旧事实，暂时保留原有内容。'],
};

const knownCount = value => Number.isInteger(value) && value >= 0;
function IndexSummary({ state }) {
  const { view, index, indexLoading, indexError } = state;
  const pagesKnown = Array.isArray(view?.pages) && view.pages.every(page => typeof page.active === 'boolean');
  const activePages = pagesKnown ? view.pages.filter(page => page.active).length : null;
  const hasIndex = typeof index?.index_version === 'string' && Boolean(index.index_version);
  const entries = hasIndex && knownCount(index.entries) ? index.entries : null;
  const dimensions = index?.observed_dimensions || index?.dimensions;
  const status = String(index?.status || '');
  const statusText = status.startsWith('unavailable(not_configured') ? '尚未配置语义向量模型。'
    : status.startsWith('unavailable(index_missing') ? '当前版本尚未建立索引。'
    : status.startsWith('unavailable(key_ref_missing') ? '向量连接的密钥尚待配置。'
    : status.startsWith('unavailable') ? '向量暂不可用，记忆页仍保留。'
    : entries === 0 ? '当前版本尚未建立索引。'
    : index ? '已读取本机配置与索引；连接未测试。' : '暂未读取索引状态。';
  return <section aria-label="记忆与向量索引状态">
    <h3>记忆与索引</h3>
    <dl className="memory-counts">
      <div><dt>有效记忆页</dt><dd>{activePages === null ? '暂未读取' : `${activePages} 页`}</dd></div>
      <div><dt>已建索引 · 本局文件</dt><dd>{entries === null ? '暂未读取' : entries === 0 ? '尚未建立' : `${entries} 条`}</dd></div>
      <div><dt>当前分支待索引</dt><dd>{hasIndex && knownCount(index?.pending) ? `${index.pending} 条` : '暂未读取'}</dd></div>
      <div><dt>{index?.observed_dimensions ? '最近返回维数' : '配置维数'}</dt><dd>{knownCount(dimensions) && dimensions > 0 ? `${dimensions} 维` : index ? index.model ? '模型默认' : '尚未配置' : '暂未读取'}</dd></div>
    </dl>
    <p className="memory-muted">语义向量模型：{index ? index.model || '尚未配置' : '暂未读取'}。记忆页按经历整理，事实与摘要分别建立索引；条目数不代表这一拍发过向量查询。</p>
    <p className={indexError ? 'memory-warning' : 'memory-muted'} role="status">{indexLoading ? '正在读取当前手札的索引状态…' : indexError || statusText}</p>
  </section>;
}

export function MemoryPanel({ controller, Modal, onClose, onManage }) {
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot);
  useEffect(() => { controller.setVisible(true); return () => controller.setVisible(false); }, [controller]);
  const { view, attempt } = state;
  const action = memoryActions(view);
  const waiting = attempt && attempt.state !== 'complete';
  const terminal = memoryResult(attempt?.result);
  const uncertainExtraction = view?.model_attempts?.some(row => row.owner === 'memory.extract' && row.model_outcome === 'outcome_unknown')
    || typeof memoryOutcomeUnknown === 'function' && memoryOutcomeUnknown(attempt?.result);
  const localMaterialReady = view?.producer_materials?.some(row => row.can_recover_locally);
  const mayRepair = Boolean(view && !state.unavailable && !state.loading && !action.busy && !action.readOnly && !action.needsModel && action.actionable && !waiting && !uncertainExtraction && !localMaterialReady);
  const knownFailure = attempt?.state === 'complete' && (!attempt.result || ['failed', 'dropped', 'cancelled'].includes(attempt.result.status) || attempt.result.reason === 'cancelled');
  return <Modal title="记忆" subtitle="沿着仍有效的记录，收好这一局的记忆。" onClose={onClose} wide>
    <div className="memory-panel">
      {typeof onManage === 'function' && <div className="memory-heading"><p>查看原页、选择继承和修订人物知情。</p><button type="button" className="button small" onClick={onManage}>管理历史与事实</button></div>}
      {state.unavailable ? <p className="memory-notice" role="status">{state.unavailable}</p> : <>
        <div className="memory-heading"><div><h3>当前手札的记忆</h3><p className="memory-muted">{view ? `${view.branch_id} 分支 · ${Array.isArray(view.pages) ? `${view.pages.length} 页记录` : '页数暂未读取'}` : '正在读取当前分支…'}</p></div><button type="button" className="button small" disabled={state.loading || state.indexLoading} onClick={() => void controller.refresh()}>刷新状态</button></div>
        {state.loading && !view && <p role="status">正在读取记忆状态…</p>}
        {state.error && <p className="memory-error" role="alert">{state.error}</p>}
        {attempt && waiting && <section className="memory-receipt" role="status" aria-live="polite">
          <strong>{attempt.state === 'submitting' ? '正在提交修复请求…' : attempt.state === 'running' ? '记忆正在修复中' : '这次修复的结果还未确认'}</strong>
          <p>{attempt.state === 'unknown' ? '正在查询同一次请求。请保留这一页，避免重复启动修复。' : '可以先关闭此页；重新打开时会继续查询同一次任务。'}</p>
          {attempt.error && <p>{attempt.error}</p>}
          {attempt.state !== 'submitting' && <button type="button" className="button small" disabled={state.checking} onClick={() => void controller.checkResult()}>{state.checking ? '正在查询…' : '查询结果'}</button>}
        </section>}
        {attempt?.state === 'complete' && <section className={`memory-receipt ${knownFailure || attempt.result?.partial ? 'memory-warning' : ''}`} role="status" aria-live="polite"><strong>{terminal?.title || '这次请求尚未启动'}</strong><p>{terminal?.detail || attempt.error}</p></section>}
        {view && <>
          <IndexSummary state={state} />
          <ReindexPanel controller={controller} state={state} />
          <IndexSavePanel controller={controller} view={view} />
          <ModelStatusPanel controller={controller} state={state} action={action} />
          <dl className="memory-counts"><div><dt>可修复</dt><dd>{action.ready.length} 组</dd></div><div><dt>可清理</dt><dd>{action.empty.length} 组</dd></div><div><dt>等待正文</dt><dd>{action.waiting.length} 组</dd></div><div><dt>待核对</dt><dd>{action.review.length} 组</dd></div></dl>
          {action.busy && !waiting && <p className="memory-notice" role="status">记忆后台正在处理任务，结束后会更新这里的状态。</p>}
          {action.readOnly && <p className="memory-notice" role="status">这份手札当前只读，保留原有记忆供回看。</p>}
          {(view.repair?.plans || []).length > 0 ? <ul className="memory-plans" aria-label="记忆待办">{view.repair.plans.map((plan, index) => {
            const label = readiness[plan.readiness] || ['待处理', '请先核对这组记忆的状态。'];
            return <li key={(plan.page_ids || []).join('/') || index}><span className={`memory-badge ${plan.readiness}`}>{label[0]}</span><div><strong>旧页 {(plan.page_ids || []).join('、') || index + 1}</strong><p>{label[1]}</p>{plan.deferred_replacement && <p className="memory-muted">后写的正文会保留给正常记忆提取。</p>}</div></li>;
          })}</ul> : <p className="memory-notice">{action.review.length ? '待修复的组已处理，仍有旧事实需要核对。' : '当前没有需要修复或清理的旧记忆。'}</p>}
          {action.review.length > 0 && <p className="memory-warning">有 {action.review.length} 组内容仍需核对。一次修复成功也不会把这些未确定内容自动视为完成。本页展示处理状态，原有内容继续保留。</p>}
          {action.needsModel && <p className="memory-warning">可修复的正文需要记忆模型。请先到设置中配置，再回来修复。</p>}
          <div className="memory-action"><button key={JSON.stringify(action.operation)} type="button" className="button primary" disabled={!mayRepair} onClick={() => void controller.repair(action.operation)}>{waiting ? '修复进行中…' : knownFailure ? '重试修复记忆' : action.ready.length ? '修复记忆' : action.empty.length ? '清理空白旧记忆' : '修复记忆'}</button><p>{action.ready.length ? '每次处理一组，明确点击后才调用模型。' : action.empty.length ? '这次只清理空白旧页，不调用模型。' : action.waiting.length ? '等待替换正文落下后，再继续修复。' : action.review.length ? '待核对的内容会继续保留。' : '查看和刷新此页不会启动模型。'}</p></div>
        </>}
      </>}
      <div className="dialog-actions">{onManage && <button type="button" className="button" onClick={onManage}>管理资料、事实与人物知情</button>}<button type="button" className="button" onClick={onClose}>回到手札</button></div>
    </div>
  </Modal>;
}
