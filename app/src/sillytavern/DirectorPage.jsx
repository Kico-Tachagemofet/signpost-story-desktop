import React, { useEffect, useState } from 'react';
import { MODES } from './labels.js';
import { computeCandidateDiff, display } from './model.js';
import { FailedJobBar, Markdown, RawDataFold } from './shared.jsx';
import { sillytavernJobRunning } from '../sillytavern-controller.js';

function parseJobTimestamp(value) {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string' && value.trim()) {
    const parsed = Date.parse(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return null;
}

function formatModelLabel(model) {
  if (!model) return '';
  if (typeof model === 'string') return model.trim();
  if (typeof model === 'object') {
    return String(model.label || model.model || model.provider_id || '').trim();
  }
  return '';
}

function formatActiveTool(activeTool) {
  if (!activeTool) return '';
  if (typeof activeTool === 'string') return activeTool.trim();
  if (typeof activeTool === 'object') {
    return String(activeTool.label || activeTool.summary || activeTool.name || '').trim();
  }
  return '';
}

function ToolTracesCapsule({ traces = [], defaultOpen = false }) {
  if (!Array.isArray(traces) || traces.length === 0) return null;
  return <details className="st-tool-traces" open={defaultOpen || undefined}>
    <summary>🔍 已查阅 {traces.length} 项资料</summary>
    <ul className="st-tool-trace-list">
      {traces.map((trace, at) => {
        const label = typeof trace === 'string'
          ? trace
          : String(trace?.label || trace?.name || '查阅资料');
        const summary = typeof trace === 'object' && trace?.summary ? String(trace.summary) : '';
        const status = typeof trace === 'object' && trace?.status ? trace.status : 'done';
        return <li key={trace?.tool_id || at} data-status={status}>
          <span className="st-tool-trace-label">{status === 'error' ? '⚠ ' : ''}{label}</span>
          {summary && <small className="st-tool-trace-summary">{summary}</small>}
        </li>;
      })}
    </ul>
  </details>;
}

function DirectorLiveCard({ job, onCancel }) {
  const [mountTs] = useState(() => Date.now());
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [job?.request_id]);
  if (!job) return null;
  const startedAt = parseJobTimestamp(job.started_at || job.created_at) ?? job.localStartedAt ?? mountTs;
  const elapsedSeconds = Math.max(0, Math.floor((now - startedAt) / 1000));
  const stream = job.live_stream || {};
  const charCount = Number(stream.char_count || 0) || 0;
  const previewText = typeof stream.preview_text === 'string' ? stream.preview_text : '';
  const activeToolText = formatActiveTool(stream.active_tool);
  const traces = Array.isArray(stream.tool_traces) ? stream.tool_traces : [];

  return <article className="st-live-card is-director" role="status" aria-live="polite">
    <header className="st-live-head">
      <div className="st-live-meta">
        <strong>正在与导演讨论…</strong>
        <span>已耗时 {elapsedSeconds} 秒 / 已生成 {charCount} 字</span>
      </div>
      {onCancel && <button type="button" className="button small danger" onClick={() => onCancel(job.request_id)}>停止生成</button>}
    </header>
    {activeToolText && <div className="st-tool-active-pill" role="status">
      <span className="st-tool-dot" aria-hidden="true" />
      <span>{activeToolText}</span>
    </div>}
    {traces.length > 0 && <ToolTracesCapsule traces={traces} defaultOpen />}
    {previewText ? <div className="st-live-preview st-director-prose"><Markdown text={previewText} /></div>
      : <p className="st-note">{activeToolText ? '正在按需查阅资料并整理回复…' : '正在等待导演回应…'}</p>}
  </article>;
}

