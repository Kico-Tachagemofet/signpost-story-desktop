import React, { useEffect, useRef, useState } from 'react';
import { requestId } from './client.js';
import { deriveSession } from './events.js';
import { askContext, answerText, checked, copyDraw, drawSubjectFor, drawWasRejected, formatSpiritQuestion, gameTarget, historyEntries, importActorBinding, loadSelectedSpiritTools, readingIsActive, saveSelectedSpiritTools, sidebarError, sidebarImportBlock, sidebarSubject, SidebarTransfer, spiritTools, spiritToolShortLabels, symbolDrawBlock, toolLabel, unfinishedDrawBatch } from './sidebar.js';
import { DrawPicker } from './DrawPicker.jsx';
import { SpiritReading } from './SpiritReading.jsx';
import { SpiritSettings } from './SpiritSettings.jsx';
import { SpreadPicker } from './SpreadPicker.jsx';
import { SpreadController, spreadSelection } from './spread-controller.js';
import { HumanReport } from './HumanReport.jsx';
import { HumanReportTransfer, responseHistory, responseSubjectKey, reportCanImport } from './companion-responses.js';
import { SpiritCardView } from './SpiritCardView.jsx';

const entryId = group => `${group.sidebar_session_id}/${group.draw_id}`;
const subjectKeyOf = typeof responseSubjectKey === 'function' ? responseSubjectKey : item => `${item?.source_kind || 'configured_profile'}:${item?.subject_id || 'default'}`;
const scopedHistory = typeof responseHistory === 'function' ? responseHistory : value => value || {};
const canImportHuman = typeof reportCanImport === 'function' ? reportCanImport : () => true;
const SpiritCard = typeof SpiritCardView === 'function' ? SpiritCardView : null;
const HumanReportPanel = typeof HumanReport === 'function' ? HumanReport : () => null;
const DrawPickerModal = typeof DrawPicker === 'function' ? DrawPicker : null;
const SpreadPickerPanel = typeof SpreadPicker === 'function' ? SpreadPicker : null;
const SpiritReadingPanel = typeof SpiritReading === 'function' ? SpiritReading : null;
const SpiritSettingsPanel = typeof SpiritSettings === 'function' ? SpiritSettings : null;
const selectSpread = typeof spreadSelection === 'function' ? spreadSelection : spread => spread ? { id: spread.id, version: spread.version } : { id: 'lite_six' };
const loadSavedTools = typeof loadSelectedSpiritTools === 'function' ? loadSelectedSpiritTools : () => ['tarot'];
const saveSavedTools = typeof saveSelectedSpiritTools === 'function' ? saveSelectedSpiritTools : (_sid, list) => list;
const cleanQuestion = typeof formatSpiritQuestion === 'function' ? formatSpiritQuestion : value => value || '自由提问';
const isReadingActive = typeof readingIsActive === 'function' ? readingIsActive : value => ['queued', 'running'].includes(value?.status);
const shortToolName = id => (typeof spiritToolShortLabels === 'object' && spiritToolShortLabels?.[id]) || (typeof toolLabel === 'function' ? toolLabel(id) : id);

const snapshotKey = snap => `${snap?.id || ''}/${snap?.version ?? ''}/${snap?.hash || snap?.name || ''}`;

function addUniqueSnapshot(list, snap) {
  if (!snap) return;
  const key = snapshotKey(snap);
  if (!list.some(existing => snapshotKey(existing) === key)) list.push(snap);
}

function addUniqueReceipts(target, incoming = []) {
  for (const item of incoming) {
    const evtId = item?.receipt?.symbol_imported_event_id;
    if (!evtId || !target.some(existing => existing?.receipt?.symbol_imported_event_id === evtId)) target.push(item);
  }
}

function summarizeRoundThreads(roundThreads = []) {
  const activeThread = roundThreads.findLast(thread => isReadingActive(thread.turns?.at(-1)));
  if (activeThread) return { state: 'active', thread: activeThread, preview: '', turnCount: 0, canRevalidate: false };

  const completedThread = roundThreads.findLast(thread => (thread.turns || []).some(turn => turn.status === 'completed'));
  if (completedThread) {
    const bestTurn = completedThread.turns.findLast(turn => turn.status === 'completed');
    const rawSnippet = (bestTurn?.natural_answer || answerText(bestTurn) || '').replace(/\s+/g, ' ').trim();
    const preview = rawSnippet.length > 62 ? `${rawSnippet.slice(0, 60)}…` : rawSnippet;
    const turnCount = completedThread.turns.filter(turn => turn.status === 'completed').length;
    return { state: 'completed', thread: completedThread, preview, turnCount, canRevalidate: false };
  }

  const failedThread = roundThreads.findLast(thread => ['failed', 'interrupted'].includes(thread.turns?.at(-1)?.status));
  if (failedThread) {
    const canRevalidate = failedThread.turns?.at(-1)?.can_revalidate === true;
    return { state: 'failed', thread: failedThread, preview: '', turnCount: 0, canRevalidate };
  }

  return { state: 'idle', thread: null, preview: '', turnCount: 0, canRevalidate: false };
}

function groupDrawRounds(sourceEntries, allEntries = sourceEntries, threads = []) {
  const draws = sourceEntries.filter(entry => entry.kind === 'draw' && !entry.group.is_packet);
  const packetFallbacks = draws.length ? [] : sourceEntries.filter(entry => entry.kind === 'draw' && entry.group.is_packet);
  const source = [...draws, ...packetFallbacks];
  const rounds = [];

  for (const entry of source) {
    const group = entry.group || {};
    const items = Array.isArray(group.items) ? group.items : [];
    const tools = items.map(item => item.tool).filter(Boolean);
    const qNorm = String(group.question || '').trim();
    const askId = entry.askedAt?.ask_id || group.asked_at?.ask_id || '';
    const prev = rounds.at(-1);
    const canMerge = Boolean(
      prev
      && !group.is_packet
      && !prev.isPacket
      && prev.sessionId === group.sidebar_session_id
      && prev.qNorm === qNorm
      && prev.askId === askId
      && tools.length > 0
      && prev.tools.size > 0
      && tools.every(tool => !prev.tools.has(tool))
    );
    if (canMerge) {
      prev.entries.push(entry);
      if (group.draw_id) prev.drawIds.add(group.draw_id);
      prev.items.push(...items);
      tools.forEach(tool => prev.tools.add(tool));
      addUniqueSnapshot(prev.presetSnapshots, group.preset_snapshot);
      addUniqueReceipts(prev.receipts, entry.receipts);
      if (group.error) prev.errors.push(group.error);
      prev.ts = group.created_at || prev.ts;
    } else {
      const presetSnapshots = [];
      addUniqueSnapshot(presetSnapshots, group.preset_snapshot);
      const receipts = [];
      addUniqueReceipts(receipts, entry.receipts);
      rounds.push({
        id: entryId(group),
        sessionId: group.sidebar_session_id,
        question: group.question || '',
        qNorm,
        askId,
        isPacket: Boolean(group.is_packet),
        ts: group.created_at || entry.ts || '',
        entries: [entry],
        drawIds: new Set(group.draw_id ? [group.draw_id] : []),
        items: [...items],
        tools: new Set(tools),
        presetSnapshots,
        receipts,
        errors: group.error ? [group.error] : [],
        threads: [],
        readingSummary: { state: 'idle', thread: null, preview: '', turnCount: 0, canRevalidate: false },
      });
    }
  }

  const packetEntries = allEntries.filter(entry => entry.kind === 'draw' && entry.group?.is_packet);
  for (const pktEntry of packetEntries) {
    const pkt = pktEntry.group;
    const compIds = Object.values(pkt.component_draw_ids || {}).filter(Boolean);
    const owner = rounds.findLast(round => round.sessionId === pkt.sidebar_session_id && (
      round.drawIds.has(pkt.draw_id)
      || compIds.some(cid => round.drawIds.has(cid))
      || (!compIds.length && String(pkt.question || '').trim() === round.qNorm)
    ));
    if (owner) {
      if (pkt.draw_id) owner.drawIds.add(pkt.draw_id);
      addUniqueReceipts(owner.receipts, pktEntry.receipts);
    }
  }

  const sortedThreads = [...threads].sort((a, b) => String(a.created_at || '').localeCompare(String(b.created_at || '')));
  for (const thread of sortedThreads) {
    let owner = rounds.findLast(round => round.sessionId === thread.sidebar_session_id && round.drawIds.has(thread.draw_id));
    if (!owner && String(thread.draw_id || '').startsWith('pk-')) {
      const tQuestion = String(thread.question || '').trim();
      owner = rounds.findLast(round => round.sessionId === thread.sidebar_session_id && round.qNorm === tQuestion)
        || rounds.findLast(round => round.sessionId === thread.sidebar_session_id);
    }
    if (owner) owner.threads.push(thread);
  }

  for (const round of rounds) {
    round.readingSummary = summarizeRoundThreads(round.threads);
  }
  return rounds;
}

function formatArchiveTime(ts) {
  if (!ts) return '--:--';
  const date = new Date(ts);
  if (Number.isNaN(date.getTime())) return '';
  const now = new Date();
  const sameDay = date.getFullYear() === now.getFullYear() && date.getMonth() === now.getMonth() && date.getDate() === now.getDate();
  return sameDay
    ? date.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
    : date.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
}

function singleLineQuestion(raw) {
  const cleaned = cleanQuestion(raw).replace(/\s+/g, ' ').trim();
  return cleaned.length > 34 ? `${cleaned.slice(0, 33)}…` : cleaned;
}

function formatRoundToolTags(round) {
  const visible = (round.items || [])
    .filter(item => !(item.tool === 'supplement' && item.status === 'skipped'))
    .map(item => item.tool)
    .filter(Boolean);
  const unique = [...new Set(visible.length ? visible : [...round.tools])];
  return unique.length ? unique.map(shortToolName).join('/') : '占卜记录';
}

function describeThreadBadge(thread) {
  const turns = thread.turns || [];
  const last = turns.at(-1);
  const completedCount = turns.filter(turn => turn.status === 'completed').length;
  if (isReadingActive(last)) {
    return { label: '⏳ 正在推演…', cls: 'is-running', sub: '后台进行中 · 点击查看实时进度' };
  }
  if (last?.status === 'failed' || last?.status === 'interrupted') {
    if (last?.can_revalidate) {
      return {
        label: '⚠ 待恢复（可免重跑核验）',
        cls: 'is-warn',
        sub: completedCount ? `已完成 ${completedCount} 轮 · 最新回复可直接核验恢复` : '已有完整回复 · 点击免重跑核验',
      };
    }
    return {
      label: '⚠ 待恢复',
      cls: 'is-warn',
      sub: completedCount ? `已完成 ${completedCount} 轮 · 最新一轮未完成` : '推演未完成 · 点击查看原因或重试',
    };
  }
  if (completedCount > 0) {
    return { label: `✓ 已完成（${completedCount} 轮）`, cls: 'is-done', sub: '点击查看结论或继续追问' };
  }
  if (last?.status === 'cancelled') {
    return { label: '已取消', cls: 'is-muted', sub: '本轮已取消 · 点击查看记录' };
  }
  return { label: '待开始', cls: 'is-muted', sub: '点击打开解读' };
}

