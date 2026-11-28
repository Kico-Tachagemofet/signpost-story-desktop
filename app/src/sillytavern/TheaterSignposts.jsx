import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';

const EMERGENCE_TABS = [
  { id: 'door', label: '门后何物', backendKind: '遭遇定性' },
  { id: 'odds', label: '偏门成败', backendKind: '行动结算' },
  { id: 'visitor', label: '来者敌友', backendKind: 'NPC初遇' },
];

function questIdOf(item) {
  return item?.quest_id || item?.line_id || item?.id || '';
}

function normalizeModelOverride(selectedId, options = []) {
  if (!selectedId || selectedId === 'default') return null;
  const matched = options.find(opt => opt?.option_id === selectedId);
  if (matched?.provider_id) {
    return { provider_id: String(matched.provider_id), model: matched.model ? String(matched.model) : null };
  }
  const sep = String(selectedId).indexOf('::');
  if (sep > 0) {
    const provider_id = selectedId.slice(0, sep).trim();
    const model = selectedId.slice(sep + 2).trim();
    return provider_id ? { provider_id, model: model || null } : null;
  }
  return null;
}

function normalizeSignposts(raw) {
  const src = raw && typeof raw === 'object' ? raw : {};
  const items = Array.isArray(src.items) ? src.items : [];
  const sq = src.sidequest && typeof src.sidequest === 'object' ? src.sidequest : {};
  const activeList = Array.isArray(sq.active)
    ? sq.active.filter(Boolean)
    : sq.active && typeof sq.active === 'object'
      ? [sq.active]
      : [];
  const resolvedList = Array.isArray(sq.resolved) ? sq.resolved.filter(Boolean) : [];
  const standby = sq.standby && typeof sq.standby === 'object' ? sq.standby : null;
  return {
    items,
    sidequest: {
      standby,
      active: activeList,
      resolved: resolvedList,
    },
  };
}

function extractTowerStatusLines(messages = []) {
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const text = String(messages[i]?.text || '');
    if (!text) continue;
    const modMatch = text.match(/<-([A-Z0-9_]+)->([\s\S]{1,420}?)(?:<-\/\1->|$)/i);
    if (modMatch) {
      const tag = modMatch[1].toUpperCase();
      const rawBody = modMatch[2]
        .split(/\r?\n/)
        .map(line => line.replace(/^[\s>*\-•]+/, '').trim())
        .filter(line => line && !line.startsWith('<') && line.length <= 72)
        .slice(0, 3);
      if (rawBody.length > 0) {
        return { head: `<-${tag}-> · 现场刻度`, lines: rawBody };
      }
    }
  }
  return null;
}