export function DirectorPage({ state, controller, blocked, go }) {
  if (!state.view) return <div className="st-page"><p className="st-note">还没有打开小剧场。</p></div>;
  const messages = state.view.director_messages || [];
  const activeJob = state.attempt || (sillytavernJobRunning(state.view?.active_job) ? state.view.active_job : null);
  const showDirectorLive = Boolean(activeJob && activeJob.operation === 'discuss');
  const failedDirectorJob = state.lastFailedJob && state.lastFailedJob.operation === 'discuss' ? state.lastFailedJob : null;

  const modelChoices = state.catalog?.director_models || null;
  const defaultChoice = modelChoices?.default || null;
  const modelOptions = Array.isArray(modelChoices?.options) ? modelChoices.options : [];
  const currentOverride = state.directorModelOverride || null;
  const matchedOption = currentOverride?.provider_id
    ? modelOptions.find(opt => opt.provider_id === currentOverride.provider_id && (opt.model || null) === (currentOverride.model || null))
    : null;
  const selectedOptionId = matchedOption
    ? matchedOption.option_id
    : (currentOverride?.provider_id ? `${currentOverride.provider_id}::${currentOverride.model || ''}` : 'default');
  const defaultLabel = defaultChoice?.label ? `默认：${defaultChoice.label}` : '默认导演模型';

  const handleModelChange = event => {
    const value = event.target.value;
    if (!value || value === 'default') {
      controller.setDirectorModelOverride?.(null);
      return;
    }
    const option = modelOptions.find(item => item.option_id === value);
    if (option) {
      controller.setDirectorModelOverride?.({ provider_id: option.provider_id, model: option.model ?? null });
    } else {
      controller.setDirectorModelOverride?.(value);
    }
  };

  return <div className="st-page">
    <section className="st-director-toolbar" aria-label="小剧场导演模型与说明">
      <div className="st-director-model-row">
        <label className="st-director-model-picker">
          <span>导演模型</span>
          <select aria-label="选择小剧场导演模型" value={selectedOptionId} disabled={blocked} onChange={handleModelChange}>
            <option value="default">{defaultLabel}</option>
            {modelOptions.map(option => (
              <option key={option.option_id} value={option.option_id}>
                {option.label || `${option.provider_id}${option.model ? ` · ${option.model}` : ''}`}
              </option>
            ))}
            {currentOverride?.provider_id && !matchedOption && (
              <option value={selectedOptionId}>
                {currentOverride.model ? `${currentOverride.provider_id} · ${currentOverride.model}` : currentOverride.provider_id}
              </option>
            )}
          </select>
        </label>
      </div>
      <p className="st-note">闲聊直接对话；需要时自动按需翻看前文/世界书/创作方法。确认采用建议后才会影响后续续写。</p>
    </section>
    <div className="st-director-log">
      {messages.map((message, index) => {
        const isUser = message.role === 'user';
        const hasCandidate = Boolean(
          message.arrangement
          || message.selection
          || (Array.isArray(message.candidate_diff) && message.candidate_diff.length > 0),
        );
        const diffItems = hasCandidate ? computeCandidateDiff(state.view, message, state.catalog, state.directories) : [];
        const hasManagement = Array.isArray(message.management) && message.management.length > 0;
        const applied = message.applied_revision != null;
        const modelTag = !isUser ? formatModelLabel(message.model) : '';
        const toolTraces = !isUser && Array.isArray(message.tool_traces) ? message.tool_traces : [];
        return <article key={message.message_id || index} className={`st-director-msg ${isUser ? 'is-user' : 'is-assistant'}`}>
          <header className="st-director-msg-head">
            <h3>{isUser ? '你' : '小剧场导演'}{message.optimistic ? ' · 刚发出' : ''}</h3>
            {modelTag && <span className="st-model-badge">{modelTag}</span>}
          </header>
          {toolTraces.length > 0 && <ToolTracesCapsule traces={toolTraces} />}
          {isUser
            ? <div className="st-prose">{display(message.text)}</div>
            : <div className="st-prose st-director-prose"><Markdown text={display(message.text)} /></div>}
          {hasCandidate && <section className="st-director-candidate">
            <div className="st-director-candidate-head">
              <strong>建议：{message.arrangement?.mode ? MODES[message.arrangement.mode] : '调整剧场设置'}</strong>
              {applied && <span className="st-badge-applied">
                {`✓ 已采用（r${message.applied_revision}${message.persisted_defaults ? ' · 已存为全局默认' : ''}）`}
              </span>}
            </div>
            {diffItems.length > 0 && <ul className="st-diff-list">
              {diffItems.map((item, at) => <li key={at} data-kind={item.kind || 'change'}>{item.label}</li>)}
            </ul>}
            {!applied && <div className="st-actions st-director-actions">
              <button type="button" className="button primary small" disabled={blocked || !message.request_id}
                onClick={() => controller.adoptDirectorCandidate(message.request_id, { persistDefaults: false })}>
                仅应用到本剧场
              </button>
              <button type="button" className="button primary small" disabled={blocked || !message.request_id}
                onClick={() => controller.adoptDirectorCandidate(message.request_id, { persistDefaults: true })}>
                应用并存为全局默认
              </button>
              <button type="button" className="text-button" disabled={blocked || !message.request_id}
                onClick={async () => {
                  const entry = await controller.previewArrangement(message.arrangement || null, message.request_id);
                  if (entry) go(!message.arrangement && message.selection ? 'adopt' : 'style', { fromDirector: message.request_id });
                }}>
                在工作台检查完整预览
              </button>
            </div>}
          </section>}
          {hasManagement && <details className="st-director-management">
            <summary>灵体拓展的管理建议（{message.management.length} 条，不会自动执行）</summary>
            <ul className="st-diff-list">
              {message.management.map((item, at) => <li key={at}>{item?.reason ? (item?.entry_id ? `${item.entry_id}：${item.reason}` : item.reason) : item?.detail || item?.summary || item?.title || (typeof item === 'string' ? item : '需要到灵体拓展核对的管理建议')}</li>)}
            </ul>
            <RawDataFold data={message.management} />
            <p className="st-note">请到灵体拓展的资料／对象／字卡管理里自己核对后操作；这里的讨论不会自动抽取或解读。</p>
          </details>}
        </article>;
      })}
      {!messages.length && !showDirectorLive && <p className="st-empty">还没有讨论。可以随便聊聊剧情走向、节奏取舍，或请导演比较现有文风。</p>}
      {showDirectorLive && <DirectorLiveCard job={activeJob} onCancel={id => controller.cancelRequest(id)} />}
    </div>
    <FailedJobBar
      job={failedDirectorJob}
      pending={state.pending}
      onRetry={id => controller.retryUnsent(id)}
      onDismiss={() => controller.dismissLastFailedJob()}
    />
    <form className="st-composer" onSubmit={event => { event.preventDefault(); controller.submit(true); }}>
      <label className="st-field">想和导演说什么<textarea rows="4" value={state.directorDraft} onChange={event => controller.setDraft(event.target.value, true)} /></label>
      <div className="st-composer-actions"><span>草稿留在这个分支。</span>
        {showDirectorLive && <button type="button" className="button small danger" onClick={() => controller.cancelRequest(activeJob.request_id)}>停止生成</button>}
        <button type="submit" className="button primary" disabled={blocked || !state.directorDraft.trim()}>发送给导演</button></div>
    </form>
  </div>;
}
