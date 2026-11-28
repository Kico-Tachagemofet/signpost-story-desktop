import React, { useEffect, useRef, useState } from 'react';

const PRESET_DIRECTIONS = [
  '帮我梳理并微调这一版的语气与处境',
  '检查设定与当前模组开局是否自然衔接',
  '按当前职业等级检查装备与法术搭配',
];

function normalizeModelOverride(selectedId, options = []) {
  if (!selectedId || selectedId === 'default') return null;
  const matched = options.find(opt => opt?.option_id === selectedId);
  if (matched?.provider_id) {
    return { provider_id: String(matched.provider_id), model: matched.model ? String(matched.model) : null };
  }
  const sep = selectedId.indexOf('::');
  if (sep > 0) {
    const provider_id = selectedId.slice(0, sep).trim();
    const model = selectedId.slice(sep + 2).trim();
    return provider_id ? { provider_id, model: model || null } : null;
  }
  return null;
}

export function CharacterAssistantPanel({
  client = null,
  characterName = '',
  classSummary = '',
  tags = [],
  personaText = '',
  personaNotes = '',
  hasBasePersona = false,
  hasNotes = false,
  disabled = false,
  onApplyNotes = null,
  onCollapse,
}) {
  const [draft, setDraft] = useState('');
  const [selectedPreset, setSelectedPreset] = useState('');
  const [messages, setMessages] = useState([]);
  const [modelChoices, setModelChoices] = useState(null);
  const [modelsConfigured, setModelsConfigured] = useState(true);
  const [selectedOption, setSelectedOption] = useState('default');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [appliedMsgIds, setAppliedMsgIds] = useState(() => ({}));
  const scrollRef = useRef(null);
  const activeRef = useRef(true);

  useEffect(() => {
    activeRef.current = true;
    return () => { activeRef.current = false; };
  }, []);

  useEffect(() => {
    if (!client?.getCharacterAssistantModels) return;
    let alive = true;
    Promise.resolve(client.getCharacterAssistantModels())
      .then(res => {
        if (!alive || !activeRef.current) return;
        if (res?.model_choices) setModelChoices(res.model_choices);
        if (typeof res?.configured === 'boolean') setModelsConfigured(res.configured);
      })
      .catch(() => {});
    return () => { alive = false; };
  }, [client]);

  useEffect(() => {
    const el = scrollRef.current;
    if (el && typeof el.scrollHeight === 'number') el.scrollTop = el.scrollHeight;
  }, [messages.length, busy]);

  const applyPreset = direction => {
    setSelectedPreset(direction);
    const prefix = characterName ? `关于「${characterName}」` : '关于当前角色';
    const tagHint = tags.length > 0 ? `（版本：${tags.join(' · ')}）` : '';
    setDraft(`${prefix}${tagHint}：${direction}`);
  };

  const defaultChoice = modelChoices?.default || null;
  const options = Array.isArray(modelChoices?.options) ? modelChoices.options : [];
  const defaultLabel = !modelsConfigured && options.length === 0
    ? '未配置模型（请先到“设置”填写 API）'
    : defaultChoice?.label
      ? `默认：${defaultChoice.label}`
      : '默认模型（导演 / 叙述）';

  const sendMessage = async () => {
    const text = draft.trim();
    if (!text || busy) return;
    if (!client?.sendCharacterAssistantChat) {
      setError('当前离线视图不支持对话，请在连接本地服务后使用。');
      return;
    }
    const userMsg = { id: `u-${Date.now()}`, role: 'user', text };
    const history = messages.map(m => ({ role: m.role, content: m.text }));
    setMessages(prev => [...prev, userMsg]);
    setDraft('');
    setError('');
    setBusy(true);
    try {
      const modelOverride = normalizeModelOverride(selectedOption, options);
      const res = await client.sendCharacterAssistantChat({
        text,
        history,
        character: {
          name: characterName,
          class_summary: classSummary,
          tags,
          persona_text: personaText,
          persona_notes: personaNotes,
        },
        ...(modelOverride ? { model_override: modelOverride } : {}),
      });
      if (!activeRef.current) return;
      const assistantMsg = {
        id: `a-${Date.now()}`,
        role: 'assistant',
        text: String(res?.reply_text || '').trim() || '（暂无文字回复）',
        model: res?.model || '',
        suggestedSummary: res?.suggested_summary || '',
        suggestedNotes: res?.suggested_notes || '',
      };
      setMessages(prev => [...prev, assistantMsg]);
    } catch (err) {
      if (!activeRef.current) return;
      setDraft(prev => prev || text);
      setMessages(prev => prev.filter(m => m.id !== userMsg.id));
      setError(err?.detail || err?.message || '改卡助手未能回复，请检查设置中的模型连接。');
    } finally {
      if (activeRef.current) setBusy(false);
    }
  };

  const handleInsertNotes = (msgId, textToInsert) => {
    if (!onApplyNotes || !textToInsert) return;
    onApplyNotes(textToInsert);
    setAppliedMsgIds(prev => ({ ...prev, [msgId]: true }));
  };

  return (
    <aside className="character-assistant-panel" aria-label="改卡助手">
      <div className="assistant-head">
        <div>
          <span className="assistant-kicker">角色随行顾问</span>
          <h3>改卡助手</h3>
        </div>
        {onCollapse && (
          <button type="button" className="text-button assistant-collapse" onClick={onCollapse}>
            收起
          </button>
        )}
      </div>

      <div className="assistant-context-card">
        <div className="assistant-context-title">
          <strong>{characterName || '未命名角色'}</strong>
          {classSummary && <span>{classSummary}</span>}
        </div>
        <div className="assistant-context-tags">
          {tags.length > 0
            ? tags.map(tag => (
              <span className="version-tag-pill small" key={tag}>{tag}</span>
            ))
            : <span className="muted">尚未添加版本标签</span>}
        </div>
        <div className="assistant-context-flags">
          <span>{hasBasePersona ? '基础设定已就绪' : '基础设定待填写'}</span>
          <span>·</span>
          <span>{hasNotes ? '已填写本版微调' : '未填本版微调'}</span>
        </div>
      </div>

      <label className="assistant-model-row">
        <span className="assistant-section-label">助手模型</span>
        <select
          aria-label="选择改卡助手模型"
          value={selectedOption}
          disabled={busy}
          onChange={event => setSelectedOption(event.target.value)}
        >
          <option value="default">{defaultLabel}</option>
          {options.map(opt => (
            <option key={opt.option_id} value={opt.option_id}>
              {opt.label || `${opt.provider_id}${opt.model ? ` · ${opt.model}` : ''}`}
            </option>
          ))}
        </select>
      </label>

      <div className="assistant-presets">
        <span className="assistant-section-label">常用讨论方向</span>
        {PRESET_DIRECTIONS.map(direction => (
          <button
            type="button"
            key={direction}
            className={`assistant-preset-btn ${selectedPreset === direction ? 'active' : ''}`}
            disabled={busy}
            onClick={() => applyPreset(direction)}
          >
            {direction}
          </button>
        ))}
      </div>

      {messages.length > 0 && (
        <div className="assistant-chat-log" ref={scrollRef}>
          {messages.map(msg => (
            <article key={msg.id} className={`assistant-msg ${msg.role === 'user' ? 'from-user' : 'from-assistant'}`}>
              <div className="assistant-msg-meta">
                <small>{msg.role === 'user' ? '你' : '顾问'}</small>
                {msg.model && <span className="assistant-model-badge">{msg.model}</span>}
              </div>
              <div className="assistant-msg-body">{msg.text}</div>
              {msg.role === 'assistant' && msg.suggestedNotes && onApplyNotes && (
                <div className="assistant-suggestion-card">
                  <strong>{msg.suggestedSummary || '建议写入「本版微调」'}</strong>
                  <p>{msg.suggestedNotes}</p>
                  <button
                    type="button"
                    className="button small primary"
                    disabled={Boolean(appliedMsgIds[msg.id])}
                    onClick={() => handleInsertNotes(msg.id, msg.suggestedNotes)}
                  >
                    {appliedMsgIds[msg.id] ? '已填入左侧微调栏' : '填入本版微调'}
                  </button>
                </div>
              )}
            </article>
          ))}
          {busy && <p className="assistant-thinking">顾问正在阅读设定并组织建议…</p>}
        </div>
      )}
      {messages.length === 0 && busy && <p className="assistant-thinking">顾问正在阅读设定并组织建议…</p>}

      {error && <p className="field-error" role="alert">{error}</p>}

      <label className="field character-field assistant-draft-field">
        <span>和顾问聊聊改卡想法</span>
        <textarea
          rows={3}
          value={draft}
          disabled={busy || disabled}
          onChange={event => setDraft(event.target.value)}
          onKeyDown={event => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent?.isComposing && !event.isComposing) {
              event.preventDefault();
              if (!disabled) void sendMessage();
            }
          }}
          placeholder="点选上方方向，或直接问角色口吻、模组开局衔接与配装建议……"
        />
      </label>

      <div className="assistant-actions">
        {messages.length > 0 && (
          <button
            type="button"
            className="text-button"
            disabled={busy || disabled}
            onClick={() => { setMessages([]); setAppliedMsgIds({}); setError(''); }}
          >
            清空对话
          </button>
        )}
        <button
          type="button"
          className="button small primary"
          disabled={busy || disabled || !draft.trim()}
          onClick={() => void sendMessage()}
        >
          {busy ? '思考中…' : '发给顾问'}
        </button>
      </div>
    </aside>
  );
}