function ImportDialog({ transfer, draft, available, unavailableReason, Modal, onClose, onSuccess, client, onOpenBinding }) {
  const [sentence, setSentence] = useState(draft.sentence);
  const [into, setInto] = useState(draft.into);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const running = useRef(false);
  const needBinding = draft.requiresBinding !== false;
  const missingBinding = needBinding && !draft.actorBinding;
  const confirm = async event => {
    event.preventDefault();
    if (running.current || !available || into === 'constraint' && missingBinding) return;
    running.current = true;
    setBusy(true); setError('');
    client.patch({ sidebarImporting: true });
    try {
      const receipt = await transfer.send({ sentence, into });
      onSuccess(receipt, sentence.trim(), into);
    } catch (failure) { setError(sidebarError(failure)); }
    finally { running.current = false; setBusy(false); client.patch({ sidebarImporting: false }); }
  };
  const hasSentence = Boolean(sentence.trim());
  return <Modal title="带入当前故事" subtitle={draft.sourceKind === 'human_report' ? '核对或润色这句原话，选择如何放进当前故事。' : draft.reading ? '默认填入本轮解读结论，可在下方自由改写后再带入。' : '写下一句看牌后的感悟或回应，原始牌面将自动留档。'} onClose={() => { if (!busy) onClose(); }}>
    <form className="import-form" onSubmit={confirm}>
      <dl className="spirit-import-preview">
        <dt>回应对象</dt><dd>{draft.sourceName || transfer.note?.subject?.display_name || transfer.draw?.subject?.display_name || '当前对象'}</dd>
        <dt>本局角色</dt><dd>{draft.actorBinding?.actor_label || '尚未关联角色'}</dd>
        <dt>生效方式</dt><dd>{into === 'constraint' ? '参与下一次新生成的故事正文（本场有效）' : '仅保存在故事时间线供回看'}</dd>
      </dl>
      {missingBinding && <p className="field-note">尚未关联本局角色，目前可先只留记录。{onOpenBinding && <button type="button" className="text-button" disabled={busy} onClick={onOpenBinding}>去关联游戏角色</button>}</p>}
      {draft.reading?.context && <details className="spirit-import-context"><summary>查看解读时的场景背景</summary><p>{draft.reading.context.visible_text || draft.reading.context.summary || '自由提问'}</p></details>}
      <label><span className="label">要带入的回应内容 <span className="muted">· 可自由改写</span></span><textarea autoFocus aria-label="带入的那句话" placeholder="写下这一场要带入的同伴回应……" value={sentence} disabled={busy} onChange={event => { draft.sentence = event.target.value; setSentence(event.target.value); if (!event.target.value.trim()) { draft.into = 'record'; setInto('record'); } }} /></label>
      <fieldset className="import-destinations" disabled={busy}><legend className="sr-only">带入方式</legend>
        <label className={!hasSentence || missingBinding ? 'import-choice-disabled' : ''}><input type="radio" name="destination" value="constraint" checked={into === 'constraint'} disabled={!hasSentence || missingBinding || busy} onChange={() => { draft.into = 'constraint'; setInto('constraint'); }} /><span>带入本场剧情 <small>交给下一次新叙述，作为该角色的回应依据</small></span></label>
        <label><input type="radio" name="destination" value="record" checked={into === 'record'} disabled={busy} onChange={() => { draft.into = 'record'; setInto('record'); }} /><span>只留时间线记录 <small>保存在手札时间线，不影响后续叙述</small></span></label>
      </fieldset>
      {!hasSentence && <p className="notice" role="status">请先填写一句内容，或选择只留时间线记录。</p>}
      {error && <p className="field-error" role="alert">{error}</p>}
      {!available && !busy && <p className="field-note" role="status">{unavailableReason || '等待当前手札就绪…'}草稿会自动保留。</p>}
      {busy && <p className="field-note" role="status">正在写入手札，请稍候…</p>}
      <div className="dialog-actions"><button type="button" className="button" disabled={busy} onClick={onClose}>取消</button><button type="submit" className="button primary" disabled={busy || !available || into === 'constraint' && missingBinding}>{busy ? '正在保存…' : error || transfer.pending ? '重试带入' : into === 'constraint' ? '确认带入本场' : '保存记录'}</button></div>
    </form>
  </Modal>;
}

function TheaterSignpostImportDialog({ draft, theaterContext, Modal, client, onClose, onSuccess }) {
  const [sentence, setSentence] = useState(draft.sentence || '');
  const [pinned, setPinned] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const running = useRef(false);
  const hasSentence = Boolean(sentence.trim());

  const submit = async event => {
    event.preventDefault();
    if (running.current || !hasSentence || typeof client?.request !== 'function') return;
    const scope = theaterContext?.scope;
    if (!scope?.theater_id || !scope?.branch_id) {
      setError('当前没有打开的小剧场分支。');
      return;
    }
    running.current = true;
    setBusy(true);
    setError('');
    try {
      const res = await client.request('/sillytavern/signposts/companion', {
        theater_id: scope.theater_id,
        branch_id: scope.branch_id,
        scope,
        subject: draft.sourceName || theaterContext.charName || '同伴',
        question: draft.question || '',
        summary: sentence.trim(),
        wants: sentence.trim(),
        symbols_fold: draft.symbolsFold || '',
        pinned,
      });
      onSuccess(res, sentence.trim(), pinned);
    } catch (failure) {
      setError(sidebarError(failure));
    } finally {
      running.current = false;
      setBusy(false);
    }
  };

  return <Modal title="带入桌前路标" subtitle="将这一拍祂的留话或解读要点挂入小剧场右栏「SIGNPOSTS · 桌前路标」。" onClose={() => { if (!busy) onClose(); }}>
    <form className="import-form" onSubmit={submit}>
      <dl className="spirit-import-preview">
        <dt>回应对象</dt><dd>{draft.sourceName || theaterContext?.charName || '当前对象'}</dd>
        <dt>目标剧场</dt><dd>{theaterContext?.title || '当前小剧场'} · #{String(theaterContext?.beatNum || 0).padStart(3, '0')}</dd>
        <dt>留存方式</dt><dd>{pinned ? '钉住常驻（随本分支持续有效，可随时撤下）' : '本拍待消（参与下一拍续写后自动收起）'}</dd>
      </dl>
      <label>
        <span className="label">挂上桌的留话或意图摘要 <span className="muted">· 可自由改写</span></span>
        <textarea autoFocus aria-label="带入桌前路标的内容" placeholder="写下要挂在小剧场右栏的留话征兆或态度分寸……" value={sentence} disabled={busy} onChange={event => setSentence(event.target.value)} />
      </label>
      <label className="setup-check">
        <input type="checkbox" checked={pinned} disabled={busy} onChange={event => setPinned(event.target.checked)} />
        <span>钉住常驻于本分支右栏（不勾选则仅下一拍待消）</span>
      </label>
      {error && <p className="field-error" role="alert">{error}</p>}
      <div className="dialog-actions">
        <button type="button" className="button" disabled={busy} onClick={onClose}>取消</button>
        <button type="submit" className="button primary" disabled={busy || !hasSentence}>{busy ? '正在挂入…' : '［ 确认带入桌前路标 ▸ ］'}</button>
      </div>
    </form>
  </Modal>;
}

function hasYinCupDraw(items = []) {
  return Array.isArray(items) && items.some(item => item?.status === 'completed'
    && item?.tool === 'jiaobei'
    && (item?.raw?.result === 'YIN_CUP'
      || item?.raw?.code === 'YIN_CUP'
      || String(item?.raw?.result_cn || item?.formatted || '').includes('阴杯')));
}