export function useTheaterSignposts({ view, state, controller, request }) {
  const scope = view?.scope || null;
  const scopeKey = scope?.theater_id && scope?.branch_id ? `${scope.theater_id}:${scope.branch_id}` : '';

  const [activeTray, setActiveTray] = useState(null);
  const [serverSignposts, setServerSignposts] = useState(null);
  const [modelChoices, setModelChoices] = useState(null);
  const [modelsConfigured, setModelsConfigured] = useState(true);
  const [selectedModel, setSelectedModel] = useState('default');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const [listenIntent, setListenIntent] = useState('');
  const [lastOmen, setLastOmen] = useState(null);

  const [drawTab, setDrawTab] = useState('door');
  const [drawTrigger, setDrawTrigger] = useState('');
  const [drawEdited, setDrawEdited] = useState(false);
  const [lastEmergence, setLastEmergence] = useState(null);
  const [showHexDetail, setShowHexDetail] = useState(false);

  const [anchorHint, setAnchorHint] = useState('');
  const [concernHint, setConcernHint] = useState('');
  const [threadScale, setThreadScale] = useState('small');
  const [useSymbolSeed, setUseSymbolSeed] = useState(true);

  const [resolvingId, setResolvingId] = useState('');
  const [outcomeNotes, setOutcomeNotes] = useState({});
  const [revealedDossiers, setRevealedDossiers] = useState({});

  const seqRef = useRef(0);

  useEffect(() => {
    seqRef.current += 1;
    setActiveTray(null);
    setServerSignposts(null);
    setError('');
    setBusy(false);
    setListenIntent('');
    setLastOmen(null);
    setDrawTrigger('');
    setDrawEdited(false);
    setLastEmergence(null);
    setShowHexDetail(false);
    setAnchorHint('');
    setConcernHint('');
    setResolvingId('');
  }, [scopeKey]);

  const refreshSignposts = useCallback(async () => {
    if (typeof request !== 'function' || !scope?.theater_id || !scope?.branch_id) return;
    const seq = ++seqRef.current;
    const qs = `?theater_id=${encodeURIComponent(scope.theater_id)}&branch_id=${encodeURIComponent(scope.branch_id)}`;
    const [stateRes, modelRes] = await Promise.all([
      Promise.resolve(request(`/sillytavern/signposts/state${qs}`)).catch(() => null),
      Promise.resolve(request(`/sillytavern/signposts/models${qs}`)).catch(() => null),
    ]);
    if (seq !== seqRef.current) return;
    if (stateRes?.signposts || stateRes?.items || stateRes?.sidequest) {
      setServerSignposts(normalizeSignposts(stateRes.signposts || stateRes));
    }
    const mChoices = modelRes?.model_choices || stateRes?.model_choices;
    if (mChoices) setModelChoices(mChoices);
    if (typeof modelRes?.configured === 'boolean') setModelsConfigured(modelRes.configured);
  }, [request, scope?.theater_id, scope?.branch_id]);

  useEffect(() => {
    if (view?.signposts) {
      setServerSignposts(normalizeSignposts(view.signposts));
    }
  }, [view?.signposts, view?.revision]);

  useEffect(() => {
    if (!scopeKey || typeof request !== 'function') return;
    void refreshSignposts();
  }, [scopeKey, view?.revision, refreshSignposts, request]);

  const openTray = useCallback(tab => {
    setError('');
    setActiveTray(prev => {
      const next = prev === tab ? null : tab;
      if (next === 'draw' && !drawEdited) {
        const draftText = String(state?.draft || '').trim();
        if (draftText) setDrawTrigger(draftText);
      }
      if (next) void refreshSignposts();
      return next;
    });
  }, [drawEdited, state?.draft, refreshSignposts]);

  const closeTray = useCallback(() => {
    setActiveTray(null);
    setError('');
  }, []);

  useEffect(() => {
    if (activeTray === 'draw' && !drawEdited) {
      setDrawTrigger(String(state?.draft || ''));
    }
  }, [activeTray, drawEdited, state?.draft]);

  const effective = useMemo(
    () => serverSignposts || normalizeSignposts(view?.signposts),
    [serverSignposts, view?.signposts],
  );

  const visibleItems = useMemo(
    () => effective.items.filter(item => item && !item.consumed),
    [effective.items],
  );
  const standbyThread = effective.sidequest.standby;
  const activeThreads = effective.sidequest.active;
  const resolvedThreads = effective.sidequest.resolved;

  const counts = useMemo(() => {
    const omen = visibleItems.filter(item => item.kind === 'omen').length;
    const emergence = visibleItems.filter(item => item.kind === 'emergence').length;
    const companion = visibleItems.filter(item => item.kind === 'companion').length;
    const thread = activeThreads.length;
    return {
      omen,
      emergence,
      companion,
      thread,
      total: visibleItems.length + activeThreads.length,
    };
  }, [visibleItems, activeThreads]);

  const modelOptions = Array.isArray(modelChoices?.options) ? modelChoices.options : [];
  const defaultModelLabel = !modelsConfigured && modelOptions.length === 0
    ? '未配置模型'
    : modelChoices?.default?.label
      ? `默认 · ${modelChoices.default.label}`
      : '默认路标模型';
  const currentOverride = normalizeModelOverride(selectedModel, modelOptions);

  const applyReturnedSignposts = useCallback(res => {
    if (res?.signposts) {
      setServerSignposts(normalizeSignposts(res.signposts));
    } else if (res?.items || res?.sidequest) {
      setServerSignposts(normalizeSignposts(res));
    } else {
      void refreshSignposts();
    }
    if (typeof controller?.refresh === 'function') {
      void Promise.resolve(controller.refresh()).catch(() => {});
    }
  }, [controller, refreshSignposts]);

  const castOmen = async () => {
    if (busy || typeof request !== 'function' || !scope?.theater_id) return;
    setBusy(true);
    setError('');
    try {
      const res = await request('/sillytavern/signposts/omen', {
        theater_id: scope.theater_id,
        branch_id: scope.branch_id,
        scope,
        intent: listenIntent.trim(),
        auto_import: true,
        ...(currentOverride ? { model_override: currentOverride } : {}),
      });
      setLastOmen(res?.item || res);
      setListenIntent('');
      applyReturnedSignposts(res);
    } catch (err) {
      setError(err?.message || '起象听风暂未完成，请检查模型连接后重试。');
    } finally {
      setBusy(false);
    }
  };

  const castEmergence = async () => {
    if (busy || typeof request !== 'function' || !scope?.theater_id) return;
    const tabMeta = EMERGENCE_TABS.find(item => item.id === drawTab) || EMERGENCE_TABS[0];
    const triggerText = (drawTrigger || state?.draft || '').trim() || tabMeta.label;
    setBusy(true);
    setError('');
    try {
      const res = await request('/sillytavern/signposts/emergence', {
        theater_id: scope.theater_id,
        branch_id: scope.branch_id,
        scope,
        kind: tabMeta.backendKind,
        label: tabMeta.label,
        trigger: triggerText,
        auto_import: true,
        ...(currentOverride ? { model_override: currentOverride } : {}),
      });
      setLastEmergence(res?.item || res);
      setShowHexDetail(false);
      applyReturnedSignposts(res);
    } catch (err) {
      setError(err?.message || '剧本外抽签暂未完成，请稍后重试。');
    } finally {
      setBusy(false);
    }
  };

  const continueWithEmergence = async () => {
    if (!controller) return;
    const tabMeta = EMERGENCE_TABS.find(item => item.id === drawTab) || EMERGENCE_TABS[0];
    const currentDraft = String(state?.draft || '').trim();
    const fallbackDraft = drawTrigger.trim() || lastEmergence?.trigger || `${tabMeta.label}：按桌前抽签结果继续推进。`;
    const nextDraft = currentDraft || fallbackDraft;
    if (!currentDraft && typeof controller.setDraft === 'function') {
      controller.setDraft(nextDraft, false);
    }
    setActiveTray(null);
    if (typeof controller.submit === 'function') {
      await controller.submit(false);
    } else if (typeof controller.write === 'function') {
      await controller.write('continue', { text: nextDraft });
    }
  };

  const generateSidequest = async () => {
    if (busy || typeof request !== 'function' || !scope?.theater_id) return;
    setBusy(true);
    setError('');
    try {
      const res = await request('/sillytavern/signposts/sidequest/generate', {
        theater_id: scope.theater_id,
        branch_id: scope.branch_id,
        scope,
        anchor_hint: anchorHint.trim(),
        concern_hint: concernHint.trim(),
        scale: threadScale,
        use_symbol_seed: useSymbolSeed,
        ...(currentOverride ? { model_override: currentOverride } : {}),
      });
      applyReturnedSignposts(res);
    } catch (err) {
      setError(err?.message || '生成暗线候选暂未完成，请稍后重试。');
    } finally {
      setBusy(false);
    }
  };

  const confirmSidequest = async () => {
    const qid = questIdOf(standbyThread);
    if (!qid || busy || typeof request !== 'function' || !scope?.theater_id) return;
    setBusy(true);
    setError('');
    try {
      const res = await request('/sillytavern/signposts/sidequest/confirm', {
        theater_id: scope.theater_id,
        branch_id: scope.branch_id,
        scope,
        quest_id: qid,
        line_id: qid,
      });
      applyReturnedSignposts(res);
      setActiveTray(null);
    } catch (err) {
      setError(err?.message || '埋入本卷失败，请稍后重试。');
    } finally {
      setBusy(false);
    }
  };

  const rerollSidequest = async () => {
    if (busy || typeof request !== 'function' || !scope?.theater_id) return;
    const qid = questIdOf(standbyThread);
    setBusy(true);
    setError('');
    try {
      if (qid) {
        await Promise.resolve(request('/sillytavern/signposts/sidequest/dismiss', {
          theater_id: scope.theater_id,
          branch_id: scope.branch_id,
          scope,
          quest_id: qid,
          line_id: qid,
        })).catch(() => null);
      }
      const res = await request('/sillytavern/signposts/sidequest/generate', {
        theater_id: scope.theater_id,
        branch_id: scope.branch_id,
        scope,
        anchor_hint: anchorHint.trim(),
        concern_hint: concernHint.trim(),
        scale: threadScale,
        use_symbol_seed: useSymbolSeed,
        ...(currentOverride ? { model_override: currentOverride } : {}),
      });
      applyReturnedSignposts(res);
    } catch (err) {
      setError(err?.message || '换一条暗线候选失败，请稍后重试。');
    } finally {
      setBusy(false);
    }
  };

  const togglePin = async item => {
    const itemId = item?.id || item?.item_id;
    if (!itemId || busy || typeof request !== 'function' || !scope?.theater_id) return;
    setBusy(true);
    setError('');
    try {
      const res = await request('/sillytavern/signposts/item/pin', {
        theater_id: scope.theater_id,
        branch_id: scope.branch_id,
        scope,
        item_id: itemId,
        id: itemId,
        pinned: !item.pinned,
      });
      applyReturnedSignposts(res);
    } catch (err) {
      setError(err?.message || '更新钉住状态未完成。');
    } finally {
      setBusy(false);
    }
  };

  const removeItem = async item => {
    const itemId = item?.id || item?.item_id;
    if (!itemId || busy || typeof request !== 'function' || !scope?.theater_id) return;
    setBusy(true);
    setError('');
    try {
      const res = await request('/sillytavern/signposts/item/remove', {
        theater_id: scope.theater_id,
        branch_id: scope.branch_id,
        scope,
        item_id: itemId,
        id: itemId,
      });
      applyReturnedSignposts(res);
    } catch (err) {
      setError(err?.message || '撤下路标未完成。');
    } finally {
      setBusy(false);
    }
  };

  const resolveAndRevealThread = async threadItem => {
    const qid = questIdOf(threadItem);
    if (!qid || busy || typeof request !== 'function' || !scope?.theater_id) return;
    setBusy(true);
    setError('');
    try {
      const summary = String(outcomeNotes[qid] || '').trim();
      const res = await request('/sillytavern/signposts/sidequest/resolve', {
        theater_id: scope.theater_id,
        branch_id: scope.branch_id,
        scope,
        quest_id: qid,
        line_id: qid,
        resolution_kind: 'completed',
        outcome_summary: summary,
        reveal: true,
      });
      let dossier = res?.truth_dossier || res?.quest?.truth_dossier || null;
      if (!dossier) {
        const rev = await Promise.resolve(request('/sillytavern/signposts/sidequest/reveal', {
          theater_id: scope.theater_id,
          branch_id: scope.branch_id,
          scope,
          quest_id: qid,
          line_id: qid,
        })).catch(() => null);
        dossier = rev?.truth_dossier || rev?.quest?.truth_dossier || null;
        if (rev?.signposts) applyReturnedSignposts(rev);
        else applyReturnedSignposts(res);
      } else {
        applyReturnedSignposts(res);
      }
      if (dossier) {
        setRevealedDossiers(prev => ({ ...prev, [qid]: dossier }));
      }
      setResolvingId('');
    } catch (err) {
      setError(err?.message || '结案翻牌暂未完成，请稍后重试。');
    } finally {
      setBusy(false);
    }
  };

  const revealResolvedThread = async threadItem => {
    const qid = questIdOf(threadItem);
    if (!qid || busy || typeof request !== 'function' || !scope?.theater_id) return;
    setBusy(true);
    setError('');
    try {
      const rev = await request('/sillytavern/signposts/sidequest/reveal', {
        theater_id: scope.theater_id,
        branch_id: scope.branch_id,
        scope,
        quest_id: qid,
        line_id: qid,
      });
      const dossier = rev?.truth_dossier || rev?.quest?.truth_dossier || null;
      if (dossier) {
        setRevealedDossiers(prev => ({ ...prev, [qid]: dossier }));
      }
      applyReturnedSignposts(rev);
    } catch (err) {
      setError(err?.message || '翻看底牌暂未完成。');
    } finally {
      setBusy(false);
    }
  };

  return {
    hasApi: typeof request === 'function' && Boolean(scope?.theater_id),
    activeTray,
    openTray,
    closeTray,
    busy,
    error,
    setError,
    counts,
    visibleItems,
    standbyThread,
    activeThreads,
    resolvedThreads,
    modelOptions,
    modelsConfigured,
    defaultModelLabel,
    selectedModel,
    setSelectedModel,
    listenIntent,
    setListenIntent,
    lastOmen,
    castOmen,
    drawTab,
    setDrawTab,
    drawTrigger,
    setDrawTrigger: value => { setDrawEdited(true); setDrawTrigger(value); },
    lastEmergence,
    showHexDetail,
    setShowHexDetail,
    castEmergence,
    continueWithEmergence,
    anchorHint,
    setAnchorHint,
    concernHint,
    setConcernHint,
    threadScale,
    setThreadScale,
    useSymbolSeed,
    setUseSymbolSeed,
    generateSidequest,
    confirmSidequest,
    rerollSidequest,
    togglePin,
    removeItem,
    resolvingId,
    setResolvingId,
    outcomeNotes,
    setOutcomeNotes,
    revealedDossiers,
    resolveAndRevealThread,
    revealResolvedThread,
    refreshSignposts,
  };
}

