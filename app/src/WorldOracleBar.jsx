import React, { useEffect, useRef, useState } from 'react';

const EMERGENCE_KINDS = [
  { id: '遭遇定性', label: '遭遇定性', hint: '三相集锁类型 + 雷诺曼显象' },
  { id: '行动结算', label: '行动结算', hint: '茭杯定成败 + 三相定后果' },
  { id: 'NPC初遇', label: 'NPC初遇', hint: '双雷诺曼定来历 + 茭杯定态度' },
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

export function WorldOracleBar({ client = null, gameKey = '', disabled = false, notify = null }) {
  const [activeTab, setActiveTab] = useState(null);
  const [modelChoices, setModelChoices] = useState(null);
  const [modelsConfigured, setModelsConfigured] = useState(true);
  const [selectedModel, setSelectedModel] = useState('default');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  // 求外应 / 问氛围
  const [omenIntent, setOmenIntent] = useState('');
  const [omenResult, setOmenResult] = useState(null);

  // 涌现判定包
  const [emergenceKind, setEmergenceKind] = useState('遭遇定性');
  const [emergenceTrigger, setEmergenceTrigger] = useState('');
  const [emergenceResult, setEmergenceResult] = useState(null);

  // 单盲支线暗匣
  const [sqState, setSqState] = useState({ standby: null, active: [], resolved: [] });
  const [sqAnchor, setSqAnchor] = useState('');
  const [sqConcern, setSqConcern] = useState('');
  const [sqScale, setSqScale] = useState('small');
  const [sqUseSeed, setSqUseSeed] = useState(true);
  const [outcomeNotes, setOutcomeNotes] = useState(() => ({}));
  const [revealedMap, setRevealedMap] = useState(() => ({}));
  const [openReveals, setOpenReveals] = useState(() => ({}));
  const sqMutationSeq = useRef(0);
  const sqInFlight = useRef(0);

  useEffect(() => {
    sqInFlight.current = 0;
    sqMutationSeq.current += 1;
    setOmenResult(null);
    setEmergenceResult(null);
    setRevealedMap({});
    setOpenReveals({});
    setError('');
  }, [gameKey]);

  const refreshState = async () => {
    if (!client?.getWorldOracleModels && !client?.getSidequestState) return;
    const seq = sqMutationSeq.current;
    try {
      const [mRes, sqRes] = await Promise.all([
        client?.getWorldOracleModels ? Promise.resolve(client.getWorldOracleModels()).catch(() => null) : null,
        client?.getSidequestState ? Promise.resolve(client.getSidequestState()).catch(() => null) : null,
      ]);
      if (mRes?.model_choices) setModelChoices(mRes.model_choices);
      if (typeof mRes?.configured === 'boolean') setModelsConfigured(mRes.configured);
      if (sqRes?.ok && sqInFlight.current === 0 && seq === sqMutationSeq.current) {
        setSqState({
          standby: sqRes.standby || null,
          active: Array.isArray(sqRes.active) ? sqRes.active : [],
          resolved: Array.isArray(sqRes.resolved) ? sqRes.resolved : [],
        });
      } else if (sqRes?.model_choices && !mRes?.model_choices) {
        setModelChoices(sqRes.model_choices);
        if (typeof sqRes.configured === 'boolean') setModelsConfigured(sqRes.configured);
      }
    } catch {
      /* keep current view clean */
    }
  };

  useEffect(() => {
    void refreshState();
  }, [client, gameKey]);

  const defaultChoice = modelChoices?.default || null;
  const options = Array.isArray(modelChoices?.options) ? modelChoices.options : [];
  const defaultLabel = !modelsConfigured && options.length === 0
    ? '未配置模型（请先到“设置”填写 API）'
    : defaultChoice?.label
      ? `默认：${defaultChoice.label}`
      : '默认模型（轻指导 / 导演）';

  const currentOverride = normalizeModelOverride(selectedModel, options);

  const toggleTab = tab => {
    setError('');
    setActiveTab(prev => {
      const next = prev === tab ? null : tab;
      if (next) void refreshState();
      return next;
    });
  };

  const castOmen = async () => {
    const intent = omenIntent.trim();
    if (!intent || busy || disabled) return;
    if (!client?.castWorldOmen) {
      setError('当前视图暂未连接本地外应服务。');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const res = await client.castWorldOmen({
        intent,
        auto_import: true,
        model_override: currentOverride,
      });
      setOmenResult(res);
      setOmenIntent('');
      notify?.('世界外应已落成，并作为环境约束带入下一拍');
    } catch (err) {
      setError(err?.message || '抽取世界外应失败，请稍后重试。');
    } finally {
      setBusy(false);
    }
  };

  const castEmergence = async () => {
    const trigger = emergenceTrigger.trim();
    if (!trigger || busy || disabled) return;
    if (!client?.castWorldEmergence) {
      setError('当前视图暂未连接涌现判定服务。');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const res = await client.castWorldEmergence({
        kind: emergenceKind,
        trigger,
        auto_import: true,
        model_override: currentOverride,
      });
      setEmergenceResult(res);
      setEmergenceTrigger('');
      notify?.('涌现判定已锁定，并交给下一拍演绎承接');
    } catch (err) {
      setError(err?.message || '生成涌现判定包失败，请稍后重试。');
    } finally {
      setBusy(false);
    }
  };

  const generateSq = async () => {
    if (busy || disabled) return;
    if (!client?.generateSidequest) {
      setError('当前视图暂未连接支线生成器。');
      return;
    }
    sqInFlight.current += 1;
    sqMutationSeq.current += 1;
    setBusy(true);
    setError('');
    try {
      const res = await client.generateSidequest({
        anchor_hint: sqAnchor.trim(),
        concern_hint: sqConcern.trim(),
        scale: sqScale,
        use_symbol_seed: sqUseSeed,
        model_override: currentOverride,
      });
      if (res?.standby) {
        setSqState(prev => ({ ...prev, standby: res.standby }));
      } else {
        const latest = await client.getSidequestState?.().catch(() => null);
        if (latest?.ok) {
          setSqState({
            standby: latest.standby || null,
            active: Array.isArray(latest.active) ? latest.active : [],
            resolved: Array.isArray(latest.resolved) ? latest.resolved : [],
          });
        }
      }
      setSqAnchor('');
      setSqConcern('');
      notify?.('单盲支线暗卡已生成，幕后底牌已盖好');
    } catch (err) {
      setError(err?.message || '支线生成失败，请稍后重试。');
    } finally {
      sqInFlight.current = Math.max(0, sqInFlight.current - 1);
      sqMutationSeq.current += 1;
      setBusy(false);
    }
  };

  const confirmSq = async lineId => {
    if (!lineId || busy || disabled || !client?.confirmSidequest) return;
    sqInFlight.current += 1;
    sqMutationSeq.current += 1;
    setBusy(true);
    setError('');
    try {
      const res = await client.confirmSidequest(lineId);
      setSqState({
        standby: res?.standby || null,
        active: Array.isArray(res?.active) ? res.active : [],
        resolved: Array.isArray(res?.resolved) ? res.resolved : [],
      });
      notify?.('已确认进入支线：演员侧已同步幕后真相防吃书，玩家视角继续盖牌');
    } catch (err) {
      setError(err?.message || '确认进入支线失败。');
    } finally {
      sqInFlight.current = Math.max(0, sqInFlight.current - 1);
      sqMutationSeq.current += 1;
      setBusy(false);
    }
  };

  const dismissSq = async lineId => {
    if (!lineId || busy || disabled || !client?.dismissSidequest) return;
    sqInFlight.current += 1;
    sqMutationSeq.current += 1;
    setBusy(true);
    setError('');
    try {
      const res = await client.dismissSidequest(lineId);
      setSqState({
        standby: res?.standby || null,
        active: Array.isArray(res?.active) ? res.active : [],
        resolved: Array.isArray(res?.resolved) ? res.resolved : [],
      });
    } catch (err) {
      setError(err?.message || '取消待用支线失败。');
    } finally {
      sqInFlight.current = Math.max(0, sqInFlight.current - 1);
      sqMutationSeq.current += 1;
      setBusy(false);
    }
  };

  const resolveSq = async lineId => {
    if (!lineId || busy || disabled || !client?.resolveSidequest) return;
    sqInFlight.current += 1;
    sqMutationSeq.current += 1;
    setBusy(true);
    setError('');
    try {
      const res = await client.resolveSidequest({
        line_id: lineId,
        resolution_kind: 'completed',
        outcome_summary: (outcomeNotes[lineId] || '').trim(),
      });
      if (res?.truth_dossier) {
        setRevealedMap(prev => ({ ...prev, [lineId]: res }));
        setOpenReveals(prev => ({ ...prev, [lineId]: true }));
      }
      if (res?.state) {
        setSqState({
          standby: res.state.standby || null,
          active: Array.isArray(res.state.active) ? res.state.active : [],
          resolved: Array.isArray(res.state.resolved) ? res.state.resolved : [],
        });
      } else {
        const latest = await client.getSidequestState?.().catch(() => null);
        if (latest?.ok) {
          setSqState({
            standby: latest.standby || null,
            active: Array.isArray(latest.active) ? latest.active : [],
            resolved: Array.isArray(latest.resolved) ? latest.resolved : [],
          });
        }
      }
      notify?.('支线已收束，幕后底牌已翻开');
    } catch (err) {
      setError(err?.message || '收束支线失败。');
    } finally {
      sqInFlight.current = Math.max(0, sqInFlight.current - 1);
      sqMutationSeq.current += 1;
      setBusy(false);
    }
  };

  const toggleReveal = async lineId => {
    if (openReveals[lineId]) {
      setOpenReveals(prev => ({ ...prev, [lineId]: false }));
      return;
    }
    if (revealedMap[lineId]) {
      setOpenReveals(prev => ({ ...prev, [lineId]: true }));
      return;
    }
    if (!client?.revealSidequest || busy) return;
    setBusy(true);
    setError('');
    try {
      const res = await client.revealSidequest(lineId);
      setRevealedMap(prev => ({ ...prev, [lineId]: res }));
      setOpenReveals(prev => ({ ...prev, [lineId]: true }));
    } catch (err) {
      setError(err?.message || '翻开底牌失败。');
    } finally {
      setBusy(false);
    }
  };

  const sqBadgeCount = (sqState.standby ? 1 : 0) + sqState.active.length;

  return (
    <div className="world-oracle-bar">
      <div className="world-oracle-pills" role="toolbar" aria-label="世界外应与沙盒判定工具">
        <button
          type="button"
          className={`oracle-pill ${activeTab === 'omen' ? 'is-open' : ''}`}
          aria-expanded={activeTab === 'omen'}
          disabled={disabled}
          onClick={() => toggleTab('omen')}
        >
          <span>◇ 求外应</span>
        </button>
        <button
          type="button"
          className={`oracle-pill ${activeTab === 'emergence' ? 'is-open' : ''}`}
          aria-expanded={activeTab === 'emergence'}
          disabled={disabled}
          onClick={() => toggleTab('emergence')}
        >
          <span>◇ 涌现判定</span>
        </button>
        <button
          type="button"
          className={`oracle-pill ${activeTab === 'sidequest' ? 'is-open' : ''}`}
          aria-expanded={activeTab === 'sidequest'}
          disabled={disabled}
          onClick={() => toggleTab('sidequest')}
        >
          <span>◇ 支线暗匣</span>
          {sqBadgeCount > 0 && <em className="oracle-pill-badge">{sqState.standby ? '待进' : sqState.active.length}</em>}
        </button>
      </div>

      {activeTab && (
        <section className="world-oracle-drawer" aria-label="外应与支线工具面板">
          <header className="oracle-drawer-head">
            <strong>
              {activeTab === 'omen'
                ? '投出一念 · 求世界外应 / 氛围'
                : activeTab === 'emergence'
                  ? '沙盒涌现判定包（真随机硬锁）'
                  : '单盲支线暗匣（对玩家盖牌 · 对演员透底）'}
            </strong>
            <div className="oracle-head-controls">
              <select
                aria-label="外应与支线使用模型"
                className="oracle-model-select"
                value={selectedModel}
                disabled={busy}
                onChange={event => setSelectedModel(event.target.value)}
              >
                <option value="default">{defaultLabel}</option>
                {options.map(opt => (
                  <option key={opt.option_id} value={opt.option_id}>{opt.label}</option>
                ))}
              </select>
              <button type="button" className="text-button" onClick={() => setActiveTab(null)}>收起</button>
            </div>
          </header>

          {error && <p className="oracle-error" role="alert">{error}</p>}

          {activeTab === 'omen' && (
            <div className="oracle-panel-body">
              <div className="oracle-input-row">
                <input
                  type="text"
                  aria-label="向外应投出的一念"
                  value={omenIntent}
                  disabled={busy || disabled}
                  placeholder="例如：接下来的路上氛围如何 / 门后有没有异动……"
                  onChange={event => setOmenIntent(event.target.value)}
                  onKeyDown={event => {
                    if (event.key === 'Enter' && !event.nativeEvent?.isComposing && !event.isComposing) {
                      event.preventDefault();
                      void castOmen();
                    }
                  }}
                />
                <button
                  type="button"
                  className="button primary small"
                  disabled={busy || disabled || !omenIntent.trim()}
                  onClick={() => void castOmen()}
                >
                  {busy ? '感应中…' : '投出一念'}
                </button>
              </div>
              {omenResult && (
                <div className="oracle-result-card">
                  {omenResult.downgraded_note && <p className="oracle-note">{omenResult.downgraded_note}</p>}
                  <p className="oracle-omen-prose">{omenResult.omen}</p>
                  {omenResult.sign && <blockquote className="oracle-sign-quote">{omenResult.sign}</blockquote>}
                  <div className="oracle-result-foot">
                    {omenResult.import_receipt?.constraint_id && <span className="oracle-ok-tag">✓ 已作为环境征兆带入下一拍</span>}
                    <details className="oracle-fold-details">
                      <summary>🔮 符号抽取（点开核对）</summary>
                      <pre className="oracle-fold-raw">{omenResult.symbols_fold}</pre>
                    </details>
                  </div>
                </div>
              )}
            </div>
          )}

          {activeTab === 'emergence' && (
            <div className="oracle-panel-body">
              <div className="oracle-kind-tabs" role="group" aria-label="涌现判定类型">
                {EMERGENCE_KINDS.map(item => (
                  <button
                    type="button"
                    key={item.id}
                    className={`oracle-kind-btn ${emergenceKind === item.id ? 'is-active' : ''}`}
                    aria-pressed={emergenceKind === item.id}
                    disabled={busy}
                    title={item.hint}
                    onClick={() => setEmergenceKind(item.id)}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
              <div className="oracle-input-row">
                <input
                  type="text"
                  aria-label="涌现判定触发描述"
                  value={emergenceTrigger}
                  disabled={busy || disabled}
                  placeholder={
                    emergenceKind === '遭遇定性'
                      ? '例如：推开雾里的废屋木门 / 沿旧河床往北探查……'
                      : emergenceKind === '行动结算'
                        ? '例如：趁夜溜过哨卡 / 用铜镜照进水井……'
                        : '例如：桥头蹲着的灰袍陌生人 / 酒馆角落的哨兵……'
                  }
                  onChange={event => setEmergenceTrigger(event.target.value)}
                  onKeyDown={event => {
                    if (event.key === 'Enter' && !event.nativeEvent?.isComposing && !event.isComposing) {
                      event.preventDefault();
                      void castEmergence();
                    }
                  }}
                />
                <button
                  type="button"
                  className="button primary small"
                  disabled={busy || disabled || !emergenceTrigger.trim()}
                  onClick={() => void castEmergence()}
                >
                  {busy ? '锁定中…' : '抽取锁定包'}
                </button>
              </div>
              {emergenceResult && (
                <div className="oracle-result-card">
                  <div className="oracle-locked-badges">
                    {Object.entries(emergenceResult.locked || {})
                      .filter(([, val]) => val && val !== '—')
                      .map(([k, val]) => <span className="oracle-lock-chip" key={k}><strong>{k}</strong>：{val}</span>)}
                  </div>
                  <p className="oracle-omen-prose">{emergenceResult.content_fields?.what}</p>
                  {emergenceResult.content_fields?.hook && emergenceResult.content_fields.hook !== '—' && (
                    <p className="oracle-hook-line">张力钩子：{emergenceResult.content_fields.hook}</p>
                  )}
                  <div className="oracle-result-foot">
                    {emergenceResult.import_receipt?.constraint_id && <span className="oracle-ok-tag">✓ 已锁定至下一拍场景</span>}
                    <details className="oracle-fold-details">
                      <summary>🔮 符号抽取（点开核对）</summary>
                      <pre className="oracle-fold-raw">{emergenceResult.symbols_fold}</pre>
                    </details>
                  </div>
                </div>
              )}
            </div>
          )}

          {activeTab === 'sidequest' && (
            <div className="oracle-panel-body">
              <div className="oracle-sq-form">
                <div className="oracle-sq-inputs">
                  <input
                    type="text"
                    aria-label="支线锚点线索提示"
                    value={sqAnchor}
                    disabled={busy || disabled}
                    placeholder="锚点对象/地点提示（可留空自动抓当前局线索）"
                    onChange={event => setSqAnchor(event.target.value)}
                    onKeyDown={event => {
                      if (event.key === 'Enter' && !event.nativeEvent?.isComposing && !event.isComposing) {
                        event.preventDefault();
                        void generateSq();
                      }
                    }}
                  />
                  <input
                    type="text"
                    aria-label="支线眼前关切提示"
                    value={sqConcern}
                    disabled={busy || disabled}
                    placeholder="眼前关切或异常提示（可留空）"
                    onChange={event => setSqConcern(event.target.value)}
                    onKeyDown={event => {
                      if (event.key === 'Enter' && !event.nativeEvent?.isComposing && !event.isComposing) {
                        event.preventDefault();
                        void generateSq();
                      }
                    }}
                  />
                </div>
                <div className="oracle-sq-options">
                  <label className="oracle-scale-pick">
                    <span>规模</span>
                    <select value={sqScale} disabled={busy} onChange={event => setSqScale(event.target.value)}>
                      <option value="small">小型（2-3 场）</option>
                      <option value="medium">中型（5-6 场）</option>
                    </select>
                  </label>
                  <label className="oracle-checkbox">
                    <input type="checkbox" checked={sqUseSeed} disabled={busy} onChange={event => setSqUseSeed(event.target.checked)} />
                    <span>🎲 附带单次符号种子定调</span>
                  </label>
                  <button type="button" className="button primary small" disabled={busy || disabled} onClick={() => void generateSq()}>
                    {busy ? '筹备中…' : '后台生成暗卡'}
                  </button>
                </div>
              </div>

              {sqState.standby && (
                <article className="oracle-sq-card is-standby">
                  <div className="oracle-sq-card-head">
                    <strong>待用支线：{sqState.standby.title}</strong>
                    <span className="oracle-seal-pill">🔒 幕后底牌已盖住</span>
                  </div>
                  <p className="oracle-omen-prose">{sqState.standby.surface_summary || sqState.standby.entry_hook}</p>
                  {sqState.standby.anchor_ref && <small className="oracle-meta-line">锚点：{sqState.standby.anchor_ref} · 主线关联：{sqState.standby.relation_to_main}</small>}
                  <div className="oracle-sq-actions">
                    <button type="button" className="button primary small" disabled={busy} onClick={() => void confirmSq(sqState.standby.line_id)}>确认进入支线（同步底牌给演员防吃书）</button>
                    <button type="button" className="button ghost small" disabled={busy} onClick={() => void dismissSq(sqState.standby.line_id)}>暂不进入</button>
                  </div>
                </article>
              )}

              {sqState.active.map(row => (
                <article className="oracle-sq-card is-active" key={row.line_id}>
                  <div className="oracle-sq-card-head">
                    <strong>进行中：{row.title}</strong>
                    <span className="oracle-seal-pill">🔒 盖牌中 · 演员已同步真实因果</span>
                  </div>
                  <p className="oracle-omen-prose">{row.entry_hook}</p>
                  <div className="oracle-sq-resolve-row">
                    <input
                      type="text"
                      aria-label={`支线 ${row.title} 收束摘要`}
                      value={outcomeNotes[row.line_id] || ''}
                      disabled={busy}
                      placeholder="可选：记一句收束结局或处理结果……"
                      onChange={event => setOutcomeNotes(prev => ({ ...prev, [row.line_id]: event.target.value }))}
                      onKeyDown={event => {
                        if (event.key === 'Enter' && !event.nativeEvent?.isComposing && !event.isComposing) {
                          event.preventDefault();
                          void resolveSq(row.line_id);
                        }
                      }}
                    />
                    <button type="button" className="button small" disabled={busy} onClick={() => void resolveSq(row.line_id)}>收束并翻开底牌</button>
                  </div>
                </article>
              ))}

              {sqState.resolved.length > 0 && (
                <div className="oracle-sq-archive">
                  {sqState.resolved.map(row => {
                    const revealed = revealedMap[row.line_id];
                    const isOpen = Boolean(openReveals[row.line_id]);
                    const dossier = revealed?.truth_dossier;
                    return (
                      <article className="oracle-sq-card is-resolved" key={row.line_id}>
                        <div className="oracle-sq-card-head">
                          <strong>已收束：{row.title}</strong>
                          <button type="button" className="button ghost small" disabled={busy} onClick={() => void toggleReveal(row.line_id)}>
                            {isOpen ? '合上底牌' : '🔓 翻开幕后底牌'}
                          </button>
                        </div>
                        {row.outcome_summary && <small className="oracle-meta-line">结局摘要：{row.outcome_summary}</small>}
                        {isOpen && dossier && (
                          <div className="oracle-reveal-box">
                            <p><strong>核心张力：</strong>{dossier.theme_core || '—'}</p>
                            <p><strong>真实因果：</strong>{dossier.real_causality}</p>
                            {Array.isArray(dossier.npc_knowledge) && dossier.npc_knowledge.length > 0 && (
                              <div>
                                <strong>各人物知情边界：</strong>
                                <ul>
                                  {dossier.npc_knowledge.map((npc, idx) => (
                                    <li key={idx}>
                                      <strong>{npc.name}</strong>{npc.role ? `（${npc.role}）` : ''} — 所求：{npc.wants || '—'} · 隐瞒：{npc.hides || '—'}
                                    </li>
                                  ))}
                                </ul>
                              </div>
                            )}
                            {Array.isArray(dossier.evidence_triggers) && dossier.evidence_triggers.length > 0 && (
                              <div>
                                <strong>关键物证触发：</strong>
                                <ul>
                                  {dossier.evidence_triggers.map((evItem, idx) => (
                                    <li key={idx}>
                                      {evItem.clue}（位置：{evItem.location_or_object || '现场'} · 触发：{evItem.reach_condition || '主动查证'}）→ {evItem.reveals || '—'}
                                    </li>
                                  ))}
                                </ul>
                              </div>
                            )}
                            {dossier.conditional_outcomes && <p><strong>条件式收束空间：</strong>{dossier.conditional_outcomes}</p>}
                            {revealed?.divination_seed?.symbols_fold && (
                              <details className="oracle-fold-details">
                                <summary>🎲 初始符号种子</summary>
                                <pre className="oracle-fold-raw">{revealed.divination_seed.symbols_fold}</pre>
                              </details>
                            )}
                          </div>
                        )}
                      </article>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
export default WorldOracleBar;