function RoundResultCard({
  round, isCurrentRound = false, canImport, importReason, ready, busy, copying, copied,
  onReadRound, onOpenThread, onCopyRound, openImport, sessionExtraActions = null,
  client = null, notify = null, theaterContext = null, onOpenTheaterImport = null,
}) {
  const [yinBusy, setYinBusy] = useState(false);
  const [yinErr, setYinErr] = useState('');
  const [yinOmen, setYinOmen] = useState(null);
  const primaryEntry = round.entries.at(-1);
  const items = round.items || [];
  const hasCompleted = items.some(item => item.status === 'completed');
  const noneCompleted = items.length > 0 && items.every(item => item.status !== 'completed');
  const legacyReadOnly = round.entries.every(entry => entry.group.legacy_read_only);
  const tarotItem = items.find(item => item.tool === 'tarot' && item.status === 'completed');
  const tarotCards = tarotItem?.raw?.cards || null;
  const copyKey = round.id;
  const readingSummary = round.readingSummary || { state: 'idle', thread: null };
  const yinCupDetected = hasYinCupDraw(items);
  const isTheaterBranch = Boolean(theaterContext?.scope?.theater_id && typeof client?.request === 'function');

  const downgradeToOmen = async () => {
    if (yinBusy) return;
    if (!isTheaterBranch && !client?.castWorldOmen) return;
    setYinBusy(true);
    setYinErr('');
    try {
      const intent = cleanQuestion(round.question);
      if (isTheaterBranch) {
        const res = await client.request('/sillytavern/signposts/omen', {
          theater_id: theaterContext.scope.theater_id,
          branch_id: theaterContext.scope.branch_id,
          scope: theaterContext.scope,
          intent: intent && intent !== '自由提问' ? intent : '刚才的求问掷出阴杯，请周围现场给出侧面风声',
          context_note: theaterContext.situation || '',
          downgraded_from: 'spirit_yin_cup',
          auto_import: true,
        });
        const item = res?.item || res || {};
        setYinOmen({
          omen: item.summary || item.omen || res?.omen || '',
          sign: item.sign || res?.sign || '',
          symbols_fold: item.symbols_fold || res?.symbols_fold || '',
          theater_imported: true,
        });
        void Promise.resolve(theaterContext.onRefreshTheater?.()).catch(() => {});
        notify?.('阴杯已转为本场风声，挂入小剧场桌前路标');
      } else {
        const res = await client.castWorldOmen({
          intent: intent && intent !== '自由提问' ? intent : '刚才的求问掷出阴杯，请求周围世界给出侧面外应',
          context_note: primaryEntry?.context?.visible_text || primaryEntry?.context?.prose || '',
          downgraded_from: 'spirit_yin_cup',
          auto_import: true,
        });
        setYinOmen(res);
        notify?.('阴杯已转置为世界外应并带入下一拍场景');
      }
    } catch (failure) {
      setYinErr(failure?.message || (isTheaterBranch ? '转为本场风声失败，请稍后重试。' : '转为世界外应失败，请稍后重试。'));
    } finally {
      setYinBusy(false);
    }
  };

  return <article className={'spirit-round-card' + (isCurrentRound ? ' is-current' : ' is-archive')} data-draw-id={primaryEntry.group.draw_id}>
    <header className="spirit-round-head">
      <strong className="draw-question">{cleanQuestion(round.question)}</strong>
      {round.ts && <time>{formatArchiveTime(round.ts)}</time>}
    </header>
    {round.presetSnapshots.map((snap, idx) => (
      <details className="spirit-preset-record" key={`${snapshotKey(snap)}-${idx}`}>
        <summary>使用牌阵：{snap.name}（{snap.positions.length}位）</summary>
        <ol>{snap.positions.map((p, n) => <li key={n}>{p.label}{p.tags?.length > 0 && ` · ${p.tags.join('、')}`}</li>)}</ol>
      </details>
    ))}
    <div className="spirit-round-items">
      {items.map((item, index) => SpiritCard ? (
        <SpiritCard key={`${item.tool || 'item'}-${index}`} item={item} tarotCards={tarotCards} showHeader={items.length > 1 || item.tool !== 'supplement'} hideSpreadName={round.presetSnapshots.length > 0} />
      ) : item.status === 'completed' ? (
        <pre className="spirit-raw-text" key={index}>{item.formatted || (item.raw?.cards || []).map(card => card.position_label + '：' + card.card + ' ' + card.orientation).join('\n')}</pre>
      ) : (
        <p className={item.status === 'skipped' ? 'side-preset' : 'side-error'} key={index}>{item.formatted || item.reason || (item.error ? sidebarError(item) : '这次抽取未完成，原记录保留。')}</p>
      ))}
    </div>
    {round.errors.map((err, idx) => <p className="side-error" key={idx}>{sidebarError(err)}</p>)}
    {round.receipts.map(({ receipt, into, sentence }) => (
      <div className="receipt" key={receipt.symbol_imported_event_id}>
        <strong>{receipt.effect === 'scene_constraint' || into === 'constraint' ? `已带入本场${receipt.target?.actor_label ? ` · ${receipt.target.actor_label}` : ''}` : '已留记录'}</strong>
        {sentence && <p>{sentence}</p>}
        {receipt.sidebar_receipt_pending && <p>本场已收到，回执同步中。</p>}
      </div>
    ))}

    {readingSummary.state === 'active' && (
      <div className="spirit-round-reading-banner is-running" role="status">
        <span className="spirit-badge is-running">⏳ AI 正在后台推演这组牌面…</span>
        <small>关窗或收起侧栏均不影响进度，完成后自动提示</small>
      </div>
    )}
    {readingSummary.state === 'completed' && (
      <div className="spirit-round-reading-banner is-done">
        <div className="spirit-banner-top">
          <span className="spirit-badge is-done">✓ 已生成 AI 解读{readingSummary.turnCount > 1 ? ` · ${readingSummary.turnCount} 轮` : ''}</span>
        </div>
        {readingSummary.preview && <p className="spirit-banner-preview">{readingSummary.preview}</p>}
      </div>
    )}
    {readingSummary.state === 'failed' && (
      <div className="spirit-round-reading-banner is-warn" role="status">
        <span className="spirit-badge is-warn">⚠ 上次推演未完成</span>
        <small>{readingSummary.canRevalidate ? '已有完整模型回复，点下方即可免重跑核验恢复' : '可点下方打开原记录恢复或重试'}</small>
      </div>
    )}

    <div className="spirit-round-actions">
      {readingSummary.state === 'active' ? (
        <button type="button" className="button primary small" onClick={() => onOpenThread(readingSummary.thread)} disabled={!ready}>查看推演进度…</button>
      ) : readingSummary.state === 'completed' ? (
        <button type="button" className="button primary small" onClick={() => onOpenThread(readingSummary.thread)} disabled={!ready}>查看 / 追问 AI 解读</button>
      ) : readingSummary.state === 'failed' ? (
        <button type="button" className="button primary small" onClick={() => onOpenThread(readingSummary.thread)} disabled={!ready}>
          {readingSummary.canRevalidate ? '核验恢复上次解读…' : '恢复上次解读…'}
        </button>
      ) : (
        <button type="button" className="button primary small" onClick={() => onReadRound(round)} disabled={busy || !ready || !hasCompleted}>AI 解读这一组</button>
      )}
      <button type="button" className="button ghost small" onClick={() => onCopyRound(round)} disabled={copying !== null || (!hasCompleted && !primaryEntry.group.formatted)}>
        {copying === copyKey ? '正在复制…' : copied === copyKey ? '已复制' : '复制全部符号'}
      </button>
      {isTheaterBranch && onOpenTheaterImport && (
        <button
          type="button"
          className="button small stone-clasp-btn is-strong"
          disabled={busy || !ready || (!hasCompleted && readingSummary.state !== 'completed')}
          onClick={() => onOpenTheaterImport(round)}
        >
          ［ 带入桌前路标 ▸ ］
        </button>
      )}
      {yinCupDetected && (isTheaterBranch || typeof client?.castWorldOmen === 'function') && (
        <button type="button" className="button small" disabled={yinBusy || !ready} onClick={() => void downgradeToOmen()}>
          {yinBusy ? '感应风声中…' : isTheaterBranch ? '［ 阴杯未现 · 转为本场风声 ］' : '🌫️ 阴杯未现身 · 转为世界外应'}
        </button>
      )}
    </div>
    {yinErr && <p className="side-error" role="alert">{yinErr}</p>}
    {yinOmen && (
      <div className="spirit-yin-downgrade">
        <p className="oracle-omen-prose">{yinOmen.omen}</p>
        {yinOmen.sign && <blockquote className="oracle-sign-quote">{yinOmen.sign}</blockquote>}
        {(yinOmen.theater_imported || yinOmen.import_receipt?.constraint_id) && (
          <span className="oracle-ok-tag">{yinOmen.theater_imported ? '✓ 已挂入小剧场桌前路标' : '✓ 已作为世界外应带入下一拍场景'}</span>
        )}
        {yinOmen.symbols_fold && (
          <details className="oracle-fold-details">
            <summary>外应符号抽取（点开核对）</summary>
            <pre className="oracle-fold-raw">{yinOmen.symbols_fold}</pre>
          </details>
        )}
      </div>
    )}

    <details className="spirit-more-actions">
      <summary>更多操作（手写感悟带入{readingSummary.thread ? ' / 重开解读' : ''}{sessionExtraActions ? ' / 记手记 / 导出 / 新开一页' : ''}）</summary>
      <div className="spirit-packet-actions">
        <button type="button" onClick={() => openImport(primaryEntry)} disabled={!canImport || legacyReadOnly || noneCompleted} title={importReason || ''}>
          <span>手写牌面感悟</span>带入…
        </button>
        {readingSummary.thread && (
          <button type="button" onClick={() => onReadRound(round)} disabled={busy || !ready || !hasCompleted}>重新开一轮解读…</button>
        )}
        {sessionExtraActions}
      </div>
    </details>
  </article>;
}

export function Sidebar(props) {
  const [subjects, setSubjects] = useState([{ ...sidebarSubject, source_kind: 'configured_profile', can_draw: true, can_report: true }]);
  const [selection, setSelection] = useState(subjects[0]);
  const drafts = useRef(new Map()), composerDrafts = useRef(new Map()), transferDrafts = useRef(new Map());
  const settingsDrafts = useRef({ binding: null, wordcards: new Map() });
  const targetKey = JSON.stringify(gameTarget(props.state));
  const initialSelection = useRef(true);
  const acceptStatus = value => { if (Array.isArray(value?.response_subjects)) {
    setSubjects(value.response_subjects);
    if (initialSelection.current) {
      initialSelection.current = false;
      setSelection(current => value.response_subjects.some(row => subjectKeyOf(row) === subjectKeyOf(current)) ? current
        : value.response_subjects.find(row => row.source_kind === 'configured_profile' && row.subject_id === value.subject?.subject_id) || value.response_subjects[0] || current);
    }
  } };
  useEffect(() => {
    if (props.visible === false || props.state.endpoint.status !== 'ready' || !props.host?.sidebar?.status) return;
    let cancelled = false;
    props.host.sidebar.status().then(checked).then(value => { if (!cancelled) acceptStatus(value); }).catch(() => {});
    return () => { cancelled = true; };
  }, [props.visible, props.state.endpoint.status, targetKey]);
  const key = subjectKeyOf(selection);
  const selected = subjects.find(subject => subjectKeyOf(subject) === key);
  const options = selected ? subjects : [...subjects, { ...selection, can_report: false, can_draw: false }];
  const subject = selected || options.at(-1);
  return <CompanionSidebar key={key} {...props} subject={subject} subjects={options} drafts={drafts} composerDrafts={composerDrafts} transferDrafts={transferDrafts} settingsDrafts={settingsDrafts}
    onSelectSubject={value => { const next = options.find(item => subjectKeyOf(item) === value); if (next) setSelection(next); }} onStatus={acceptStatus} />;
}

const buildHumanContext = (gameState, narration = null) => {
  if (!gameState?.game) return null;
  const raw = askContext(gameState, narration, { humanize: true });
  return raw ? {
    ...raw,
    situation: raw.human_situation || raw.situation,
    question: raw.human_question || cleanQuestion(raw.question),
  } : null;
};

const normalizeSuppliedContext = supplied => supplied ? {
  ...supplied,
  situation: supplied.human_situation || supplied.situation,
  question: supplied.human_question || cleanQuestion(supplied.question),
} : null;

