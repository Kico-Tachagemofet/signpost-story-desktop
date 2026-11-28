import React, { useEffect, useMemo, useRef, useState } from 'react';

const MODEL_PREF_KEY = 'tidemark/director-agent-model/1';
const POLL_INTERVAL_MS = 500;
const SCOPE_LABELS = { scene: '当前场景', beat: '当前拍', branch: '整个分支' };

function makeRequestId() {
  if (typeof crypto?.randomUUID === 'function') return `da-${crypto.randomUUID()}`;
  return `da-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

function normalizeOverride(value, choices = null) {
  if (!value || value === 'default') return null;
  if (typeof value === 'string') {
    const options = Array.isArray(choices?.options) ? choices.options : [];
    const hit = options.find(opt => opt?.option_id === value);
    if (hit?.provider_id) return { provider_id: String(hit.provider_id), model: hit.model ? String(hit.model) : null };
    const sep = value.indexOf('::');
    if (sep > 0) {
      const provider_id = value.slice(0, sep).trim();
      const model = value.slice(sep + 2).trim();
      return provider_id ? { provider_id, model: model || null } : null;
    }
    return null;
  }
  if (typeof value === 'object') {
    if (value.option_id === 'default') return null;
    const provider_id = typeof value.provider_id === 'string' ? value.provider_id.trim() : '';
    if (!provider_id) return null;
    const model = typeof value.model === 'string' && value.model.trim() ? value.model.trim() : null;
    return { provider_id, model };
  }
  return null;
}

function readModelPref() {
  try {
    return normalizeOverride(JSON.parse(globalThis.localStorage?.getItem(MODEL_PREF_KEY) || 'null'));
  } catch {
    return null;
  }
}

function writeModelPref(override) {
  try {
    if (!override) globalThis.localStorage?.removeItem(MODEL_PREF_KEY);
    else globalThis.localStorage?.setItem(MODEL_PREF_KEY, JSON.stringify(override));
  } catch {
    /* Preference remains active in memory for the current session. */
  }
}

function formatActiveTool(activeTool) {
  if (!activeTool) return '';
  if (typeof activeTool === 'string') return activeTool.trim();
  if (typeof activeTool === 'object') return String(activeTool.label || activeTool.summary || activeTool.name || '').trim();
  return '';
}

function formatModelName(model) {
  if (!model) return '';
  if (typeof model === 'string') return model.trim();
  if (typeof model === 'object') return String(model.label || model.model || model.provider_id || '').trim();
  return '';
}

const INLINE_PATTERN = /(\*\*[^*\n]+\*\*|\*[^*\n]+\*|`[^`\n]+`)/g;

function renderInline(text, prefix) {
  const nodes = [];
  let last = 0;
  let idx = 0;
  let match;
  INLINE_PATTERN.lastIndex = 0;
  while ((match = INLINE_PATTERN.exec(text))) {
    if (match.index > last) nodes.push(text.slice(last, match.index));
    const token = match[0];
    const key = `${prefix}-${idx++}`;
    if (token.startsWith('**')) nodes.push(<strong key={key}>{token.slice(2, -2)}</strong>);
    else if (token.startsWith('`')) nodes.push(<code key={key} className="agent-inline-code">{token.slice(1, -1)}</code>);
    else nodes.push(<em key={key}>{token.slice(1, -1)}</em>);
    last = match.index + token.length;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

function AgentMarkdown({ text }) {
  const raw = String(text ?? '');
  if (!raw.trim()) return null;
  const lines = raw.split('\n');
  const blocks = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (/^\s*$/.test(line)) { i += 1; continue; }
    if (/^\s*```/.test(line)) {
      const body = [];
      i += 1;
      while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) { body.push(lines[i]); i += 1; }
      i += 1;
      blocks.push({ type: 'code', text: body.join('\n') });
      continue;
    }
    if (/^\s*(?:---+|\*\*\*+|___+)\s*$/.test(line)) { blocks.push({ type: 'hr' }); i += 1; continue; }
    const heading = line.match(/^\s*(#{1,4})\s+(.*)$/);
    if (heading) { blocks.push({ type: 'h', level: Math.min(4, heading[1].length), text: heading[2] }); i += 1; continue; }
    if (/^\s*>\s?/.test(line)) {
      const body = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) { body.push(lines[i].replace(/^\s*>\s?/, '')); i += 1; }
      blocks.push({ type: 'quote', text: body.join('\n') });
      continue;
    }
    if (/^\s*(?:[-*+]|\d+\.)\s+/.test(line)) {
      const ordered = /^\s*\d+\./.test(line);
      const items = [];
      while (i < lines.length && /^\s*(?:[-*+]|\d+\.)\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*(?:[-*+]|\d+\.)\s+/, ''));
        i += 1;
      }
      blocks.push({ type: 'list', ordered, items });
      continue;
    }
    const body = [line];
    i += 1;
    while (i < lines.length && !/^\s*$/.test(lines[i]) && !/^\s*(?:#{1,4}\s|```|>\s?|(?:[-*+]|\d+\.)\s)/.test(lines[i])) {
      body.push(lines[i]);
      i += 1;
    }
    blocks.push({ type: 'p', text: body.join('\n') });
  }
  return <div className="agent-md">
    {blocks.map((block, index) => {
      if (block.type === 'hr') return <hr key={index} />;
      if (block.type === 'h') return React.createElement(`h${block.level + 2}`, { key: index, className: 'agent-md-heading' }, renderInline(block.text, `h${index}`));
      if (block.type === 'quote') return <blockquote key={index}>{renderInline(block.text, `q${index}`)}</blockquote>;
      if (block.type === 'list') {
        return React.createElement(
          block.ordered ? 'ol' : 'ul',
          { key: index },
          block.items.map((item, at) => <li key={at}>{renderInline(item, `l${index}-${at}`)}</li>),
        );
      }
      if (block.type === 'code') {
        return <details key={index} className="agent-code-fold"><summary>查看片段</summary><pre>{block.text}</pre></details>;
      }
      return <p key={index}>{block.text.split('\n').flatMap((part, at) => at === 0 ? renderInline(part, `p${index}-${at}`) : [<br key={`br-${index}-${at}`} />, ...renderInline(part, `p${index}-${at}`)])}</p>;
    })}
  </div>;
}

function ToolTracesCapsule({ traces = [], defaultOpen = false }) {
  if (!Array.isArray(traces) || traces.length === 0) return null;
  return <details className="agent-tool-traces" open={defaultOpen || undefined}>
    <summary>🔍 已查阅 {traces.length} 项资料</summary>
    <ul className="agent-tool-trace-list">
      {traces.map((trace, at) => {
        const label = typeof trace === 'string' ? trace : String(trace?.label || trace?.name || '查阅资料');
        const summary = typeof trace === 'object' && trace?.summary ? String(trace.summary) : '';
        const status = typeof trace === 'object' && trace?.status ? trace.status : 'done';
        return <li key={trace?.tool_id || at} data-status={status}>
          <span className="agent-tool-trace-label">{status === 'error' ? '⚠ ' : ''}{label}</span>
          {summary && <small className="agent-tool-trace-summary">{summary}</small>}
        </li>;
      })}
    </ul>
  </details>;
}

function upsertMessage(messages = [], incoming) {
  if (!incoming) return messages;
  const list = [...messages];
  const idx = list.findIndex(item =>
    (incoming.message_id && item.message_id === incoming.message_id)
    || (incoming.request_id && item.request_id === incoming.request_id && item.role === incoming.role));
  if (idx >= 0) list[idx] = { ...list[idx], ...incoming, optimistic: false };
  else list.push({ ...incoming, optimistic: false });
  return list;
}

export function DirectorAgentChat({ state, client, onOpenSettings, visible = false, compact = false }) {
  const [agentState, setAgentState] = useState(null);
  const [loading, setLoading] = useState(false);
  const [draft, setDraft] = useState('');
  const [modelOverride, setModelOverride] = useState(() => readModelPref());
  const [activeJob, setActiveJob] = useState(null);
  const [liveStream, setLiveStream] = useState(null);
  const [cancelling, setCancelling] = useState(false);
  const [applyingId, setApplyingId] = useState('');
  const [clearing, setClearing] = useState(false);
  const [error, setError] = useState('');
  const [statusNote, setStatusNote] = useState('');

  const scrollRef = useRef(null);
  const pollTimerRef = useRef(null);
  const aliveRef = useRef(true);
  const scopeKey = `${state.game?.game_id || ''}:${state.game?.branch_id || ''}`;
  const scopeRef = useRef(scopeKey);
  scopeRef.current = scopeKey;

  const stopPolling = () => {
    if (pollTimerRef.current != null) {
      clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  };

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
      stopPolling();
    };
  }, []);

  useEffect(() => {
    stopPolling();
    setAgentState(null);
    setActiveJob(null);
    setLiveStream(null);
    setError('');
    setStatusNote('');
    setCancelling(false);
    setApplyingId('');
  }, [scopeKey]);

  const pollRequest = useRef(null);
  pollRequest.current = async (requestId, expectedScope) => {
    if (!aliveRef.current || scopeRef.current !== expectedScope || !requestId) return;
    if (typeof client?.pollDirectorAgentRequest !== 'function') return;
    try {
      const res = await client.pollDirectorAgentRequest(requestId);
      if (!aliveRef.current || scopeRef.current !== expectedScope || !res) return;
      const job = res.job || null;
      const stream = res.live_stream || job?.live_stream || null;
      if (job?.status === 'running') {
        setActiveJob(job);
        setLiveStream(stream || { preview_text: '', active_tool: null, tool_traces: [], char_count: 0 });
        stopPolling();
        pollTimerRef.current = setTimeout(() => {
          void pollRequest.current?.(requestId, expectedScope);
        }, POLL_INTERVAL_MS);
        return;
      }
      stopPolling();
      setActiveJob(null);
      setLiveStream(null);
      setCancelling(false);
      if (res.message) {
        setAgentState(prev => ({
          ...(prev || {}),
          messages: upsertMessage(prev?.messages || [], res.message),
          active_job: null,
        }));
      } else if (typeof client?.getDirectorAgentState === 'function') {
        const refreshed = await client.getDirectorAgentState().catch(() => null);
        if (aliveRef.current && scopeRef.current === expectedScope && refreshed) {
          setAgentState(refreshed);
        }
      }
      if (job?.status === 'failed') {
        setError(job.error?.detail || job.error?.message || '导演这次没能完成回复。');
      } else if (job?.status === 'cancelled' || job?.status === 'interrupted') {
        setStatusNote(res.message ? '生成已停止，已保留当前片段。' : '生成已停止。');
      }
    } catch (failure) {
      if (!aliveRef.current || scopeRef.current !== expectedScope) return;
      stopPolling();
      setActiveJob(null);
      setLiveStream(null);
      setCancelling(false);
      setError(failure?.message || '轮询导演回复状态失败。');
    }
  };

  const loadState = async () => {
    if (!state.game || state.readOnly || state.endpoint?.status !== 'ready') return;
    if (typeof client?.getDirectorAgentState !== 'function') return;
    const expectedScope = scopeKey;
    setLoading(true);
    try {
      const next = await client.getDirectorAgentState();
      if (!aliveRef.current || scopeRef.current !== expectedScope || !next) return;
      setAgentState(next);
      setError('');
      if (next.active_job?.status === 'running' && next.active_job.request_id) {
        setActiveJob(next.active_job);
        setLiveStream(next.active_job.live_stream || { preview_text: '', active_tool: null, tool_traces: [], char_count: 0 });
        stopPolling();
        pollTimerRef.current = setTimeout(() => {
          void pollRequest.current?.(next.active_job.request_id, expectedScope);
        }, POLL_INTERVAL_MS);
      } else {
        setActiveJob(null);
        setLiveStream(null);
      }
    } catch (failure) {
      if (aliveRef.current && scopeRef.current === expectedScope) {
        setError(failure?.message || '无法读取导演聊天状态。');
      }
    } finally {
      if (aliveRef.current && scopeRef.current === expectedScope) setLoading(false);
    }
  };

  useEffect(() => {
    if (!visible) {
      stopPolling();
      return;
    }
    void loadState();
  }, [visible, scopeKey, state.endpoint?.status, state.readOnly]);

  const messages = agentState?.messages || [];
  const liveActiveTool = formatActiveTool(liveStream?.active_tool);
  const livePreviewText = typeof liveStream?.preview_text === 'string' ? liveStream.preview_text : '';
  const liveTraces = Array.isArray(liveStream?.tool_traces) ? liveStream.tool_traces : [];

  useEffect(() => {
    if (!visible || !scrollRef.current) return;
    scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
  }, [visible, messages.length, activeJob?.request_id, livePreviewText.length, liveActiveTool, liveTraces.length]);

  const modelChoices = agentState?.model_choices || null;
  const defaultChoice = modelChoices?.default || null;
  const modelOptions = useMemo(() => (Array.isArray(modelChoices?.options) ? modelChoices.options : []), [modelChoices?.options]);
  const matchedOption = modelOverride?.provider_id
    ? modelOptions.find(opt => opt.provider_id === modelOverride.provider_id && (opt.model || null) === (modelOverride.model || null))
    : null;
  const selectedOptionId = matchedOption
    ? matchedOption.option_id
    : (modelOverride?.provider_id ? `${modelOverride.provider_id}::${modelOverride.model || ''}` : 'default');
  const defaultOptionLabel = defaultChoice?.label ? `默认：${defaultChoice.label}` : '默认导演模型';

  const handleModelSelect = event => {
    const value = event.target.value;
    const next = !value || value === 'default' ? null : normalizeOverride(value, modelChoices);
    setModelOverride(next);
    writeModelPref(next);
  };

  const isRunning = activeJob?.status === 'running';
  const sendBlocked = Boolean(state.readOnly || isRunning || state.endpoint?.status !== 'ready');

  const handleSend = async event => {
    event?.preventDefault?.();
    const trimmed = draft.trim();
    if (!trimmed || sendBlocked) return;
    if (typeof client?.sendDirectorAgent !== 'function') return;

    const reqId = makeRequestId();
    const expectedScope = scopeKey;
    const optimisticMessage = {
      message_id: `optimistic-${reqId}`,
      role: 'user',
      text: trimmed,
      request_id: reqId,
      optimistic: true,
    };

    setDraft('');
    setError('');
    setStatusNote('');
    setAgentState(prev => ({
      ...(prev || {}),
      messages: upsertMessage(prev?.messages || [], optimisticMessage),
    }));
    setActiveJob({ request_id: reqId, status: 'running' });
    setLiveStream({ preview_text: '', active_tool: null, tool_traces: [], char_count: 0 });

    try {
      const result = await client.sendDirectorAgent({
        request_id: reqId,
        text: trimmed,
        model_override: modelOverride,
      });
      if (!aliveRef.current || scopeRef.current !== expectedScope) return;
      if (result?.message) {
        setAgentState(prev => ({
          ...(prev || {}),
          messages: upsertMessage(prev?.messages || [], result.message),
        }));
      }
      if (result?.job?.status === 'running') {
        setActiveJob(result.job);
        setLiveStream(result.job.live_stream || { preview_text: '', active_tool: null, tool_traces: [], char_count: 0 });
        stopPolling();
        pollTimerRef.current = setTimeout(() => {
          void pollRequest.current?.(reqId, expectedScope);
        }, POLL_INTERVAL_MS);
      } else {
        void pollRequest.current?.(reqId, expectedScope);
      }
    } catch (failure) {
      if (!aliveRef.current || scopeRef.current !== expectedScope) return;
      setActiveJob(null);
      setLiveStream(null);
      setDraft(prev => prev || trimmed);
      setAgentState(prev => prev ? {
        ...prev,
        messages: (prev.messages || []).filter(msg => msg.message_id !== optimisticMessage.message_id),
      } : prev);
      setError(failure?.message || '向导演发送消息失败。');
    }
  };

  const handleCancel = async () => {
    const reqId = activeJob?.request_id;
    if (!reqId || cancelling || typeof client?.cancelDirectorAgent !== 'function') return;
    const expectedScope = scopeKey;
    setCancelling(true);
    try {
      const res = await client.cancelDirectorAgent(reqId);
      if (!aliveRef.current || scopeRef.current !== expectedScope) return;
      if (res?.already_finished || (res?.job && res.job.status !== 'running')) {
        void pollRequest.current?.(reqId, expectedScope);
      } else {
        setStatusNote('正在停止生成…');
      }
    } catch (failure) {
      if (aliveRef.current && scopeRef.current === expectedScope) {
        setCancelling(false);
        setError(failure?.message || '停止生成失败。');
      }
    }
  };

  const handleApplyProposal = async (requestId, proposalId) => {
    if (!requestId || !proposalId || applyingId || typeof client?.applyDirectorAgentProposal !== 'function') return;
    const expectedScope = scopeKey;
    setApplyingId(proposalId);
    setError('');
    setStatusNote('');
    try {
      const updated = await client.applyDirectorAgentProposal({ request_id: requestId, proposal_id: proposalId });
      if (!aliveRef.current || scopeRef.current !== expectedScope) return;
      if (Array.isArray(updated?.messages)) {
        setAgentState(updated);
      } else {
        setAgentState(prev => {
          if (!prev) return prev;
          return {
            ...prev,
            messages: (prev.messages || []).map(msg => ({
              ...msg,
              proposals: (msg.proposals || []).map(prop =>
                prop.proposal_id === proposalId ? { ...prop, applied: true } : prop),
            })),
          };
        });
      }
      setStatusNote('已应用到本局导演指导。');
    } catch (failure) {
      if (aliveRef.current && scopeRef.current === expectedScope) {
        setError(failure?.message || '应用导演提案失败。');
      }
    } finally {
      if (aliveRef.current && scopeRef.current === expectedScope) setApplyingId('');
    }
  };

  const handleClear = async () => {
    if (clearing || isRunning || state.readOnly || typeof client?.clearDirectorAgent !== 'function') return;
    const expectedScope = scopeKey;
    setClearing(true);
    setError('');
    setStatusNote('');
    try {
      const updated = await client.clearDirectorAgent();
      if (!aliveRef.current || scopeRef.current !== expectedScope) return;
      setAgentState(prev => (updated && typeof updated === 'object'
        ? updated
        : { ...(prev || {}), messages: [], active_job: null }));
    } catch (failure) {
      if (aliveRef.current && scopeRef.current === expectedScope) {
        setError(failure?.message || '清空对话失败。');
      }
    } finally {
      if (aliveRef.current && scopeRef.current === expectedScope) setClearing(false);
    }
  };

  return <section className={`director-agent-chat${compact ? ' is-compact' : ''}`} aria-label="和导演聊聊">
    <div className="agent-chat-topbar">
      <label className="agent-model-picker">
        <span className="agent-model-label">模型</span>
        <select aria-label="选择导演聊天模型" value={selectedOptionId} disabled={isRunning || state.readOnly} onChange={handleModelSelect}>
          <option value="default">{defaultOptionLabel}</option>
          {modelOptions.map(option => (
            <option key={option.option_id} value={option.option_id}>
              {option.label || `${option.provider_id}${option.model ? ` · ${option.model}` : ''}`}
            </option>
          ))}
          {modelOverride?.provider_id && !matchedOption && (
            <option value={selectedOptionId}>
              {modelOverride.model ? `${modelOverride.provider_id} · ${modelOverride.model}` : modelOverride.provider_id}
            </option>
          )}
        </select>
      </label>
      <button type="button" className="text-button agent-clear-btn" disabled={isRunning || clearing || state.readOnly || messages.length === 0} onClick={handleClear}>
        清空对话
      </button>
    </div>

    <div className="director-chat-transcript agent-chat-transcript" ref={scrollRef}>
      <div className="director-chat-messages">
        {loading && messages.length === 0 && <p className="chat-empty">正在连接导演工作台…</p>}
        {!loading && messages.length === 0 && !isRunning && (
          <div className="chat-empty">
            <p>随时找导演聊聊剧情走向、角色心境或场面节奏；需要查阅模组设定、前文事件或导演笔记时，导演会自动按需翻看。</p>
            {defaultChoice && !defaultChoice.provider_id && onOpenSettings && (
              <p><button type="button" className="text-button" onClick={onOpenSettings}>去配置导演模型</button></p>
            )}
          </div>
        )}
        {messages.map((message, index) => {
          const isUser = message.role === 'user';
          const modelTag = !isUser ? formatModelName(message.model) : '';
          const traces = !isUser && Array.isArray(message.tool_traces) ? message.tool_traces : [];
          const proposals = !isUser && Array.isArray(message.proposals) ? message.proposals : [];
          return <article key={message.message_id || `${message.request_id || index}-${message.role}`} className={`chat-bubble ${isUser ? 'from-user' : 'from-director'}`}>
            <div className="agent-bubble-head">
              <small>{isUser ? '你' : '导演'}{message.optimistic ? ' · 发送中' : ''}</small>
              {modelTag && <span className="agent-model-tag">{modelTag}</span>}
            </div>
            {traces.length > 0 && <ToolTracesCapsule traces={traces} />}
            {isUser ? <p>{message.text}</p> : <AgentMarkdown text={message.text} />}
            {proposals.map((proposal, pIdx) => {
              const applied = proposal.applied === true;
              const notes = Array.isArray(proposal.notes)
                ? proposal.notes
                : (typeof proposal.notes === 'string' && proposal.notes.trim() ? [proposal.notes.trim()] : []);
              const scopeText = SCOPE_LABELS[proposal.scope] || '';
              return <section key={proposal.proposal_id || pIdx} className={`agent-proposal-card${applied ? ' is-applied' : ''}`} aria-label="导演指导更新提案">
                <div className="agent-proposal-head">
                  <strong>{proposal.summary || '建议更新本局导演指导'}</strong>
                  {scopeText && <span className="agent-proposal-scope">{scopeText}</span>}
                </div>
                {proposal.guidance_text && <p className="agent-proposal-guidance">{proposal.guidance_text}</p>}
                {notes.length > 0 && <ul className="agent-proposal-notes">
                  {notes.map((note, nIdx) => {
                    const content = typeof note === 'string' ? note : (note?.text || note?.content || '');
                    const kind = typeof note === 'object' && note?.kind ? `${note.kind}：` : '';
                    return content ? <li key={nIdx}>{kind}{content}</li> : null;
                  })}
                </ul>}
                <div className="agent-proposal-actions">
                  {applied ? <span className="agent-proposal-applied">✓ 已应用</span> : (
                    <button type="button" className="button primary small" disabled={applyingId === proposal.proposal_id || state.readOnly}
                      onClick={() => handleApplyProposal(proposal.request_id || message.request_id, proposal.proposal_id)}>
                      {applyingId === proposal.proposal_id ? '正在应用…' : '应用到本局导演指导'}
                    </button>
                  )}
                </div>
              </section>;
            })}
          </article>;
        })}
        {isRunning && <article className="chat-bubble from-director agent-live-bubble" role="status" aria-live="polite">
          <div className="agent-bubble-head">
            <small>导演 · 思考与回复中</small>
            <button type="button" className="button small danger agent-stop-btn" disabled={cancelling} onClick={handleCancel}>
              {cancelling ? '停止中…' : '停止'}
            </button>
          </div>
          {liveActiveTool && <div className="agent-tool-active-pill" role="status">
            <span className="agent-tool-dot" aria-hidden="true" />
            <span>{liveActiveTool}</span>
          </div>}
          {liveTraces.length > 0 && <ToolTracesCapsule traces={liveTraces} defaultOpen />}
          {livePreviewText ? <AgentMarkdown text={livePreviewText} /> : (
            <p className="agent-live-waiting">{liveActiveTool ? '正在整理查阅内容…' : '正在连接导演…'}</p>
          )}
        </article>}
      </div>
    </div>

    {(error || statusNote || state.readOnly) && <div className="agent-chat-notices">
      {error && <p className="chat-status agent-chat-error" role="alert">
        <span>{error}</span>
        {onOpenSettings && /模型|model|provider|未配置/i.test(error) && (
          <button type="button" className="text-button" onClick={onOpenSettings}>检查导演设置</button>
        )}
      </p>}
      {!error && statusNote && <p className="chat-status" role="status">{statusNote}</p>}
      {state.readOnly && <p className="chat-status">只读回看模式不可发送消息或修改指导。</p>}
    </div>}

    <form className="director-chat-compose" onSubmit={handleSend}>
      <div className="chat-composer-fields">
        <label className="chat-input-label">
          <span className="chat-input-caption">想和导演聊什么</span>
          <textarea
            rows={compact ? 2 : 3}
            value={draft}
            disabled={state.readOnly}
            placeholder="直接聊聊剧情、角色或气氛；想改本局导演指导也可以直接说。"
            onChange={event => setDraft(event.target.value)}
            onKeyDown={event => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent?.isComposing && !event.isComposing) {
                event.preventDefault();
                void handleSend();
              }
            }}
          />
        </label>
      </div>
      <div className="chat-send-row">
        {!compact && <span className="field-note">Enter 发送 · Shift+Enter 换行</span>}
        <button type="submit" className="button primary" disabled={sendBlocked || !draft.trim()}>发送</button>
      </div>
    </form>
  </section>;
}