export function TheaterEmptyEpigraph({ view, onOpenDrawer, onImport }) {
  return (
    <div className="st-empty st-empty-epigraph">
      <div className="st-epigraph-maxim" aria-label="空卷四行指路铭">
        <p>一页尚白，墨线未定。</p>
        <p>可择旧卷接续前尘，或于下方直接落笔开篇；</p>
        <p>若欲先探四下动静，可启底栏「听风声 · 抽签 · 埋暗线」，</p>
        <p>亦可在右侧唤出「同伴的回应」，听祂此际留话。</p>
      </div>
      <h2>还没有正文</h2>
      <p>{view?.selection ? '设置已经沿用；这里还没有正文，可以直接在下面写第一段。' : '选好聊天范围后，这里会显示原来的消息；也可以直接在下面写第一段。'}</p>
      <div className="st-actions">
        {!view?.selection && <button type="button" className="button" onClick={() => onOpenDrawer?.('adopt')}>去选接续范围</button>}
        {onImport && <button type="button" className="text-button" onClick={onImport}>导入聊天记录</button>}
      </div>
    </div>
  );
}

function renderTruthDossier(dossier, outcomeSummary = '') {
  if (!dossier || typeof dossier !== 'object') return null;
  const npcText = typeof dossier.npc_knowledge === 'string'
    ? dossier.npc_knowledge.trim()
    : Array.isArray(dossier.npc_knowledge)
      ? dossier.npc_knowledge
        .map(npc => {
          if (!npc) return '';
          if (typeof npc === 'string') return npc.trim();
          if (typeof npc !== 'object') return '';
          const head = [npc.name, npc.role].map(s => String(s || '').trim()).filter(Boolean);
          const headLabel = head.length === 2 ? `${head[0]}（${head[1]}）` : (head[0] || '');
          const details = [
            npc.wants ? `所求：${npc.wants}` : '',
            npc.knows ? `知情：${npc.knows}` : '',
            npc.hides ? `隐瞒：${npc.hides}` : '',
            npc.surface_posture ? `表面：${npc.surface_posture}` : '',
          ].filter(Boolean).join('；');
          return headLabel && details ? `${headLabel} — ${details}` : (headLabel || details);
        })
        .filter(Boolean)
        .join(' ｜ ')
      : '';
  const triggers = typeof dossier.evidence_triggers === 'string'
    ? (dossier.evidence_triggers.trim() ? [dossier.evidence_triggers.trim()] : [])
    : Array.isArray(dossier.evidence_triggers)
      ? dossier.evidence_triggers
        .map(ev => {
          if (!ev) return '';
          if (typeof ev === 'string') return ev.trim();
          if (typeof ev !== 'object') return '';
          return [
            ev.clue,
            ev.location_or_object ? `位于${ev.location_or_object}` : '',
            ev.reach_condition ? `条件：${ev.reach_condition}` : '',
            ev.reveals ? `揭示：${ev.reveals}` : '',
          ].map(s => String(s || '').trim()).filter(Boolean).join(' · ');
        })
        .filter(Boolean)
      : [];
  const outcomes = typeof dossier.conditional_outcomes === 'string'
    ? (dossier.conditional_outcomes.trim() ? [dossier.conditional_outcomes.trim()] : [])
    : Array.isArray(dossier.conditional_outcomes)
      ? dossier.conditional_outcomes.map(item => String(item || '').trim()).filter(Boolean)
      : [];
  return (
    <div className="sp-dossier-box" aria-label="已翻开的幕后底牌">
      {outcomeSummary && <p className="sp-dossier-line"><strong>结案摘要：</strong>{outcomeSummary}</p>}
      {dossier.theme_core && <p className="sp-dossier-line"><strong>真相核心：</strong>{dossier.theme_core}</p>}
      {dossier.real_causality && <p className="sp-dossier-line"><strong>幕后因果：</strong>{dossier.real_causality}</p>}
      {npcText && <p className="sp-dossier-line"><strong>知情边界：</strong>{npcText}</p>}
      {triggers.length > 0 && (
        <p className="sp-dossier-line"><strong>证据钩子：</strong>{triggers.join('；')}</p>
      )}
      {outcomes.length > 0 && (
        <p className="sp-dossier-line"><strong>走向分支：</strong>{outcomes.join('；')}</p>
      )}
      {dossier.completion_criteria && <p className="sp-dossier-line"><strong>收束判据：</strong>{dossier.completion_criteria}</p>}
    </div>
  );
}