function CompanionSidebar({ state, client, host, Modal, Icon, notify, askRequest, onImported, visible = true, onClose, onOpenModels,
  activeView = '', sillyTavernController = null,
  subject, subjects, onSelectSubject, onStatus, drafts, composerDrafts, settingsDrafts, transferDrafts = { current: new Map() } }) {
  const spreadController = useRef(null);
  if (!spreadController.current && typeof SpreadController === 'function' && host?.spreads) spreadController.current = new SpreadController(host);
  const [selectedSpread, setSelectedSpread] = useState(null);
  const subjectKey = subjectKeyOf(subject);
  const initialSourceId = drawSubjectFor(subject, null)?.subject_id || 'default';
  const savedComposer = composerDrafts.current.get(subjectKey);
  const [mode, setMode] = useState(savedComposer?.mode || (subject.can_draw ? (state.game ? 'ask' : 'free') : 'history'));
  const [context, setContext] = useState(() => savedComposer?.context || buildHumanContext(state));
  const [question, setQuestion] = useState(() => savedComposer?.question || context?.question || '');
  const [contextNote, setContextNote] = useState(savedComposer?.contextNote || '');
  const [entries, setEntries] = useState([]);
  const [threads, setThreads] = useState([]);
  const [sessions, setSessions] = useState([]);
  const [session, setSession] = useState(null);
  const [status, setStatus] = useState(null);
  const [busy, setBusy] = useState(false);
  const [reportBusy, setReportBusy] = useState(false);
  const [loading, setLoading] = useState(Boolean(host?.sidebar?.status));
  const [error, setError] = useState('');
  const [stopped, setStopped] = useState(false);
  const [copying, setCopying] = useState(null);
  const [copied, setCopied] = useState(null);
  const [manualCopy, setManualCopy] = useState(null);
  const [importForm, setImportForm] = useState(null);
  const [reading, setReading] = useState(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsSection, setSettingsSection] = useState('overview');
  const [drawPickerOpen, setDrawPickerOpen] = useState(false);
  const [selectedTools, setSelectedTools] = useState(() => savedComposer?.selectedTools || loadSavedTools(initialSourceId));
  const [drawBatch, setDrawBatch] = useState(savedComposer?.drawBatch || null);
  const batchRef = useRef(unfinishedDrawBatch(savedComposer?.drawBatch));
  const [historySession, setHistorySession] = useState('');
  const [stSnap, setStSnap] = useState(() => sillyTavernController?.getSnapshot?.() || null);
  const [theaterImportDraft, setTheaterImportDraft] = useState(null);
  const [theaterAttachContext, setTheaterAttachContext] = useState(true);
  useEffect(() => {
    if (!sillyTavernController?.subscribe) { setStSnap(null); return undefined; }
    setStSnap(sillyTavernController.getSnapshot());
    return sillyTavernController.subscribe(() => setStSnap(sillyTavernController.getSnapshot()));
  }, [sillyTavernController]);

  const theaterContext = (() => {
    if (activeView !== 'sillytavern' || !stSnap?.view?.scope?.theater_id) return null;
    const stView = stSnap.view;
    const charName = stView.selection?.mapping?.character_name || stView.title || '当前角色';
    const userName = stSnap.userProfile?.user_name || stView.selection?.mapping?.user_name || '你';
    const beatNum = stView.message_total || (stView.messages?.length || 0);
    const recent = (stView.messages || [])
      .filter(msg => msg && !msg.hidden && String(msg.text || '').trim())
      .slice(-4)
      .map(msg => {
        const speaker = msg.name || (msg.role === 'user' ? userName : charName);
        const clean = String(msg.text || '')
          .replace(/<-[A-Z0-9_]+->[\s\S]*?(?:<-\/[A-Z0-9_]+->|$)/gi, '')
          .replace(/\s+/g, ' ')
          .trim();
        return { speaker, clean: clean.slice(0, 260) };
      });
    const latestQuote = recent.at(-1)?.clean || '';
    const situation = [
      `【小剧场】《${stView.title || '未命名'}》 · 角色：${charName} · 第 #${String(beatNum).padStart(3, '0')} 拍`,
      ...recent.map(row => `${row.speaker}：${row.clean}`),
    ].join('\n');
    return {
      scope: stView.scope,
      title: stView.title || '小剧场',
      charName,
      beatNum,
      latestQuote,
      situation,
      onRefreshTheater: () => sillyTavernController?.refresh?.(),
    };
  })();
  const isTheaterMode = Boolean(theaterContext);
  const questionRef = useRef(null);
  const edited = useRef(Boolean(savedComposer));
  const pendingDraw = useRef(null);
  const notifiedJobsRef = useRef(new Set());
  const importDrafts = useRef(transferDrafts.current.get(subjectKey) || new Map());
  transferDrafts.current.set(subjectKey, importDrafts.current);
  const running = useRef(false);
  const previousScope = useRef(savedComposer?.scope || '');
  const refreshEpoch = useRef(0);
  const alive = useRef(true);
  const autoOpened = useRef('');
  const composer = useRef(null);
  useEffect(() => () => { composerDrafts.current.set(subjectKey, composer.current); }, []);
  const projectionKey = JSON.stringify(gameTarget(state));
  composer.current = { mode, context, question, contextNote, selectedTools, drawBatch, scope: projectionKey };
  const lastNarration = deriveSession(state.events).latestNarration?.event_id;
  const canImportGame = Boolean(state.game && state.endpoint.status === 'ready' && state.connected && !state.loading && !state.readOnly
    && !state.call && !state.submitting && !state.sidebarImporting && !state.recovery && !state.openFailure);
  const canImport = isTheaterMode ? state.endpoint.status === 'ready' : canImportGame;
  const symbolSessions = sessions.filter(item => item.origin?.kind !== 'human_report');
  const currentSessionId = session?.sidebar_session_id || (subject.can_draw ? status?.active_session_id : null) || symbolSessions.findLast(item => item.status === 'OPEN')?.sidebar_session_id;
  const hasStatusApi = Boolean(host?.sidebar?.status);
  const ready = state.endpoint.status === 'ready' && Boolean(host?.sidebar);
  const channel = status?.channel;
  const protectedChannel = channel?.protected || Boolean(channel?.profile_id);
  const sealed = protectedChannel && channel?.state !== 'HELD';
  const drawReason = hasStatusApi ? symbolDrawBlock({ ready, loading, busy, stopped, sealed, subject, channel, available: status?.tools }) : '';
  const importReason = sidebarImportBlock(state);
  const sourceSubject = drawSubjectFor(subject, status);
  const hasSymbolSource = subject.source_kind === 'configured_profile' || Boolean(subject.draw_subject_id);
  const currentBinding = importActorBinding(sourceSubject, status, gameTarget(state));
  const openSettings = section => { setSettingsSection(section || 'overview'); setSettingsOpen(true); };

  const persistSelectedTools = nextList => {
    const ordered = spiritTools.filter(tool => nextList.includes(tool.id)).map(tool => tool.id);
    setSelectedTools(ordered);
    if (ordered.length) saveSavedTools(sourceSubject?.subject_id || initialSourceId, ordered);
    return ordered;
  };

  const currentEntries = entries.filter(entry => entry.entry?.source_kind === 'human_report' || !currentSessionId || (entry.group?.sidebar_session_id || entry.entry?.sidebar_session_id) === currentSessionId);
  const pendingBatch = unfinishedDrawBatch(drawBatch);
  const drawActionReason = pendingBatch ? !ready ? '本地工具暂未连接，连接恢复后可继续。'
    : loading ? '正在读取记录，请稍候…' : busy ? '正在处理抽取…' : '' : drawReason;
  const latestTarot = currentEntries.filter(entry => entry.kind === 'draw' && !entry.group.is_packet).flatMap(entry => entry.group.items || []).findLast(item => item.tool === 'tarot' && item.status === 'completed');
  const supplementEligible = Boolean(latestTarot?.raw?.miracle_positions?.length);

  const toolReasonFor = (tool, currentSelected = selectedTools) => {
    const row = status?.tools?.find(item => item.id === tool.id);
    if (row?.available === false) return row.detail || row.reason || '资料未就绪';
    if (tool.id === 'supplement' && !supplementEligible && !currentSelected.includes('tarot')) return '先点选「塔罗六位」或已有奇迹牌结果后可一并补抽';
    return '';
  };
  const effectiveSelectedTools = spiritTools
    .filter(tool => selectedTools.includes(tool.id) && !toolReasonFor(tool, selectedTools))
    .map(tool => tool.id);

  const toggleChip = toolId => {
    if (busy || Boolean(pendingBatch)) return;
    const isChecked = selectedTools.includes(toolId);
    let next = isChecked ? selectedTools.filter(id => id !== toolId) : [...selectedTools, toolId];
    if (toolId === 'tarot' && isChecked && !supplementEligible) next = next.filter(id => id !== 'supplement');
    persistSelectedTools(next);
  };

  const currentRounds = groupDrawRounds(currentEntries, entries, threads);
  const latestRound = mode === 'history' ? null : currentRounds.at(-1) || null;
  const archiveSourceEntries = mode === 'history'
    ? entries.filter(entry => !historySession || (entry.group?.sidebar_session_id || entry.entry?.sidebar_session_id) === historySession)
    : entries;
  const allArchiveRounds = groupDrawRounds(archiveSourceEntries, entries, threads);
  const archiveRounds = latestRound ? allArchiveRounds.filter(item => item.id !== latestRound.id) : allArchiveRounds;
  const archiveThreads = mode === 'history'
    ? threads.filter(thread => !historySession || thread.sidebar_session_id === historySession)
    : threads;
  const archiveNotes = archiveSourceEntries.filter(entry => entry.kind === 'note');
  const hasCurrentCompleted = Boolean(latestRound?.items?.some(item => item.status === 'completed'));

  const refresh = async () => {
    if (!host?.sidebar?.status || !host?.sidebar?.history) return null;
    const epoch = ++refreshEpoch.current;
    const nextStatus = checked(await host.sidebar.status());
    const currentSubject = nextStatus.response_subjects?.find(row => subjectKeyOf(row) === subjectKey) || subject;
    const source = drawSubjectFor(currentSubject, nextStatus);
    const historySubjects = [currentSubject, ...(currentSubject.draw_subject_id && source.subject_id !== currentSubject.subject_id ? [source] : [])];
    const histories = await Promise.all(historySubjects.map(value => host.sidebar.history({ subject_id: value.subject_id }).then(checked)));
    if (!alive.current || epoch !== refreshEpoch.current) return null;
    const scopedHistories = histories.map((value, index) => scopedHistory(value, historySubjects[index]));
    const history = { sessions: scopedHistories.flatMap(value => value.sessions || []), groups: scopedHistories.flatMap(value => value.groups || []),
      notes: scopedHistories.flatMap(value => value.notes || []), threads: scopedHistories.flatMap(value => value.threads || []) };
    onStatus(nextStatus);
    setStatus(nextStatus); setSessions(history.sessions || []); setEntries(historyEntries(history)); setThreads(history.threads || []);
    const opened = (history.sessions || []).findLast(item => item.origin?.kind !== 'human_report' && ['OPEN', 'STOPPED'].includes(item.status));
    setSession(opened || null); setStopped(opened?.status === 'STOPPED');
    return nextStatus;
  };
  useEffect(() => { alive.current = true; return () => { alive.current = false; refreshEpoch.current++; }; }, []);
  useEffect(() => {
    if (!visible) return;
    if (!ready || !host?.sidebar?.status) { setLoading(false); return; }
    let cancelled = false;
    setLoading(true);
    refresh().then(async next => {
      if (cancelled || !next) return;
      const startupKey = String(state.endpoint.port) + '/' + String(state.endpoint.token);
      if (subject.can_draw && next.channel?.state === 'HELD' && !next.active_session_id && autoOpened.current !== startupKey) {
        autoOpened.current = startupKey;
        checked(await host.sidebar.openSession({ subject: drawSubjectFor(subject, next), origin: { kind: 'free' } }));
        if (!cancelled) await refresh();
      }
    }).catch(failure => { if (!cancelled) setError(sidebarError(failure)); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [visible, state.endpoint.status, state.endpoint.port, state.endpoint.token]);

  // Sidebar-level background polling for active AI reading jobs (survives closing SpiritReading modal or collapsing sidebar)
  const activeJobIdsKey = threads
    .flatMap(thread => (thread.turns || []).filter(turn => isReadingActive(turn) && turn.job_id).map(turn => turn.job_id))
    .join('|');
  useEffect(() => {
    if (!activeJobIdsKey || !ready || !host?.sidebar?.readStatus) return;
    const jobIds = activeJobIdsKey.split('|').filter(Boolean);
    let cancelled = false, timer;
    const pollActive = async () => {
      let finishedAny = false;
      for (const jobId of jobIds) {
        try {
          const result = checked(await host.sidebar.readStatus(jobId));
          if (cancelled || !alive.current) return;
          if (result.thread) {
            setThreads(current => [...current.filter(item => item.thread_id !== result.thread.thread_id), result.thread]);
          }
          if (!isReadingActive(result)) {
            finishedAny = true;
            if (!notifiedJobsRef.current.has(jobId)) {
              notifiedJobsRef.current.add(jobId);
              if (result.status === 'completed' || result.turn?.status === 'completed') {
                notify('AI 占卜解读已完成，点击即可查看');
              }
            }
          }
        } catch { /* retry on next tick */ }
      }
      if (cancelled || !alive.current) return;
      if (finishedAny) void refresh().catch(() => {});
      else timer = setTimeout(pollActive, 1200);
    };
    timer = setTimeout(pollActive, 1200);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [activeJobIdsKey, ready]);

  const selectAsk = supplied => {
    const next = supplied ? normalizeSuppliedContext(supplied) : buildHumanContext(state);
    setMode(next ? 'ask' : 'free'); setContext(next); setQuestion(next?.question || '');
    edited.current = false; questionRef.current?.focus();
  };
  useEffect(() => {
    const changed = previousScope.current !== projectionKey;
    previousScope.current = projectionKey;
    if (mode !== 'history' && (changed || !context?.anchored_field && !edited.current)) {
      const next = buildHumanContext(state);
      setContext(next);
      if (next && mode === 'free' && changed) setMode('ask');
      if (!edited.current || changed) setQuestion(next?.question || '');
      edited.current = false;
    }
  }, [projectionKey, lastNarration]);
  useEffect(() => { if (askRequest && subject.can_draw) selectAsk(askRequest.context); }, [askRequest]);
  useEffect(() => {
    if (visible && ready) void refresh().catch(failure => setError(sidebarError(failure)));
  }, [projectionKey, askRequest]);
  useEffect(() => {
    if (!importForm) return;
    const target = importForm.transfer.target;
    const changedGame = state.game?.game_id !== target.game_id;
    const changedBranch = state.game?.branch_id && state.game.branch_id !== target.branch_id;
    const changedScene = !state.loading && state.connected && state.endpoint.status === 'ready'
      && JSON.stringify(gameTarget(state)) !== JSON.stringify(target);
    if (changedGame || changedBranch || changedScene) { setImportForm(null); notify('手札或场景已变化，带入窗已收起。'); }
  }, [projectionKey, state.endpoint.status, state.endpoint.port, state.endpoint.token, state.loading, state.events]);

  const ensureSession = async () => {
    if (!subject.can_draw) throw new Error('当前对象尚未配置占卜资料，可先手动转述原话。');
    if (currentSessionId && !stopped) return { sidebar_session_id: currentSessionId };
    if (!host?.sidebar?.openSession) return { sidebar_session_id: currentSessionId || 'default' };
    const value = checked(await host.sidebar.openSession({ subject: sourceSubject, origin: { kind: mode === 'ask' && state.game ? 'game_ask' : 'free' } }));
    setSession(value); return value;
  };
  const draw = async (selection = 'tarot') => {
    if (running.current || stopped || sealed || !host?.sidebar?.draw || (hasStatusApi && (!ready || loading))) return;
    if (!batchRef.current && drawReason) { setError(drawReason); return; }
    const requested = typeof selection === 'string' ? [selection] : selection;
    if (!batchRef.current && requested?.includes('tarot') && host?.spreads && !selectedSpread) { setError('请先选择塔罗牌阵。'); return; }
    running.current = true; setBusy(true); setError('');
    const useSceneContext = isTheaterMode ? theaterAttachContext : (mode === 'ask' && Boolean(state.game));
    const effectiveSituation = isTheaterMode
      ? (useSceneContext ? theaterContext?.situation || null : null)
      : (useSceneContext ? context?.situation || null : null);
    try {
      if (!batchRef.current) {
        const tools = spiritTools.filter(tool => requested?.includes(tool.id)).map(tool => tool.id);
        if (!tools.length) throw new Error('请至少选择一种占卜方式。');
        const opened = await ensureSession();
        batchRef.current = { items: tools.map(tool => ({ tool, phase: 'pending', payload: {
          request_id: requestId(), subject_id: sourceSubject.subject_id,
          sidebar_session_id: opened.sidebar_session_id, tool, question: question.trim(),
          ...(tool === 'tarot' ? host?.spreads ? { preset: selectSpread(selectedSpread) } : { preset_id: 'lite_six' } : {}),
          situation: effectiveSituation,
          ask_ref: !isTheaterMode && useSceneContext ? context?.ask_id || null : null,
          asked_at: !isTheaterMode && useSceneContext ? context?.asked_at || null : null,
          ...(!isTheaterMode && useSceneContext && context?.anchored_field ? { anchored_field: context.anchored_field } : {}),
        } })) };
        persistSelectedTools(tools);
      }
      const batch = batchRef.current;
      setDrawPickerOpen(false); setDrawBatch({ ...batch, items: [...batch.items] });
      for (const item of batch.items) {
        if (item.phase === 'completed' || item.phase === 'not_executed') continue;
        pendingDraw.current = item.payload;
        try {
          const group = checked(await host.sidebar.draw(item.payload));
          item.phase = group.session_status === 'STOPPED' ? 'stopped' : 'completed';
          setEntries(current => current.some(entry => entry.kind === 'draw' && entryId(entry.group) === entryId(group)) ? current
            : [...current, { kind: 'draw', group, askedAt: group.asked_at || item.payload.asked_at, receipts: [], ts: group.created_at }]);
          pendingDraw.current = null;
          if (group.session_status === 'STOPPED') {
            setStopped(true); batch.items.forEach(next => { if (next.phase === 'pending') next.phase = 'not_executed'; });
            break;
          }
        } catch (failure) {
          item.error = sidebarError(failure);
          if (drawWasRejected(failure)) {
            item.phase = 'rejected';
            batch.items.forEach(next => { if (next.phase === 'pending') next.phase = 'not_executed'; });
            persistSelectedTools(batch.items.filter(next => ['rejected', 'not_executed'].includes(next.phase)).map(next => next.tool));
            batchRef.current = null; pendingDraw.current = null;
          } else item.phase = 'unknown';
          setDrawBatch({ ...batch, items: [...batch.items] });
          throw failure;
        }
        setDrawBatch({ ...batch, items: [...batch.items] });
      }
      batchRef.current = null; setDrawBatch(null);
      notify(batch.items.some(item => item.phase === 'stopped') ? '本次抽取已暂停，已有牌面已保留。' : '牌面已抽出');
      await refresh();
    } catch (failure) { setError(sidebarError(failure)); }
    finally { running.current = false; setBusy(false); }
  };
  const note = async () => {
    if (running.current || !question.trim() || stopped) return;
    running.current = true; setBusy(true); setError('');
    try {
      const opened = await ensureSession();
      const text = question.trim();
      const entry = checked(await host.sidebar.note({ subject_id: sourceSubject.subject_id, sidebar_session_id: opened.sidebar_session_id, text, request_id: requestId() }));
      setEntries(current => [...current, { kind: 'note', entry, text, ts: entry.ts }]); await refresh(); notify('手记已保存');
    } catch (failure) { setError(sidebarError(failure)); }
    finally { running.current = false; setBusy(false); }
  };
  const reopen = async () => {
    if (running.current) return;
    running.current = true; setBusy(true); setError('');
    try {
      if (currentSessionId && host?.sidebar?.closeSession) checked(await host.sidebar.closeSession({ subject_id: sourceSubject.subject_id, sidebar_session_id: currentSessionId }));
      setSession(null); setStopped(false);
      if (host?.sidebar?.openSession) {
        const value = checked(await host.sidebar.openSession({ subject: sourceSubject, origin: { kind: mode === 'ask' && state.game ? 'game_ask' : 'free' } }));
        setSession(value);
      }
      pendingDraw.current = null; batchRef.current = null; setDrawBatch(null); await refresh(); notify('已开启新的一页');
    } catch (failure) { setError(sidebarError(failure)); }
    finally { running.current = false; setBusy(false); }
  };
  const closeSession = async () => {
    if (running.current) return;
    running.current = true; setBusy(true); setError('');
    try { checked(await host.sidebar.closeSession({ subject_id: sourceSubject.subject_id, sidebar_session_id: currentSessionId })); setSession(null); await refresh(); notify('本轮记录已归档'); }
    catch (failure) { setError(sidebarError(failure)); }
    finally { running.current = false; setBusy(false); }
  };
  const changeChannel = async () => {
    if (running.current) return;
    running.current = true; setBusy(true); setError('');
    try { checked(await host.sidebar.channel({ state: channel?.state === 'HELD' ? 'SEALED' : 'HELD' })); await refresh(); }
    catch (failure) { setError(sidebarError(failure)); }
    finally { running.current = false; setBusy(false); }
  };
  const copy = async (group, copyKeyOverride = null) => {
    const id = copyKeyOverride || entryId(group); setCopying(id); setCopied(null); setError('');
    try {
      const result = await copyDraw(host, group);
      if (result.copied) { setCopied(id); notify('已复制符号文本'); } else setManualCopy(result.text);
    } catch (failure) { setError(sidebarError(failure)); }
    finally { setCopying(null); }
  };
  const collectPacket = async (action = 'read', copyKeyOverride = null) => {
    if (running.current || !host?.sidebar?.packet) return;
    running.current = true; setBusy(true); setError('');
    try {
      const value = checked(await host.sidebar.packet({ subject_id: sourceSubject.subject_id, ...(currentSessionId ? { sidebar_session_id: currentSessionId } : {}) }));
      if (!value.items?.some(item => item.status === 'completed')) { notify('还没有可解读或导出的牌面结果。'); return; }
      if (value.is_packet && value.draw_id) {
        setEntries(current => current.some(entry => entry.kind === 'draw' && entryId(entry.group) === entryId(value))
          ? current
          : [...current, { kind: 'draw', group: value, askedAt: value.asked_at, receipts: [], ts: value.created_at }]);
      }
      if (action === 'copy') await copy(value, copyKeyOverride);
      else if (action === 'read') openReading(value);
      else if (action === 'export') { const result = checked(await host.sidebar.export(value)); if (!result.cancelled) notify('符号文本已导出'); }
    } catch (failure) { setError(sidebarError(failure)); }
    finally { running.current = false; setBusy(false); }
  };
  const openReading = value => {
    if (isTheaterMode) {
      const attachTheater = theaterAttachContext;
      const thContext = attachTheater && theaterContext?.situation
        ? { visible_text: theaterContext.situation, prose: theaterContext.situation, summary: `${theaterContext.title} · ${theaterContext.charName}` }
        : null;
      const extraNote = [attachTheater ? theaterContext?.situation : '', contextNote].filter(Boolean).join('\n\n');
      setReading({ packet: value, thread: null, context: thContext, target: null, askedAt: null, contextMode: 'free', contextNote: extraNote });
      return;
    }
    const useScene = mode === 'ask' && Boolean(state.game);
    setReading({ packet: value, thread: null, context: useScene ? context : null, target: useScene ? gameTarget(client.getSnapshot()) : null,
      askedAt: useScene ? context?.asked_at || null : null, contextMode: useScene ? 'game' : 'free', contextNote });
  };
  const handleReadRound = round => {
    const isLatestSessionRound = latestRound && round.id === latestRound.id && round.sessionId === currentSessionId;
    if (isLatestSessionRound && round.entries.length > 1 && host?.sidebar?.packet) {
      void collectPacket('read');
      return;
    }
    openReading(round.entries.at(-1).group);
  };
  const handleCopyRound = async round => {
    const isLatestSessionRound = latestRound && round.id === latestRound.id && round.sessionId === currentSessionId;
    if (isLatestSessionRound && round.entries.length > 1 && host?.sidebar?.packet) {
      await collectPacket('copy', round.id);
      return;
    }
    if (round.entries.length === 1) {
      await copy(round.entries[0].group, round.id);
      return;
    }
    const combinedText = round.items.map(item => item.formatted).filter(Boolean).join('\n\n');
    if (combinedText && host?.clipboard?.writeText) {
      setCopying(round.id); setCopied(null);
      try { checked(await host.clipboard.writeText(combinedText)); setCopied(round.id); notify('已复制全部符号'); }
      catch { setManualCopy(combinedText); }
      finally { setCopying(null); }
      return;
    }
    await copy(round.entries.at(-1).group, round.id);
  };
  const openThread = async thread => {
    setError('');
    try {
      const original = entries.find(entry => entry.kind === 'draw' && entry.group.draw_id === thread.draw_id && entry.group.sidebar_session_id === thread.sidebar_session_id)?.group;
      const base = original || { subject: { subject_id: thread.subject_id, display_name: sourceSubject.display_name }, draw_id: thread.draw_id, sidebar_session_id: thread.sidebar_session_id, items: [] };
      const formatted = checked(await host.sidebar.copy(base));
      setReading({ packet: { ...base, formatted, question: thread.question }, thread, context: null, target: null, askedAt: null, contextMode: thread.context?.mode || 'free', contextNote: '' });
    } catch (failure) { setError(sidebarError(failure)); }
  };
  const changedThread = thread => {
    thread.turns?.forEach(turn => {
      if (!isReadingActive(turn) && turn.job_id) notifiedJobsRef.current.add(turn.job_id);
    });
    setThreads(current => [...current.filter(item => item.thread_id !== thread.thread_id), thread]);
  };
  const openRoundTheaterImport = round => {
    if (!isTheaterMode) return;
    const completedTurn = round?.readingSummary?.thread?.turns?.findLast?.(turn => turn.status === 'completed');
    const prefill = completedTurn ? (completedTurn.natural_answer || answerText(completedTurn) || '') : '';
    const symbolsFold = (round?.items || []).map(item => item.formatted).filter(Boolean).join('\n');
    setTheaterImportDraft({
      sourceName: subject.display_name || subject.subject_id || theaterContext?.charName,
      question: cleanQuestion(round?.question),
      sentence: prefill.trim(),
      symbolsFold,
    });
  };
  const openImport = (entry, readingSource = null) => {
    if (isTheaterMode) {
      const prefill = readingSource ? (readingSource.turn?.natural_answer || answerText(readingSource.turn) || '') : '';
      const symbolsFold = (entry?.group?.items || []).map(item => item.formatted).filter(Boolean).join('\n');
      setTheaterImportDraft({
        sourceName: entry?.group?.subject?.display_name || subject.display_name || theaterContext?.charName,
        question: cleanQuestion(entry?.group?.question),
        sentence: prefill.trim(),
        symbolsFold,
      });
      return;
    }
    if (!canImportGame) { notify(importReason); return; }
    const target = gameTarget(client.getSnapshot());
    const actorBinding = importActorBinding(entry.group.subject, status, target);
    const requiresBinding = hasStatusApi;
    const draftKey = entryId(entry.group) + '/' + (readingSource?.turn_id || 'raw') + '/' + JSON.stringify(target);
    const previous = importDrafts.current.get(draftKey);
    if (previous) { previous.actorBinding = actorBinding; previous.requiresBinding = requiresBinding; if (requiresBinding && !actorBinding) previous.into = 'record'; setImportForm(previous); return; }
    const transfer = new SidebarTransfer(host, { draw: entry.group, askedAt: entry.askedAt, target, reading: readingSource,
      assertCurrent: () => {
        const current = client.getSnapshot();
        if (JSON.stringify(gameTarget(current)) !== JSON.stringify(target) || current.endpoint.status !== 'ready'
          || current.loading || current.readOnly || !current.connected || current.call || current.submitting) throw new Error('手札或场景已变化，请在当前页重新带入。');
      } });
    const sentence = readingSource ? answerText(readingSource.turn) : '';
    const draft = { entry, transfer, draftKey, sentence, into: sentence && (!requiresBinding || actorBinding) ? 'constraint' : 'record', reading: readingSource,
      actorBinding, requiresBinding, sourceName: entry.group.subject?.display_name || sourceSubject.display_name, sceneLabel: state.game?.scene?.location_id || target.expected_scene_id };
    importDrafts.current.set(draftKey, draft); setImportForm(draft);
  };
  const importAnswer = (thread, turn, sourcePacket) => {
    if (!canImport) { notify(importReason); return; }
    setReading(null);
    openImport({ kind: 'draw', group: sourcePacket, askedAt: null, receipts: [] },
      { thread_id: thread.thread_id, turn_id: turn.turn_id, turn, context: thread.context });
  };
  const openHumanImport = noteItem => {
    if (isTheaterMode) {
      setTheaterImportDraft({
        sourceName: noteItem?.subject?.display_name || subject.display_name || theaterContext?.charName,
        question: '手动转述原话',
        sentence: String(noteItem?.text || '').trim(),
        symbolsFold: '',
      });
      return;
    }
    const target = gameTarget(client.getSnapshot());
    if (!canImportGame || !canImportHuman(noteItem, subject, target)) { notify('请在对应角色的故事手札中带入这句话。'); return; }
    const draftKey = 'human/' + noteItem.sidebar_session_id + '/' + noteItem.id + '/' + JSON.stringify(target);
    const previous = importDrafts.current.get(draftKey);
    if (previous) { previous.actorBinding = importActorBinding(noteItem.subject, status, target); if (!previous.actorBinding) previous.into = 'record'; setImportForm(previous); return; }
    const transfer = new HumanReportTransfer(host, { note: noteItem, target, assertCurrent: () => {
      const current = client.getSnapshot();
      if (JSON.stringify(gameTarget(current)) !== JSON.stringify(target) || current.endpoint.status !== 'ready'
          || current.loading || current.readOnly || !current.connected || current.call || current.submitting) throw new Error('手札或场景已变化，请核对原话的目标。');
    } });
    const actorBinding = importActorBinding(noteItem.subject, status, target);
    const draft = { entry: { kind: 'note', entry: noteItem }, transfer, draftKey, sentence: noteItem.text, into: actorBinding ? 'constraint' : 'record', sourceKind: 'human_report',
      actorBinding, requiresBinding: true, sourceName: noteItem.subject.display_name, sceneLabel: state.game?.scene?.location_id || target.expected_scene_id };
    importDrafts.current.set(draftKey, draft); setImportForm(draft);
  };
  const imported = (receipt, sentence, into) => {
    if (importForm.entry.kind === 'draw') {
      const id = entryId(importForm.entry.group);
      setEntries(current => current.map(entry => entry.kind !== 'draw' || entryId(entry.group) !== id ? entry : {
        ...entry, receipts: [...(entry.receipts || []).filter(item => item.receipt.symbol_imported_event_id !== receipt.symbol_imported_event_id), { receipt, sentence, into }],
      }));
    }
    importDrafts.current.delete(importForm.draftKey); setImportForm(null);
    void refresh().catch(failure => setError(sidebarError(failure)));
    void client.refreshConstraints();
    notify(receipt.sidebar_receipt_pending ? '本场已收到，侧栏回执同步中。' : receipt.constraint_id ? `已带入本场${receipt.target?.actor_label ? ` · ${receipt.target.actor_label}` : ''}` : '已留在时间线');
    if (receipt.constraint_id) onImported();
  };

  const archiveCount = archiveThreads.length + archiveRounds.length + archiveNotes.length;
  const sessionActionButtons = <>
    <button type="button" onClick={note} disabled={busy || Boolean(pendingBatch) || stopped || sealed || !question.trim() || !ready || !subject.can_draw}>把当前问题存为手记</button>
    {host?.sidebar?.packet && <button type="button" disabled={busy || loading || !ready || !hasSymbolSource || !hasCurrentCompleted} onClick={() => collectPacket('export')}>导出文本</button>}
    {currentSessionId && <button type="button" onClick={reopen} disabled={busy || Boolean(pendingBatch) || sealed || !ready || !subject.can_draw}>新开一页</button>}
    {currentSessionId && <button type="button" onClick={closeSession} disabled={busy || Boolean(pendingBatch) || !ready}>归档本轮</button>}
  </>;
  const emptyRoundActions = (
    <details className="spirit-more-actions">
      <summary>更多操作（记手记 / 新开一页）</summary>
      <div className="spirit-packet-actions">{sessionActionButtons}</div>
    </details>
  );

  const tarotSelectedNeedsSpread = effectiveSelectedTools.includes('tarot') && Boolean(host?.spreads && !selectedSpread);

  return <aside className="sidebar spirit-sidebar" aria-label="同伴的回应" aria-hidden={!visible}>
    <div className="side-top">
      <div className="side-workbench-heading">
        <strong>同伴的回应</strong>
        {onClose && <button type="button" className="side-close" onClick={onClose}>收起</button>}
      </div>
      <div className="side-name">
        <h2>{subject.display_name || subject.subject_id}</h2>
        {protectedChannel ? (
          <span className={'spirit-state-pill ' + (sealed ? 'is-sealed' : 'is-ready')}>
            <span className="spirit-state-dot" aria-hidden="true" />
            <span>{sealed ? '占卜已停用' : '可抽取'}</span>
            <button type="button" disabled={busy || !ready} onClick={changeChannel}>{sealed ? '恢复' : '停用'}</button>
          </span>
        ) : <Icon name="moon" className="moon" />}
      </div>
      {subjects.length > 1 && (
        <label className="spirit-subject-bar">
          <span className="sr-only">回应对象</span>
          <select aria-label="选择回应的同伴" value={subjectKey} disabled={busy || reportBusy || state.sidebarImporting} onChange={event => onSelectSubject(event.target.value)}>
            {subjects.map(item => <option key={subjectKeyOf(item)} value={subjectKeyOf(item)}>{item.display_name || item.subject_id} · {item.source_kind === 'game_party' ? '当前队伍' : item.source_kind === 'configured_profile' ? '占卜对象' : '历史对象'}{item.can_report === false ? '（仅回看）' : ''}</option>)}
          </select>
        </label>
      )}
      {hasStatusApi && (
        <div className="spirit-settings-links">
          <button type="button" className="spirit-settings-button" disabled={loading || busy || !ready} onClick={() => openSettings('binding')}>
            {currentBinding ? `已关联：${currentBinding.actor_label}` : '关联本局角色'}
          </button>
          <button type="button" className="spirit-settings-button" disabled={loading || busy || !ready} onClick={() => openSettings('wordcards')}>字卡池</button>
          <button type="button" className="spirit-settings-button" disabled={loading || busy || !ready} onClick={() => openSettings('overview')}>解读设置</button>
        </div>
      )}
    </div>

    <div className="sidebar-scroll">
      {isTheaterMode && (
        <>
          <div className="cp-epigraph">「停下来打卦问祂本人，把这一拍的意图交还给祂」</div>
          <div className="cp-context-strip" aria-label="小剧场当前语境">
            <div className="cp-ctx-top">
              <span className="cp-ctx-k">当前在场 ｜</span>
              <strong>{theaterContext.charName}</strong>
              <span className="cp-ctx-sep">·</span>
              <span className="cp-ctx-beat">第 #{String(theaterContext.beatNum).padStart(3, '0')} 拍语境自动带入</span>
            </div>
            {theaterContext.latestQuote && (
              <p className="cp-ctx-quote">「{theaterContext.latestQuote}」</p>
            )}
          </div>
        </>
      )}
      {loading && <p className="side-preset" role="status">正在读取占卜资料与记录…</p>}
      {error && <p className="side-error" role="alert">{error}</p>}
      {sealed && channel?.error && <p className="side-error" role="status">{channel.error}</p>}

      {subject.can_draw && mode !== 'history' && (
        <section className="spirit-step" aria-label="提问与抽取">
          <div className="spirit-step-head">
            <span className="spirit-step-num">1</span>
            <strong>提问与抽取</strong>
            {isTheaterMode ? (
              <button type="button" className="spirit-mode-switch" disabled={busy || Boolean(pendingBatch)}
                onClick={() => setTheaterAttachContext(v => !v)}>
                {theaterAttachContext ? '已关联剧场语境' : '切换为关联剧场'}
              </button>
            ) : state.game && (
              <button type="button" className="spirit-mode-switch" disabled={busy || Boolean(pendingBatch)}
                onClick={() => {
                  if (mode === 'ask') { setMode('free'); setContext(null); }
                  else selectAsk();
                }}>
                {mode === 'ask' ? '已关联故事场景' : '切换为关联场景'}
              </button>
            )}
          </div>
          <p className="spirit-scene-hint">
            {isTheaterMode
              ? (!theaterAttachContext ? '当前为自由提问，不附带小剧场对话语境。' : `本次提问已自动提取「${theaterContext.charName}」与最近对话作为占卜解读语境。`)
              : !state.game
                ? '当前为自由提问（打开故事手札后可自动关联场景）'
                : mode === 'ask'
                  ? '本次提问将自动关联当前故事场景，解读时会一并参考。'
                  : '当前为自由提问，不附带本局正文语境。'}
          </p>
          <label className="sr-only" htmlFor="side-question">想问的问题</label>
          <textarea id="side-question" ref={questionRef} value={question} disabled={busy || Boolean(pendingBatch)}
            placeholder="写下这次想问他的话（也可留空直接抽取）……"
            onChange={event => { setQuestion(event.target.value); edited.current = true; }} />
          <details className="spirit-context">
            <summary>补充背景语境{contextNote.trim() ? '（已填写）' : ''}</summary>
            {mode === 'ask' && state.game && (context?.prose || context?.situation) && (
              <p className="spirit-scene-snippet">{context.prose || context.situation}</p>
            )}
            <label className="spirit-context-extra">
              <textarea aria-label="右页补充语境" value={contextNote} disabled={busy}
                placeholder="补充正文里还没写出、但希望 AI 解读知晓的背景……"
                onChange={event => setContextNote(event.target.value)} />
            </label>
          </details>

          {DrawPickerModal && (
            <div className="spirit-chip-bar" role="group" aria-label="占卜方式组合（自动记忆）">
              <div className="spirit-tool-chips">
                {spiritTools.map(tool => {
                  const reason = toolReasonFor(tool, selectedTools);
                  const active = selectedTools.includes(tool.id) && !reason;
                  const disabledChip = busy || loading || stopped || sealed || !ready || Boolean(pendingBatch) || Boolean(reason);
                  return (
                    <button
                      type="button"
                      key={tool.id}
                      className={'spirit-tool-chip' + (active ? ' is-selected' : '') + (reason ? ' is-unavailable' : '')}
                      aria-pressed={active}
                      disabled={disabledChip}
                      title={reason || `${tool.label}（${tool.caption}）`}
                      onClick={() => toggleChip(tool.id)}
                    >
                      <span className="spirit-chip-mark" aria-hidden="true">{active ? '✓' : '+'}</span>
                      <span>{tool.label}</span>
                    </button>
                  );
                })}
              </div>
              {!effectiveSelectedTools.length && (
                <p className="spirit-chip-hint">请至少点选 1 项可用的占卜方式（组合会自动记忆）。</p>
              )}
            </div>
          )}

          {spreadController.current && SpreadPickerPanel && (!DrawPickerModal || selectedTools.includes('tarot')) && (
            <SpreadPickerPanel controller={spreadController.current}
              contextKey={JSON.stringify([state.endpoint.status, state.endpoint.port, state.endpoint.token])}
              disabled={busy || loading || stopped || !ready} onSelect={setSelectedSpread} />
          )}

          {DrawPickerModal ? (
            <div className="side-actions spirit-draw-entry">
              <button
                type="button"
                className="button primary"
                onClick={() => pendingBatch ? setDrawPickerOpen(true) : void draw(effectiveSelectedTools)}
                disabled={Boolean(drawActionReason) || (!pendingBatch && (!effectiveSelectedTools.length || tarotSelectedNeedsSpread))}
              >
                {busy
                  ? '正在抽取…'
                  : pendingBatch
                    ? '继续完成抽取…'
                    : effectiveSelectedTools.length
                      ? `开始抽取（已选 ${effectiveSelectedTools.length} 项）`
                      : '请先点选占卜方式'}
              </button>
              <button type="button" className="button ghost small" disabled={busy || loading || !ready} onClick={() => setDrawPickerOpen(true)}>
                {pendingBatch ? '恢复详情' : '工具说明'}
              </button>
            </div>
          ) : hasStatusApi ? (
            <div className="spirit-tool-grid" aria-label="本地符号工具">{spiritTools.map(tool => {
              const available = status?.tools?.find(item => item.id === tool.id);
              const count = currentEntries.filter(entry => entry.kind === 'draw' && !entry.group.is_packet && entry.group.items?.some(item => item.tool === tool.id && item.status === 'completed')).length;
              const retry = pendingDraw.current?.tool === tool.id;
              return <button type="button" key={tool.id} data-tool={tool.id} title={available?.detail || available?.reason || tool.caption}
                disabled={busy || loading || stopped || sealed || !ready || available?.available === false || tool.id === 'tarot' && host?.spreads && !selectedSpread && !retry || Boolean(pendingDraw.current && !retry)}
                onClick={() => draw(tool.id)}><strong>{retry ? '查询这次抽取' : tool.id === 'tarot' && selectedSpread?.id !== 'lite_six' && selectedSpread ? `塔罗 · ${selectedSpread.name}` : tool.label}</strong><small>{available?.available === false ? available.detail || available.reason || '资料未就绪' : tool.id === 'tarot' && selectedSpread ? `${selectedSpread.positions.length}个牌位` : tool.caption}</small><span>{count ? count + ' 次已记录' : '按需抽取'}</span></button>;
            })}</div>
          ) : (
            <div className="side-actions">
              <button type="button" className="button" onClick={() => draw('tarot')} disabled={busy || stopped || !host?.sidebar}>
                {busy ? '正在抽取…' : pendingDraw.current ? '重试这次抽取' : '抽一次'}
              </button>
            </div>
          )}
          {drawActionReason && (
            <div className="spirit-block-reason" role="status">
              <p>{drawActionReason}</p>
              {!loading && ready && !busy && !pendingBatch && (
                <button type="button" className="spirit-settings-button" onClick={() => openSettings(subject.can_draw ? 'overview' : 'binding')}>检查对象与资料设置</button>
              )}
            </div>
          )}
          {pendingBatch && (
            <div className="spirit-batch-banner" role="status">
              <span>上次抽取还有未完成项目，点击「继续完成抽取…」即可补齐。</span>
            </div>
          )}
          {stopped && (
            <div className="side-error" role="status">
              <p>本页抽取已暂停，下方结果已保留。</p>
              <button type="button" className="button ghost small" disabled={busy || Boolean(pendingBatch) || sealed || !subject.can_draw} onClick={reopen}>新开一页</button>
            </div>
          )}
        </section>
      )}

      {subject.can_draw && mode !== 'history' && (
        <section className="spirit-step" aria-label="本轮占卜牌面">
          <div className="spirit-step-head">
            <span className="spirit-step-num">2</span>
            <strong>本轮占卜牌面</strong>
            {latestRound?.items?.length > 0 && <small>{latestRound.items.filter(i => i.status === 'completed').length} 项结果</small>}
          </div>
          {latestRound ? (
            <RoundResultCard
              round={latestRound}
              isCurrentRound
              canImport={canImport}
              importReason={importReason}
              ready={ready}
              busy={busy}
              copying={copying}
              copied={copied}
              onReadRound={handleReadRound}
              onOpenThread={openThread}
              onCopyRound={handleCopyRound}
              openImport={openImport}
              sessionExtraActions={sessionActionButtons}
              client={client}
              notify={notify}
              theaterContext={theaterContext}
              onOpenTheaterImport={openRoundTheaterImport}
            />
          ) : (
            <div className="spirit-empty-round">
              <p>尚未抽取牌面。点选上方占卜胶囊后一键抽取，结果会集中展示在这里。</p>
              {emptyRoundActions}
            </div>
          )}
        </section>
      )}

      <details className="spirit-step spirit-manual-report" open={!subject.can_draw || Boolean(status?.pending_human_decision)}>
        <summary className="spirit-step-summary">
          <span className="spirit-step-num">{subject.can_draw ? '3' : '1'}</span>
          <strong>记下他的原话（手动转述）</strong>
        </summary>
        <HumanReportPanel
          subject={subject}
          drafts={drafts}
          host={host}
          client={client}
          ready={ready && (!state.game || state.connected) && !state.readOnly && !state.loading}
          canImport={canImport}
          decision={status?.pending_human_decision}
          onBusy={setReportBusy}
          notify={notify}
          onSaved={savedNote => {
            setEntries(current => [...current.filter(entry => entry.entry?.id !== savedNote.id), { kind: 'note', entry: savedNote, text: savedNote.text, ts: savedNote.ts }]);
            void refresh().catch(failure => setError(sidebarError(failure)));
          }}
          onBring={openHumanImport}
        />
      </details>

      {archiveCount > 0 && (
        <details className="spirit-archive" open={mode === 'history' || !subject.can_draw}>
          <summary className="spirit-archive-summary">
            <span>往期占卜与解读记录</span>
            <small>{archiveCount} 条</small>
          </summary>
          {sessions.length > 1 && (
            <label className="spirit-history-filter">
              <span>按会话筛选</span>
              <select aria-label="查看侧栏会话" value={historySession} onChange={event => { setHistorySession(event.target.value); if (event.target.value) setMode('history'); else if (subject.can_draw) setMode(state.game ? 'ask' : 'free'); }}>
                <option value="">全部记录</option>
                {[...sessions].reverse().map(item => <option key={item.sidebar_session_id} value={item.sidebar_session_id}>{new Date(item.opened_at).toLocaleString('zh-CN')}{item.status === 'OPEN' ? '（当前）' : ''}</option>)}
              </select>
            </label>
          )}
          {archiveThreads.length > 0 && (
            <div className="spirit-thread-list">
              <h3>AI 解读记录（{archiveThreads.length}）</h3>
              {[...archiveThreads].reverse().map(thread => {
                const badge = describeThreadBadge(thread);
                return (
                  <button type="button" key={thread.thread_id} onClick={() => openThread(thread)}>
                    <div className="spirit-thread-top">
                      <span className="spirit-thread-q">{singleLineQuestion(thread.question)}</span>
                      <span className={'spirit-badge ' + badge.cls}>{badge.label}</span>
                    </div>
                    <small>{thread.created_at ? `${formatArchiveTime(thread.created_at)} · ` : ''}{badge.sub}</small>
                  </button>
                );
              })}
            </div>
          )}
          {archiveRounds.length > 0 && (
            <div className="spirit-archive-rounds">
              <h3>往期牌面（{archiveRounds.length}）</h3>
              {archiveRounds.map((round, idx) => ({ round, seq: idx + 1 })).reverse().map(({ round, seq }) => {
                const summary = round.readingSummary || { state: 'idle' };
                return (
                  <details className="spirit-archive-row" key={round.id}>
                    <summary className="spirit-archive-row-head">
                      <span className="spirit-archive-seq">#{seq} · {formatArchiveTime(round.ts)}</span>
                      <span className="spirit-archive-q">{singleLineQuestion(round.question)}</span>
                      <span className="spirit-archive-tools">{formatRoundToolTags(round)}</span>
                      {summary.state === 'active' && <span className="spirit-badge is-running">⏳ 推演中</span>}
                      {summary.state === 'completed' && <span className="spirit-badge is-done">✓ 已解读</span>}
                      {summary.state === 'failed' && <span className="spirit-badge is-warn">⚠ 待恢复</span>}
                    </summary>
                    <div className="spirit-archive-row-body">
                      <RoundResultCard
                        round={round}
                        canImport={canImport}
                        importReason={importReason}
                        ready={ready}
                        busy={busy}
                        copying={copying}
                        copied={copied}
                        onReadRound={handleReadRound}
                        onOpenThread={openThread}
                        onCopyRound={handleCopyRound}
                        openImport={openImport}
                        client={client}
                        notify={notify}
                        theaterContext={theaterContext}
                        onOpenTheaterImport={openRoundTheaterImport}
                      />
                    </div>
                  </details>
                );
              })}
              <p className="spirit-archive-end">—— 已显示全部 {archiveRounds.length} 条往期牌面 ——</p>
            </div>
          )}
          {archiveNotes.length > 0 && (
            <div className="spirit-archive-notes">
              <h3>原话与手记（{archiveNotes.length}）</h3>
              {[...archiveNotes].reverse().map((entry, index) => (
                <article className="draw" key={'note-' + (entry.entry.id || index)}>
                  <div className="draw-meta">
                    <span>{entry.entry.source_kind === 'human_report' ? `他的原话 · ${entry.entry.subject.display_name || entry.entry.subject.subject_id}` : '问题手记'}</span>
                    <time>{formatArchiveTime(entry.entry.ts)}</time>
                  </div>
                  <p className="draw-question">{entry.text}</p>
                  {entry.entry.source_kind === 'human_report' && <>
                    {(entry.entry.receipts || []).map(receipt => (
                      <p className="receipt" key={receipt.symbol_imported_event_id}>
                        {receipt.effect === 'scene_constraint' || receipt.into === 'constraint' ? `已带入本场${receipt.target?.actor_label ? ` · ${receipt.target.actor_label}` : ''}` : '已留时间线'}
                      </p>
                    ))}
                    <div className="draw-tools">
                      <button type="button" disabled={!canImport || !canImportHuman(entry.entry, subject, gameTarget(state))} onClick={() => openHumanImport(entry.entry)}>带入…</button>
                    </div>
                  </>}
                </article>
              ))}
            </div>
          )}
        </details>
      )}
    </div>
    <div className="side-foot">一枚符号，一页余白。</div>
    {manualCopy !== null && <Modal title="复制符号文本" subtitle="选中下方文字即可复制。" onClose={() => setManualCopy(null)}><textarea className="copy-fallback" aria-label="可手动复制的符号文本" value={manualCopy} readOnly onFocus={event => event.target.select()} /><div className="dialog-actions"><button type="button" className="button" onClick={() => { const element = document.querySelector('.copy-fallback'); element?.focus(); element?.select(); }}>全选文字</button><button type="button" className="button primary" onClick={() => setManualCopy(null)}>关闭</button></div></Modal>}
    {drawPickerOpen && DrawPickerModal && <DrawPickerModal Modal={Modal} status={status} initialSelection={selectedTools} supplementEligible={supplementEligible} blockReason={drawActionReason} batch={pendingBatch} busy={busy} onClose={() => setDrawPickerOpen(false)} onSelectionChange={persistSelectedTools} onConfirm={draw} onRecover={() => draw()} onSettings={() => { setDrawPickerOpen(false); openSettings('wordcards'); }} />}
    {settingsOpen && SpiritSettingsPanel && <SpiritSettingsPanel host={host} status={status} state={state} subject={subject} drafts={settingsDrafts} initialSection={settingsSection} Modal={Modal} onClose={() => setSettingsOpen(false)} onOpenModels={onOpenModels ? () => { setSettingsOpen(false); onOpenModels('reading'); } : undefined} onChanged={value => { setStatus(value); onStatus(value); void refresh().catch(failure => setError(sidebarError(failure))); }} notify={notify} />}
    {reading && SpiritReadingPanel && <SpiritReadingPanel key={reading.thread?.thread_id || reading.packet.draw_id} initialThread={reading.thread} packet={reading.packet} context={reading.context} target={reading.target} askedAt={reading.askedAt} contextMode={reading.contextMode} initialContextNote={reading.contextNote} host={host} client={client} Modal={Modal} importAvailable={canImport} importReason={importReason} importBinding={importActorBinding(reading.packet.subject, status, gameTarget(state))} onOpenBinding={() => { setReading(null); openSettings('binding'); }} onClose={() => { setReading(null); void refresh().catch(failure => setError(sidebarError(failure))); }} onChanged={changedThread} onImport={importAnswer} notify={notify} />}
    {importForm && <ImportDialog key={importForm.draftKey} transfer={importForm.transfer} draft={importForm} available={canImportGame} unavailableReason={importReason} client={client} Modal={Modal} onOpenBinding={() => { setImportForm(null); openSettings('binding'); }} onClose={() => setImportForm(null)} onSuccess={imported} />}
    {theaterImportDraft && isTheaterMode && <TheaterSignpostImportDialog draft={theaterImportDraft} theaterContext={theaterContext} Modal={Modal} client={client} onClose={() => setTheaterImportDraft(null)} onSuccess={() => { setTheaterImportDraft(null); void Promise.resolve(theaterContext?.onRefreshTheater?.()).catch(() => {}); notify('已带入小剧场桌前路标'); }} />}
  </aside>;
}
