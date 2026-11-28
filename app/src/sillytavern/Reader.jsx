import React, { useEffect, useMemo, useRef, useState } from 'react';
import { STATUS } from './labels.js';
import { latestRerollableReply, looksLikeDirectorMessage, outlineScenes } from './model.js';
import { FailedJobBar, LiveStreamCard, TextBody, extractProseParagraphs } from './shared.jsx';
import { sillytavernJobRunning } from '../sillytavern-controller.js';
import { TheaterEmptyEpigraph, TheaterSignpostDockBar } from './TheaterSignposts.jsx';

function FallbackEmptyEpigraph({ view, onOpenDrawer, onImport }) {
  return <div className="st-empty st-empty-epigraph">
    <div className="st-epigraph-maxim" aria-label="空卷四行指路铭">
      <p>一页尚白，墨线未定。</p>
      <p>可择旧卷接续前尘，或于下方直接落笔开篇；</p>
      <p>若欲先探四下动静，可启底栏「听风声 · 抽签 · 埋暗线」，</p>
      <p>亦可在右侧唤出「同伴的回应」，听祂此际留话。</p>
    </div>
    <h2>还没有正文</h2>
    <p>{view?.selection ? '设置已经沿用；这里还没有正文，可以直接在下面写第一段。' : '选好聊天范围后，这里会显示原来的消息；也可以直接在下面写第一段。'}</p>
    <div className="st-actions">
      {!view?.selection && <button type="button" className="button" onClick={() => onOpenDrawer('adopt')}>去选接续范围</button>}
      {onImport && <button type="button" className="text-button" onClick={onImport}>导入聊天记录</button>}
    </div>
  </div>;
}

const EmptyEpigraphSafe = typeof TheaterEmptyEpigraph === 'function' ? TheaterEmptyEpigraph : FallbackEmptyEpigraph;
const SignpostDockBarSafe = typeof TheaterSignpostDockBar === 'function' ? TheaterSignpostDockBar : () => null;

function Lobby({ onCreate, onImport, onOpenDrawer }) {
  return <section className="st-lobby" aria-label="开始">
    <h2>从一段旧故事接着写</h2>
    <ol className="st-steps">
      <li><strong>导入聊天记录</strong><span>选一份酒馆导出的 .jsonl，或先导入角色卡和世界书。</span></li>
      <li><strong>选从哪一句接着写</strong><span>挑好起止行，顺便确认谁是谁。</span></li>
      <li><strong>开始续写</strong><span>在下面的框里写下第一句。</span></li>
    </ol>
    <div className="st-actions">
      <button type="button" className="button primary" onClick={onImport}>导入聊天记录</button>
      <button type="button" className="button" onClick={onCreate}>新建空白小剧场</button>
      <button type="button" className="text-button" onClick={() => onOpenDrawer('home')}>看看已有资料</button>
    </div>
    <p className="st-note">续写需要先在设置里连好模型；导入和整理资料不用。</p>
  </section>;
}

const findMessage = (container, id) => container.querySelector(`[data-message-id="${String(id).replace(/["\\]/g, '\\$&')}"]`);