function formatLockedSummary(locked) {
  if (!locked) return '';
  if (typeof locked === 'string') return locked.trim();
  if (typeof locked === 'object') {
    const verdicts = [locked['类型'], locked['结算'], locked['态度']]
      .map(val => String(val || '').trim())
      .filter(val => val && val !== '—');
    const tone = String(locked['基调'] || '').trim();
    if (verdicts.length && tone && tone !== '—') return `【${verdicts.join(' · ')}】${tone}`;
    if (verdicts.length) return `【${verdicts.join(' · ')}】`;
    if (tone && tone !== '—') return tone;
  }
  return '';
}

export function TheaterSignpostsLedger({ view, signpostsCtrl }) {
  if (!view || !signpostsCtrl) return null;
  const {
    counts,
    visibleItems,
    activeThreads,
    resolvedThreads,
    busy,
    togglePin,
    removeItem,
    resolvingId,
    setResolvingId,
    outcomeNotes,
    setOutcomeNotes,
    revealedDossiers,
    resolveAndRevealThread,
    revealResolvedThread,
    openTray,
  } = signpostsCtrl;

  const towerBlock = extractTowerStatusLines(view.messages || []);
  const totalLabel = String(counts.total || 0).padStart(2, '0');

  return (
    <aside className="a-marginalia-col" id="marginalia-col" aria-label="观测台刻度与桌前路标账册">
      <div className="a-marg-witness">MERIDIAN FOLIO · IV · #{String(view.message_total || 0).padStart(3, '0')}</div>

      {towerBlock && (
        <section className="a-tower-mod" aria-label="观测台状态栏">
          <div className="a-tower-mod-head">{towerBlock.head}</div>
          <ul className="a-tower-mod-list">
            {towerBlock.lines.map((line, idx) => <li key={idx}>{line}</li>)}
          </ul>
        </section>
      )}

      <section className="a-signposts-ledger" aria-label="SIGNPOSTS 桌前路标">
        <header className="sp-ledger-head">
          <span className="sp-ledger-title">SIGNPOSTS · 桌前路标</span>
          <span className="sp-ledger-meta">{totalLabel} 在案 · 随本分支</span>
        </header>

        <div className="sp-ledger-list">
          {visibleItems.map(item => {
            const itemId = item.id || item.item_id;
            const kind = item.kind || 'omen';
            const kindLabel = kind === 'emergence'
              ? `抽签 · ${item.label || item.kind_label || '剧本外'}`
              : kind === 'companion'
                ? '同伴'
                : '风声';
            const stateSuffix = item.pinned ? '已钉常驻' : '本拍待消';
            const prose = item.summary || item.omen || item.prose || item.prompt_wants || '';
            const headStrong = formatLockedSummary(item.locked) || item.title || '';
            return (
              <article
                key={itemId}
                className={`sp-item${item.pinned ? ' is-pinned' : ''}`}
                data-sp-kind={kind === 'emergence' ? 'draw' : kind === 'companion' ? 'companion' : 'wind'}
              >
                <div className="sp-item-top">
                  <span className="sp-kind-tag">
                    {kindLabel} · {item.pinned && <span className="sp-pin-mark" aria-hidden="true" />}
                    {kind === 'emergence' && !item.pinned ? '已锁定' : stateSuffix}
                  </span>
                  <span className="sp-item-actions">
                    <button type="button" className="sp-inline-latch" disabled={busy} onClick={() => void togglePin(item)}>
                      {item.pinned ? '取消钉住' : '钉住'}
                    </button>
                    <span className="sp-dot">·</span>
                    <button type="button" className="sp-inline-latch" disabled={busy} onClick={() => void removeItem(item)}>
                      撤 ×
                    </button>
                  </span>
                </div>
                <p className={`sp-item-body${kind !== 'emergence' ? ' sp-italic' : ''}`}>
                  {headStrong ? <><strong>{headStrong}</strong>{prose ? ` — ${prose}` : ''}</> : (prose || '已挂在桌前备忘。')}
                  {item.hook ? <em>{` 钩子：${item.hook}`}</em> : null}
                </p>
              </article>
            );
          })}

          {activeThreads.map(threadItem => {
            const qid = questIdOf(threadItem);
            const scaleText = threadItem.scale === 'medium' ? '5–6 场' : '2–3 场';
            const isResolving = resolvingId === qid;
            return (
              <article key={qid} className="sp-item is-sealed" data-sp-kind="thread">
                <div className="sp-item-top">
                  <span className="sp-kind-tag">
                    暗线 · <span className="sp-clasp-mark" aria-hidden="true" />盖牌进行中（{scaleText}）
                  </span>
                </div>
                <p className="sp-item-body">
                  <strong>《{threadItem.title || '未命名暗线'}》</strong>
                  {threadItem.surface_summary ? ` — 表面线索：${threadItem.surface_summary}` : ''}
                  {threadItem.entry_hook ? `（切口：${threadItem.entry_hook}）` : ''}
                  <em className="sp-sealed-note">(幕后真实因果已同步演员 · 向你盖牌保密)</em>
                </p>
                {isResolving ? (
                  <div className="sp-resolve-inline">
                    <label className="linear-input-ruler">
                      <span className="ruler-k">结案备注 ｜</span>
                      <input
                        type="text"
                        value={outcomeNotes[qid] || ''}
                        placeholder="可选：写一句如何收束，留空亦可直接翻牌"
                        aria-label="暗线结案收束摘要"
                        onChange={event => setOutcomeNotes(prev => ({ ...prev, [qid]: event.target.value }))}
                      />
                    </label>
                    <div className="sp-resolve-actions">
                      <button type="button" className="stone-clasp-sm is-strong" disabled={busy} onClick={() => void resolveAndRevealThread(threadItem)}>
                        {busy ? '翻牌中…' : '［确认结案翻牌 ▸］'}
                      </button>
                      <button type="button" className="sp-inline-latch" disabled={busy} onClick={() => setResolvingId('')}>取消</button>
                    </div>
                  </div>
                ) : (
                  <div className="sp-item-foot">
                    <button type="button" className="stone-clasp-sm" disabled={busy} onClick={() => setResolvingId(qid)}>
                      ［结案翻牌 ▸］
                    </button>
                  </div>
                )}
              </article>
            );
          })}

          {resolvedThreads.slice(-2).reverse().map(doneItem => {
            const qid = questIdOf(doneItem);
            const dossier = doneItem.truth_dossier || revealedDossiers[qid] || null;
            return (
              <article key={`done-${qid}`} className="sp-item is-unveiled" data-sp-kind="thread">
                <div className="sp-item-top">
                  <span className="sp-kind-tag">暗线 · 已结案翻牌</span>
                </div>
                <p className="sp-item-body">
                  <strong>《{doneItem.title || '已结案暗线'}》</strong>
                </p>
                {dossier ? (
                  renderTruthDossier(dossier, doneItem.outcome_summary)
                ) : (
                  <div className="sp-item-foot">
                    <button type="button" className="stone-clasp-sm" disabled={busy} onClick={() => void revealResolvedThread(doneItem)}>
                      ［翻看幕后底牌 ▸］
                    </button>
                  </div>
                )}
              </article>
            );
          })}

          {visibleItems.length === 0 && activeThreads.length === 0 && resolvedThreads.length === 0 && (
            <div className="sp-empty-hint">
              <p className="sp-italic">桌前暂无在案路标。可点下方三枚路标栓，或由右侧「同伴的回应」挂入本分支。</p>
              <div className="sp-empty-shortcuts">
                <button type="button" className="sp-inline-latch" onClick={() => openTray('listen')}>听风声</button>
                <span className="sp-dot">·</span>
                <button type="button" className="sp-inline-latch" onClick={() => openTray('draw')}>剧本外抽签</button>
                <span className="sp-dot">·</span>
                <button type="button" className="sp-inline-latch" onClick={() => openTray('thread')}>埋暗线</button>
              </div>
            </div>
          )}
        </div>
      </section>
    </aside>
  );
}