export function Reader({ state, controller, view, blocked, inert = false, onOpenDrawer, onOpenSettings, onImport, onCreate, onCollapseMobileTools, request, requestAudio, signpostsCtrl = null }) {
  const [query, setQuery] = useState(''), [position, setPosition] = useState('');
  const [rerollConfirm, setRerollConfirm] = useState(false);
  const [composerMode, setComposerMode] = useState('actor');
  const [composerExpanded, setComposerExpanded] = useState(false);
  const [cardDraftNotice, setCardDraftNotice] = useState('');
  const scrollRef = useRef(null), composerInputRef = useRef(null), frame = useRef(0), saveTimer = useRef(0), restored = useRef(''), latestDone = useRef(0);
  const messages = view?.messages || [], total = view?.message_total || 0;
  const translationMode = state.translationMode === 'bilingual' || state.translationMode === 'zh_only' ? state.translationMode : 'off';
  const cardUserName = state.userProfile?.user_name || view?.selection?.mapping?.user_name || '';
  const cardCharName = view?.selection?.mapping?.character_name || view?.title || '';
  const onCardComposerFill = text => {
    const clean = String(text || '').trim();
    if (!clean) return;
    setComposerMode('actor');
    setComposerExpanded(true);
    onCollapseMobileTools?.();
    controller.setDraft(clean, false);
    setCardDraftNotice('已从上方互动卡片填入草稿，确认后点「续写」即可发出。');
    requestAnimationFrame(() => composerInputRef.current?.focus());
  };
  const activeJob = state.attempt || (sillytavernJobRunning(view?.active_job) ? view.active_job : null);
  const showActorLive = Boolean(activeJob && activeJob.operation !== 'discuss');
  const failedActorJob = state.lastFailedJob && state.lastFailedJob.operation !== 'discuss' ? state.lastFailedJob : null;
  const activeDraft = composerMode === 'director' ? (state.directorDraft || '') : (state.draft || '');
  const directorWarning = composerMode === 'actor' && looksLikeDirectorMessage(state.draft);
  const scenes = outlineScenes(state.outline);
  const rerollable = state.outlineRevision === view?.revision ? latestRerollableReply(state.outline) : null;
  const current = Number.isInteger(state.currentIndex) ? state.currentIndex : (state.offset || 0);
  const currentScene = [...scenes].reverse().find(item => item.index <= current);
  const chapterTitle = state.query ? '搜索结果'
    : currentScene?.title || (scenes.length && current < scenes[0].index ? '开场' : '还没有章节');

  const onScroll = () => {
    if (frame.current) return;
    frame.current = requestAnimationFrame(() => {
      frame.current = 0;
      const container = scrollRef.current;
      if (!container || state.query) return;
      const at = container.getBoundingClientRect().top + 36;
      let active = null;
      for (const node of container.querySelectorAll('[data-message-id]')) {
        if (node.getBoundingClientRect().top <= at) active = node; else break;
      }
      const index = active ? Number(active.dataset.index) : (state.offset || 0);
      if (Number.isInteger(index)) controller.setCurrentIndex(index);
      if (!active) return;
      const delta = Math.round(active.getBoundingClientRect().top - container.getBoundingClientRect().top);
      clearTimeout(saveTimer.current);
      saveTimer.current = setTimeout(() => controller.writeScroll({
        offset: state.offset, message_id: active.dataset.messageId, delta }), 400);
    });
  };

  useEffect(() => {
    const scope = state.view?.scope;
    if (!scope || !messages.length) return;
    const key = `${scope.theater_id}:${scope.branch_id}:${state.offset}`;
    if (restored.current === key) return;
    restored.current = key;
    if (state.focusMessage || state.query) return;
    const saved = controller.readScroll?.();
    if (!saved || saved.offset !== state.offset || !saved.message_id) return;
    const container = scrollRef.current;
    if (!container) return;
    const node = findMessage(container, saved.message_id);
    if (!node) return;
    const delta = Number(saved.delta) || 0;
    container.scrollTop = node.getBoundingClientRect().top - container.getBoundingClientRect().top
      + container.scrollTop + delta;
    requestAnimationFrame(onScroll);
  }, [state.view?.scope, state.offset, messages.length, state.focusMessage, state.query]);

  useEffect(() => {
    if (!state.focusMessage) return;
    const container = scrollRef.current;
    if (!container) return;
    const node = findMessage(container, state.focusMessage);
    if (!node) return;
    const top = node.getBoundingClientRect().top - container.getBoundingClientRect().top + container.scrollTop - 8;
    container.scrollTo({ top, behavior: 'auto' });
    node.classList.add('st-message-focus');
    setTimeout(() => node.classList.remove('st-message-focus'), 700);
    controller.clearFocus();
    requestAnimationFrame(onScroll);
  }, [state.focusMessage, state.view?.offset, messages.length]);

  useEffect(() => {
    if (!state.latestToken || latestDone.current === state.latestToken) return;
    const hasOptimistic = messages.some(message => message?.optimistic);
    if ((state.offset || 0) + messages.length < total && !hasOptimistic && !showActorLive) return;
    latestDone.current = state.latestToken;
    requestAnimationFrame(() => { const container = scrollRef.current; if (container) container.scrollTop = container.scrollHeight; });
  }, [state.latestToken, state.offset, messages.length, total, showActorLive]);

  useEffect(() => () => { cancelAnimationFrame(frame.current); clearTimeout(saveTimer.current); }, []);
  useEffect(() => { setRerollConfirm(false); setCardDraftNotice(''); }, [state.view?.scope?.theater_id, state.view?.scope?.branch_id, state.view?.revision]);
  useEffect(() => { setComposerExpanded(Boolean(directorWarning)); }, [state.view?.scope?.theater_id, state.view?.scope?.branch_id]);
  useEffect(() => { if (directorWarning) setComposerExpanded(true); }, [directorWarning]);

  const settledMessagesSig = useMemo(() => {
    if (translationMode === 'off' || !view || state.loading) return '';
    return messages
      .filter(m => m && !m.optimistic)
      .map((m, idx) => `${m.message_id || idx}:${String(m.text || '').length}`)
      .join('|');
  }, [translationMode, Boolean(view), state.loading, messages]);

  useEffect(() => {
    if (translationMode === 'off' || !view || state.loading) return;
    if (typeof controller?.requestParagraphTranslations !== 'function') return;
    const seen = new Set();
    const list = [];
    const baseOffset = Number.isInteger(view?.offset) ? view.offset : (Number.isInteger(state.offset) ? state.offset : 0);
    messages.forEach((message, index) => {
      if (!message || message.optimistic) return;
      const outlineItem = state.query && Array.isArray(state.outline)
        ? state.outline.find(item => item.message_id === message.message_id)
        : null;
      const globalIndex = Number.isInteger(outlineItem?.index)
        ? outlineItem.index
        : (!state.query ? baseOffset + index : null);
      const depth = Number.isInteger(globalIndex) && total > 0
        ? Math.max(0, total - 1 - globalIndex)
        : null;
      const extracted = extractProseParagraphs(message.text, view?.display_regex_scripts, {
        role: message.role,
        depth,
        cardContext: { userName: cardUserName, charName: cardCharName || message.name || '' },
      });
      for (const paragraph of extracted) {
        if (paragraph && !seen.has(paragraph)) {
          seen.add(paragraph);
          list.push(paragraph);
        }
      }
    });
    if (list.length > 0) {
      void controller.requestParagraphTranslations(list, view.scope?.theater_id);
    }
  }, [
    translationMode,
    state.loading,
    view?.scope?.theater_id,
    view?.scope?.branch_id,
    view?.revision,
    state.offset,
    state.query,
    settledMessagesSig,
    state.translationEpoch,
  ]);

  const composerOpen = composerExpanded || Boolean(rerollConfirm && rerollable);
  const singlePage = !state.query && (state.offset || 0) <= 0 && (state.offset || 0) + messages.length >= total;

  return <section className={`st-reader${composerOpen ? ' is-composer-expanded' : ''}`} aria-label="正文与输入" inert={inert ? true : undefined}>
    <div className="st-reading-toolbar">
      <form onSubmit={event => { event.preventDefault(); controller.refresh({ offset: 0, query }); onCollapseMobileTools?.(); }}>
        <label className="st-field">在正文里找<input value={query} onChange={event => setQuery(event.target.value)} placeholder="搜几个字" /></label>
        <button className="button small" disabled={!view || state.loading}>找</button>
      </form>
      <form onSubmit={event => { event.preventDefault(); controller.refresh({ offset: Math.max(0, Number(position) - 1) }); onCollapseMobileTools?.(); }}>
        <label className="st-field">跳到第几条<input type="number" min="1" max={total || 1} value={position} onChange={event => setPosition(event.target.value)} /></label>
        <button className="button small" disabled={!view || state.loading || !position}>去</button>
      </form>
      <button type="button" className="text-button st-toolbar-link" onClick={() => { onCollapseMobileTools?.(); onOpenDrawer('requests'); }}>发送记录</button>
    </div>
    {view && <div className="st-chapter-bar">
      <span className="st-chapter-title" title={chapterTitle}>{chapterTitle}</span>
      {Boolean(state.query) && <span className="st-query-chip">
        <span className="st-query-chip-text" title={state.query}>搜：{state.query}</span>
        <button type="button" className="text-button st-query-clear" disabled={state.loading}
          onClick={() => { setQuery(''); controller.refresh({ offset: 0, query: '' }); }}>清除</button>
      </span>}
      <div className="a-diminish-wing" aria-hidden="true">
        <svg className="a-diminish-svg" viewBox="0 0 164 26" fill="none">
          <line x1="2" y1="22" x2="162" y2="22" stroke="var(--rule-mid)" strokeWidth="0.9" />
          <line x1="8" y1="7" x2="8" y2="22" stroke="var(--axis-ink)" strokeWidth="1.4" />
          <line x1="21" y1="9" x2="21" y2="22" stroke="var(--rule-mid)" strokeWidth="0.9" />
          <line x1="34" y1="10" x2="34" y2="22" stroke="var(--rule-mid)" strokeWidth="0.9" />
          <line x1="47" y1="11" x2="47" y2="22" stroke="var(--axis-ink)" strokeWidth="1.2" />
          <line x1="60" y1="12" x2="60" y2="22" stroke="var(--rule-mid)" strokeWidth="0.9" />
          <line x1="73" y1="13" x2="73" y2="22" stroke="var(--rule-mid)" strokeWidth="0.9" />
          <line x1="86" y1="14" x2="86" y2="22" stroke="var(--axis-ink)" strokeWidth="1.2" />
          <line x1="99" y1="15" x2="99" y2="22" stroke="var(--rule-mid)" strokeWidth="0.9" />
          <line x1="112" y1="16" x2="112" y2="22" stroke="var(--rule-mid)" strokeWidth="0.9" />
          <line x1="125" y1="17" x2="125" y2="22" stroke="var(--axis-ink)" strokeWidth="1.1" />
          <line x1="138" y1="18.2" x2="138" y2="22" stroke="var(--rule-mid)" strokeWidth="0.9" />
          <line x1="151" y1="19.2" x2="151" y2="22" stroke="var(--axis-ink)" strokeWidth="1.3" />
          <polygon points="158,18.5 158.8,20.9 161.2,21.7 158.8,22.5 158,24.9 157.2,22.5 154.8,21.7 157.2,20.9" fill="var(--axis-ink)" />
        </svg>
        <div className="a-diminish-numerals">XII · IX · VI · III · I</div>
      </div>
      <button type="button"
        className={`st-translate-toggle${translationMode !== 'off' ? ' is-active' : ''}`}
        data-mode={translationMode}
        aria-label="切换中英对照模式"
        title="点击切换：关闭 → 逐段中英对照 → 仅看中文译文"
        onClick={() => controller.cycleTranslationMode?.()}>
        {state.translationLoading ? '译中…' : translationMode === 'bilingual' ? '译：对照' : translationMode === 'zh_only' ? '译：译文' : '译：关'}
      </button>
      {translationMode !== 'off' && <button type="button" className="text-button st-glossary-jump"
        onClick={() => onOpenDrawer('style', { openGlossary: true })}>词表</button>}
      <span className="st-chapter-position">{total ? `${Math.min(total, Math.max(1, current + 1))} / ${total}` : '0 / 0'}</span>
      <button type="button" className="text-button st-chapter-latest" disabled={state.loading || !total} onClick={() => controller.latest()}>回到最新</button>
    </div>}
    {view && translationMode !== 'off' && state.translationError && <div className="st-translate-notice" role="status">
      <span className="st-translate-notice-text">{state.translationError.detail || '翻译暂不可用，当前继续显示原文。'}</span>
      <div className="st-translate-notice-actions">
        {['ST_TRANSLATION_KEY_MISSING', 'ST_TRANSLATION_NOT_CONFIGURED', 'ST_TRANSLATION_AUTH_FAILED'].includes(state.translationError.code) && onOpenSettings && (
          <button type="button" className="button small primary" onClick={() => onOpenSettings('translation')}>去配置 Google 翻译 Key</button>
        )}
        <button type="button" className="text-button" onClick={() => controller.dismissTranslationError?.()}>收起</button>
      </div>
    </div>}
    <div className="st-reading-scroll" tabIndex="0" aria-label="正文，可选择复制" ref={scrollRef} onScroll={onScroll}>
      <div className="st-reading-measure">
        {state.loading && <p className="st-note" role="status">正在打开…</p>}
        {!view && !state.loading && <Lobby onImport={onImport} onCreate={onCreate} onOpenDrawer={onOpenDrawer} />}
        {view && !messages.length && !state.loading && <EmptyEpigraphSafe view={view} onOpenDrawer={onOpenDrawer} onImport={onImport} />}
        {messages.map((message, index) => {
          const outlineItem = state.query && Array.isArray(state.outline)
            ? state.outline.find(item => item.message_id === message.message_id)
            : null;
          const baseOffset = Number.isInteger(view?.offset) ? view.offset : (Number.isInteger(state.offset) ? state.offset : 0);
          const globalIndex = Number.isInteger(outlineItem?.index)
            ? outlineItem.index
            : (!state.query ? baseOffset + index : null);
          const displayBeatNumber = String((Number.isInteger(globalIndex) ? globalIndex : ((state.offset || 0) + index)) + 1).padStart(3, '0');
          const depth = Number.isInteger(globalIndex) && total > 0
            ? Math.max(0, total - 1 - globalIndex)
            : null;
          return <article className="st-message" data-origin={message.source_ref ? 'source' : 'new'}
            data-message-id={message.message_id} data-index={state.offset + index} data-beat-num={displayBeatNumber}
            key={message.message_id || `${state.offset}:${index}`}>
            <header>
              <div className="st-message-meta"><strong>{message.name || (message.role === 'user' ? '你' : '正文')}</strong>
                <small>{message.origin === 'import'
                  ? `来自原聊天 · 原行 ${message.source_ref?.source_line ?? message.source_ref?.line ?? '未提供'} · v${message.source_ref?.version ?? '?'}`
                  : message.origin === 'model' ? '模型回复'
                    : message.origin === 'greeting' ? '开场'
                      : message.origin === 'user' ? (message.optimistic ? '刚发出 · 等待回复' : '新写的')
                        : message.source_ref ? '来自原聊天' : '新写的'}{message.hidden ? ' · 隐藏消息（只回看）' : ''}</small></div>
              <button type="button" className="st-message-branch" disabled={blocked || !message.message_id || message.optimistic}
                title="保留这条及之前的正文，另存为新分支"
                onClick={() => controller.branchAt(message.message_id)}>从这里分支</button>
            </header>
            <TextBody text={message.text}
              role={message.role}
              depth={depth}
              displayRegexScripts={view?.display_regex_scripts}
              cardContext={{ userName: cardUserName, charName: cardCharName || message.name || '' }}
              onComposerFill={onCardComposerFill}
              translationMode={translationMode}
              translations={state.translations}
              speech={request && requestAudio ? {
                request, requestAudio, scripts: message.speech,
                speaker: message.name || (message.role === 'user' ? (view?.selection?.mapping?.user_name || '') : ''),
              } : null} />
          </article>;
        })}
        {showActorLive && <LiveStreamCard job={activeJob} onCancel={id => controller.cancelRequest(id)} />}
      </div>
    </div>
    {view && <div className="st-dock-shell">
      <div className={`st-page-controls${singlePage ? ' is-single-page' : ''}`}>
        <button type="button" className="button small" disabled={state.loading || state.offset <= 0} onClick={() => controller.refresh({ offset: Math.max(0, state.offset - 20) })}>上一页</button>
        <span>{total ? `${state.offset + 1}–${state.offset + messages.length}` : '0'} / {total} 条{state.query ? ' · 搜索结果' : ''}</span>
        <button type="button" className="button small" disabled={state.loading || state.offset + messages.length >= total} onClick={() => controller.refresh({ offset: state.offset + 20 })}>下一页</button>
      </div>
      <FailedJobBar
        job={failedActorJob}
        pending={state.pending}
        onRetry={id => controller.retryUnsent(id)}
        onAcceptPartial={id => controller.acceptPartial(id)}
        onDismiss={() => controller.dismissLastFailedJob()}
      />
      <form className={`st-composer${composerMode === 'director' ? ' is-director-mode' : ''}${composerOpen ? ' is-mobile-expanded' : ''}${activeJob ? ' has-active-job' : ''}${directorWarning ? ' has-director-guard' : ''}`} onSubmit={event => {
        event.preventDefault();
        setCardDraftNotice('');
        setComposerExpanded(false);
        if (composerMode === 'director') {
          void controller.submit(true);
          onOpenDrawer('director');
        } else {
          void controller.submit(false);
        }
      }}>
        <div className="st-composer-modes" role="group" aria-label="发送对象">
          <button type="button" className={`st-mode-pill${composerMode === 'actor' ? ' is-active' : ''}`}
            aria-pressed={composerMode === 'actor'}
            onClick={() => setComposerMode('actor')}>续写正文（发给演员）</button>
          <button type="button" className={`st-mode-pill${composerMode === 'director' ? ' is-active' : ''}`}
            aria-pressed={composerMode === 'director'}
            onClick={() => setComposerMode('director')}>场外讨论（发给导演）</button>
          <button type="button" className="text-button st-composer-collapse" onClick={() => {
            setCardDraftNotice('');
            setRerollConfirm(false);
            setComposerExpanded(false);
            composerInputRef.current?.blur?.();
          }}>收起</button>
        </div>
        {cardDraftNotice && composerMode === 'actor' && <p className="st-card-draft-notice" role="status">{cardDraftNotice}</p>}
        {directorWarning && <div className="st-director-guard" role="status">
          <span>检测到这条输入像写给导演的场外指令，直接续写会交由演员生成正文。</span>
          <button type="button" className="button small primary" onClick={() => {
            controller.moveDraftToDirector();
            setComposerMode('director');
            onOpenDrawer('director');
            requestAnimationFrame(() => composerInputRef.current?.focus());
          }}>检测到你在跟导演说话 → 改发给导演</button>
        </div>}
        <label className="st-field st-composer-bed"><span className="st-composer-label-text">{composerMode === 'director' ? '场外讨论（发给导演）' : '继续写'}</span>
          <textarea ref={composerInputRef} rows="2" value={activeDraft}
            onFocus={() => { setComposerExpanded(true); onCollapseMobileTools?.(); }}
            onChange={event => { if (!composerMode || composerMode === 'actor') setCardDraftNotice(''); controller.setDraft(event.target.value, composerMode === 'director'); }}
            placeholder={composerMode === 'director' ? '告诉导演你想怎么调整节奏、文风或世界书（提交后自动打开导演页）。' : '写下你的行动、对白，或要接续的一段文字。'} /></label>
        <div className="st-composer-actions">
          {signpostsCtrl && <SignpostDockBarSafe signpostsCtrl={signpostsCtrl} />}
          <span className="st-composer-draft-hint">{activeJob ? `${STATUS[activeJob.status] || '还在等结果'} · 草稿留在这个分支` : '草稿留在这个分支。'}</span>
          {activeJob && <button type="button" className="button small danger st-composer-stop" onClick={() => controller.cancelRequest(activeJob.request_id)}>停止生成</button>}
          {activeJob && <button type="button" className="button small st-composer-secondary" onClick={() => { controller.checkRequest(); onOpenDrawer('requests'); }}>查上次结果</button>}
          {composerMode === 'actor' && rerollable && <button type="button" className="button st-composer-secondary" disabled={blocked}
            onClick={() => setRerollConfirm(true)}>重 Roll 上一条</button>}
          <button type="submit" className="button primary st-composer-submit" disabled={blocked || !activeDraft.trim()}>
            {composerMode === 'director' ? '发给导演' : '续写'}
          </button></div>
        {rerollConfirm && rerollable && <div className="st-reroll-confirm" role="alertdialog" aria-label="确认重 Roll">
          <p>会从上一句你的话重新生成一版，并另存一个新分支；旧回复还在原分支。</p>
          <div className="st-actions">
            <button type="button" className="button primary" disabled={blocked}
              onClick={() => { setRerollConfirm(false); controller.reroll(rerollable.message_id); }}>确认重 Roll</button>
            <button type="button" className="button" onClick={() => setRerollConfirm(false)}>取消</button>
          </div>
        </div>}
      </form>
    </div>}
  </section>;
}