export function TheaterSignpostDockBar({ signpostsCtrl }) {
  const activeTray = signpostsCtrl?.activeTray || null;
  const counts = signpostsCtrl?.counts || { omen: 0, emergence: 0, thread: 0 };
  const openTray = signpostsCtrl?.openTray || (() => {});

  return (
    <div className="a-signpost-latches" role="group" aria-label="落笔座副基线路标器">
      <button
        type="button"
        className={`sp-dock-latch${activeTray === 'listen' ? ' is-active' : ''}`}
        aria-expanded={activeTray === 'listen'}
        aria-controls="signpost-tray"
        onClick={() => openTray('listen')}
      >
        <span className="latch-rhomb" aria-hidden="true">◇</span>
        <span>听风声</span>
        {counts.omen > 0 && <span className="sp-latch-num"> · {String(counts.omen).padStart(2, '0')}</span>}
      </button>
      <span className="sp-latch-sep" aria-hidden="true">│</span>
      <button
        type="button"
        className={`sp-dock-latch${activeTray === 'draw' ? ' is-active' : ''}`}
        aria-expanded={activeTray === 'draw'}
        aria-controls="signpost-tray"
        onClick={() => openTray('draw')}
      >
        <span className="latch-rhomb" aria-hidden="true">◇</span>
        <span>剧本外抽签</span>
        {counts.emergence > 0 && <span className="sp-latch-num"> · {String(counts.emergence).padStart(2, '0')}</span>}
      </button>
      <span className="sp-latch-sep" aria-hidden="true">│</span>
      <button
        type="button"
        className={`sp-dock-latch${activeTray === 'thread' ? ' is-active' : ''}`}
        aria-expanded={activeTray === 'thread'}
        aria-controls="signpost-tray"
        onClick={() => openTray('thread')}
      >
        <span className="latch-rhomb" aria-hidden="true">◇</span>
        <span>埋暗线</span>
        {counts.thread > 0 && <span className="sp-latch-num"> · {String(counts.thread).padStart(2, '0')}</span>}
      </button>
    </div>
  );
}

export function TheaterSignpostTray({ signpostsCtrl, onOpenSettings }) {
  if (!signpostsCtrl) return null;
  const {
    activeTray,
    openTray,
    closeTray,
    busy,
    error,
    visibleItems,
    standbyThread,
    modelOptions,
    modelsConfigured,
    defaultModelLabel,
    selectedModel,
    setSelectedModel,
    listenIntent,
    setListenIntent,
    lastOmen,
    castOmen,
    drawTab,
    setDrawTab,
    drawTrigger,
    setDrawTrigger,
    lastEmergence,
    showHexDetail,
    setShowHexDetail,
    castEmergence,
    continueWithEmergence,
    anchorHint,
    setAnchorHint,
    concernHint,
    setConcernHint,
    threadScale,
    setThreadScale,
    useSymbolSeed,
    setUseSymbolSeed,
    generateSidequest,
    confirmSidequest,
    rerollSidequest,
  } = signpostsCtrl;

  const latestOmenReceipt = lastOmen || visibleItems.findLast(item => item.kind === 'omen') || null;
  const latestDrawReceipt = lastEmergence || visibleItems.findLast(item => item.kind === 'emergence') || null;

  return (
    <section
      className={`signpost-tray${activeTray ? ' is-open' : ''}`}
      id="signpost-tray"
      aria-label="双桌路标薄铜版刻度匣"
      hidden={!activeTray}
    >
      <div className="st-tray-hatch-skirt" aria-hidden="true" />
      <svg className="st-tray-corners" viewBox="0 0 800 184" preserveAspectRatio="none" fill="none" aria-hidden="true">
        <path d="M4 18 V4 H18 M7 14 V7 H14" stroke="var(--axis-ink)" strokeWidth="1.1" vectorEffect="non-scaling-stroke" />
        <path d="M782 4 H796 V18 M786 7 H793 V14" stroke="var(--axis-ink)" strokeWidth="1.1" vectorEffect="non-scaling-stroke" />
      </svg>

      <header className="st-tray-head">
        <div className="vernier-scale st-tray-tabs" role="tablist" aria-label="路标刻度匣模式切换">
          <button
            type="button"
            role="tab"
            aria-selected={activeTray === 'listen'}
            className={`v-node${activeTray === 'listen' ? ' is-active' : ''}`}
            onClick={() => openTray('listen')}
          >
            {activeTray === 'listen' && <span className="vernier-pin" aria-hidden="true" />}听风声
          </button>
          <span className="v-rail" aria-hidden="true" />
          <button
            type="button"
            role="tab"
            aria-selected={activeTray === 'draw'}
            className={`v-node${activeTray === 'draw' ? ' is-active' : ''}`}
            onClick={() => openTray('draw')}
          >
            {activeTray === 'draw' && <span className="vernier-pin" aria-hidden="true" />}剧本外抽签
          </button>
          <span className="v-rail" aria-hidden="true" />
          <button
            type="button"
            role="tab"
            aria-selected={activeTray === 'thread'}
            className={`v-node${activeTray === 'thread' ? ' is-active' : ''}`}
            onClick={() => openTray('thread')}
          >
            {activeTray === 'thread' && <span className="vernier-pin" aria-hidden="true" />}埋暗线
          </button>
        </div>

        <div className="st-tray-meta">
          <label className="st-tray-model-label">
            <span className="sr-only">选择路标推演模型</span>
            <select
              className="st-tray-model-select"
              aria-label="路标推演模型"
              value={selectedModel}
              disabled={busy}
              onChange={event => setSelectedModel(event.target.value)}
            >
              <option value="default">{defaultModelLabel}</option>
              {modelOptions.map(opt => (
                <option key={opt.option_id} value={opt.option_id}>{opt.label}</option>
              ))}
            </select>
          </label>
          {!modelsConfigured && onOpenSettings && (
            <button type="button" className="sp-inline-latch" onClick={() => onOpenSettings()}>去连模型</button>
          )}
          <span className="st-tray-sep" aria-hidden="true">│</span>
          <button type="button" className="st-tray-close" onClick={closeTray}>收起 ▾</button>
        </div>
      </header>

      {error && <p className="st-tray-error" role="alert">{error}</p>}

      {activeTray === 'listen' && (
        <div className="st-tray-pane" data-pane="listen">
          <p className="st-tray-epigraph">「给眼前留一道门缝：起一组象，看看周围有什么异动（不直接推进正文）」</p>
          <div className="st-tray-row">
            <label className="linear-input-ruler st-flex-1">
              <span className="ruler-k">听风焦点 ｜</span>
              <input
                type="text"
                value={listenIntent}
                disabled={busy}
                placeholder="写下想留意的方位或动静；留空则随全场起象…"
                aria-label="听风声关注方位"
                onChange={event => setListenIntent(event.target.value)}
                onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); void castOmen(); } }}
              />
              <span className="ruler-meta">留空则随全场起象</span>
            </label>
          </div>

          {latestOmenReceipt && (
            <div className="st-tray-receipt">
              <div className="st-receipt-head">
                <span>
                  <strong>最近风声回执</strong>
                  {(latestOmenReceipt.sign || latestOmenReceipt.title) ? ` · ${latestOmenReceipt.sign || latestOmenReceipt.title}` : ''}
                </span>
                <span className="st-receipt-code">[{latestOmenReceipt.pinned ? '已钉住常驻' : '本拍待消 · 可钉住常驻'}]</span>
              </div>
              <p className="st-receipt-body sp-italic">
                「{latestOmenReceipt.summary || latestOmenReceipt.omen || latestOmenReceipt.prose || ''}」
              </p>
            </div>
          )}

          <div className="st-tray-foot">
            <span className="st-foot-hint">落成风声将写入右栏「SIGNPOSTS · 本拍待消」，不改写当前正文分支</span>
            <div className="st-clasp-group">
              <button type="button" className="stone-clasp-btn is-strong" disabled={busy} onClick={() => void castOmen()}>
                {busy ? '起象听风中…' : '［ 起象听风 ］'}
              </button>
            </div>
          </div>
        </div>
      )}

      {activeTray === 'draw' && (
        <div className="st-tray-pane" data-pane="draw">
          <p className="st-tray-epigraph">「剧本没写到的野路子：先用真随机锁死走向，再交演员落笔」</p>
          <div className="st-tray-row st-draw-controls">
            <div className="vernier-scale" role="group" aria-label="抽签类目游标尺">
              {EMERGENCE_TABS.map((tab, idx) => (
                <React.Fragment key={tab.id}>
                  {idx > 0 && <span className="v-rail" aria-hidden="true" />}
                  <button
                    type="button"
                    className={`v-node${drawTab === tab.id ? ' is-active' : ''}`}
                    aria-pressed={drawTab === tab.id}
                    onClick={() => setDrawTab(tab.id)}
                  >
                    {drawTab === tab.id && <span className="vernier-pin" aria-hidden="true" />}
                    {tab.label}
                  </button>
                </React.Fragment>
              ))}
            </div>
            <label className="linear-input-ruler st-flex-1">
              <span className="ruler-k">草稿联动 ｜</span>
              <input
                type="text"
                value={drawTrigger}
                disabled={busy}
                placeholder="自动带入当前草稿，也可直接写下要检定的行动…"
                aria-label="自动联动草稿底线槽"
                onChange={event => setDrawTrigger(event.target.value)}
                onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); void castEmergence(); } }}
              />
            </label>
          </div>

          {latestDrawReceipt && (
            <div className="st-tray-receipt">
              <div className="st-receipt-head">
                <span><strong>走向锁定：{formatLockedSummary(latestDrawReceipt.locked) || latestDrawReceipt.title || '真随机已定'}</strong></span>
                {latestDrawReceipt.symbols_fold && (
                  <button type="button" className="st-hex-toggle" onClick={() => setShowHexDetail(v => !v)}>
                    {showHexDetail ? '▾ 收起符号记录' : '▸ 查看所起符号记录'}
                  </button>
                )}
              </div>
              <p className="st-receipt-body">
                {latestDrawReceipt.summary || latestDrawReceipt.prose || ''}
                {latestDrawReceipt.hook ? <em>{` 张力钩子：${latestDrawReceipt.hook}`}</em> : null}
              </p>
              {showHexDetail && latestDrawReceipt.symbols_fold && (
                <p className="st-receipt-fold">{latestDrawReceipt.symbols_fold}</p>
              )}
            </div>
          )}

          <div className="st-tray-foot">
            <span className="st-foot-hint">
              {latestDrawReceipt ? '真随机结果已锁定：可仅挂右栏备忘，或携此结果交演员直接续写' : '先抽取一组真随机结果锁定走向，再决定仅挂桌或立即续写'}
            </span>
            <div className="st-clasp-group">
              <button type="button" className={`stone-clasp-btn${!latestDrawReceipt ? ' is-strong' : ''}`} disabled={busy} onClick={() => void castEmergence()}>
                {busy ? '起签中…' : latestDrawReceipt ? '［ 重抽一签 ］' : '［ 起签定局 ］'}
              </button>
              {latestDrawReceipt && (
                <>
                  <span className="clasp-divider">｜</span>
                  <button type="button" className="stone-clasp-btn" disabled={busy} onClick={closeTray}>
                    ［ 仅挂上桌 ］
                  </button>
                  <span className="clasp-divider">｜</span>
                  <button type="button" className="stone-clasp-btn is-strong" disabled={busy} onClick={() => void continueWithEmergence()}>
                    ［ 按此直接续写 ▸ ］
                  </button>
                </>
              )}
            </div>
          </div>
        </div>
      )}

      {activeTray === 'thread' && (
        <div className="st-tray-pane" data-pane="thread">
          <p className="st-tray-epigraph">「衍生 2–6 场盖牌悬案：幕后向演员透底防穿帮，向你盖牌保密至结案翻牌」</p>
          <div className="st-tray-row st-thread-inputs">
            <label className="linear-input-ruler st-flex-1">
              <span className="ruler-k">现场锚点 ｜</span>
              <input
                type="text"
                value={anchorHint}
                disabled={busy}
                placeholder="可选：眼前的异常器物、地点或人物…"
                aria-label="暗线现场锚点"
                onChange={event => setAnchorHint(event.target.value)}
              />
            </label>
            <label className="linear-input-ruler st-flex-1">
              <span className="ruler-k">暗中关切 ｜</span>
              <input
                type="text"
                value={concernHint}
                disabled={busy}
                placeholder="可选：想探究的疑点方向…"
                aria-label="暗线关切方向"
                onChange={event => setConcernHint(event.target.value)}
              />
            </label>
          </div>

          <div className="st-tray-row st-thread-scale-row">
            <div className="vernier-scale" role="group" aria-label="暗线篇幅规模游标">
              <span className="v-label">规模：</span>
              <button
                type="button"
                className={`v-node${threadScale === 'small' ? ' is-active' : ''}`}
                aria-pressed={threadScale === 'small'}
                onClick={() => setThreadScale('small')}
              >
                {threadScale === 'small' && <span className="vernier-pin" aria-hidden="true" />}短篇 2–3 场
              </button>
              <span className="v-rail" aria-hidden="true" />
              <button
                type="button"
                className={`v-node${threadScale === 'medium' ? ' is-active' : ''}`}
                aria-pressed={threadScale === 'medium'}
                onClick={() => setThreadScale('medium')}
              >
                {threadScale === 'medium' && <span className="vernier-pin" aria-hidden="true" />}中篇 5–6 场
              </button>
            </div>
            <button
              type="button"
              className="st-seed-clasp"
              role="checkbox"
              aria-checked={useSymbolSeed}
              onClick={() => setUseSymbolSeed(v => !v)}
            >
              <span className="sq-clasp" aria-hidden="true" />附符号种子定调
            </button>
          </div>

          {standbyThread && (
            <div className="st-tray-receipt is-sealed-receipt">
              <div className="st-receipt-head">
                <span><strong>候选盖牌回执 · 《{standbyThread.title || '待定暗线'}》</strong></span>
                <span className="st-sealed-code">[SEALED · 结案翻牌前隐藏]</span>
              </div>
              <p className="st-receipt-body">
                入口表面线索：{standbyThread.surface_summary || standbyThread.entry_hook || '已生成表面切口。'}
                <em> 幕后档案：真实因果、知情边界与终局条件已封存，仅后台同步演员防穿帮。</em>
              </p>
            </div>
          )}

          <div className="st-tray-foot">
            <span className="st-foot-hint">埋入后常驻右栏「桌前路标」随本分支同行，结案前向你保持单盲盖牌</span>
            <div className="st-clasp-group">
              {standbyThread ? (
                <>
                  <button type="button" className="stone-clasp-btn is-strong" disabled={busy} onClick={() => void confirmSidequest()}>
                    {busy ? '处理中…' : '［ 埋入本卷（向我盖牌） ］'}
                  </button>
                  <span className="clasp-divider">｜</span>
                  <button type="button" className="stone-clasp-btn" disabled={busy} onClick={() => void rerollSidequest()}>
                    {busy ? '生成中…' : '［ 换一条 ］'}
                  </button>
                </>
              ) : (
                <button type="button" className="stone-clasp-btn is-strong" disabled={busy} onClick={() => void generateSidequest()}>
                  {busy ? '正在生成暗线候选…' : '［ 生成盖牌候选 ］'}
                </button>
              )}
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
