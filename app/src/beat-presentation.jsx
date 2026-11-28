import React from 'react';
import { deriveSession, pendingEncounter, encounterAnswered, proseParagraphs, eventSummary, stripDndSys } from './events.js';
import { SpeechCopy } from './SpeechCopy.jsx';
import { SpeechParagraph, BeatAudio } from './SpeechPlayer.jsx';

const AudioParagraph = typeof SpeechParagraph === 'function' ? SpeechParagraph : ({ paragraph, className, children }) => <p className={className} data-prose-start={paragraph.start} data-prose-end={paragraph.end}>{children}</p>;
const BeatPlayer = typeof BeatAudio === 'function' ? BeatAudio : () => null;

export const speakerClass = speaker => speaker === 'Ada' ? 'speaker-ada' : '';

function _baseActorName(name) {
  return String(name || '').replace(/[A-Z0-9]+$/i, '').trim();
}

function _settlementMatchScore(text, item) {
  const cleanText = String(text || '');
  const lower = cleanText.toLowerCase();
  let score = 0;
  const addName = (raw, weight) => {
    if (!raw) return;
    const needle = String(raw).trim();
    if (!needle) return;
    if (lower.includes(needle.toLowerCase())) score += weight;
    else {
      const base = _baseActorName(needle);
      if (base.length >= 2 && lower.includes(base.toLowerCase())) score += Math.max(2, weight - 2);
    }
  };
  addName(item.actor, 5);
  addName(item.target, 5);
  addName(item.moveTarget, 3);
  for (const row of item.rows || []) addName(row.target, 4);
  const label = String(item.actionLabel || '').replace(/^(?:施放|使用|消耗)\s*/, '').trim();
  if (label && !['攻击', '效果结算', '移动', '移动 · 拉开', '移动 · 靠近'].includes(label) && lower.includes(label.toLowerCase())) score += 3;
  if (item.kind === 'move') {
    if (label.includes('拉开') && /拉开|疾退|后撤|退开|退向|拉开空当/.test(cleanText)) score += 6;
    else if (label.includes('靠近') && /欺近|靠近|逼近|冲上|扑上|扑向|垫步|抢上/.test(cleanText)) score += 6;
    else if (/蹬|退|撤|闪|跃|步/.test(cleanText)) score += 2;
  } else if (item.kind === 'ability' || item.kind === 'action_applied') {
    if (label.includes('激励') && /短调|激励|鼓舞|歌|音|耳畔/.test(cleanText)) score += 6;
    else if (label.includes('回气') && /回气|喘息/.test(cleanText)) score += 6;
    else if (label.includes('躲藏') && /隐匿|躲藏|暗处/.test(cleanText)) score += 6;
    else if (label.includes('疾走') && /疾走|奔|掠|冲/.test(cleanText)) score += 5;
    else if (label.includes('撤离') && /撤离|脱身|抽身/.test(cleanText)) score += 5;
  } else if (item.kind === 'cast' || item.kind === 'effect_applied') {
    if (label.includes('低语') && /低语|尖削|刺耳|异响|耳廓|心神/.test(cleanText)) score += 5;
    else if (label.includes('真言') && /真言|愈合/.test(cleanText)) score += 5;
    else if (label.includes('嘲笑') && /嘲笑|讥讽/.test(cleanText)) score += 5;
    else if (/嗓音|低念|施放|法术|咒/.test(cleanText)) score += 3;
  } else if (item.kind === 'attack' && /剑|刃|刺|砍|劈|扫|扑|挥|抓|咬|箭/.test(cleanText)) {
    score += 3;
  }
  if ((item.impact?.includes('死亡') || item.impact?.includes('倒地')) && /倒|死|坠|断气|再无动静|没了动静|不再动/.test(cleanText)) score += 3;
  if (item.outcome === '未命中' && /落空|扑了个空|抓了个空|挥入空处|避开|闪避|擦过|未中|挡开|滑开/.test(cleanText)) score += 3;
  if (item.outcome && (item.outcome.includes('命中') || item.outcome === '暴击') && /刺|砍|击|劈|扫|中|伤|裂|痛|贯入|直没至柄/.test(cleanText)) score += 3;
  return score;
}

export function compactSettlements(settlements) {
  const list = Array.isArray(settlements) ? settlements.filter(Boolean) : [];
  if (!list.length) return [];
  const out = [];
  let pendingRound = '';
  let pendingRoundItem = null;
  for (const item of list) {
    if (item.kind === 'turn_segment') {
      if (item.roundBadge) {
        pendingRound = item.roundBadge;
        pendingRoundItem = item;
        continue;
      }
      const noteText = item.actionLabel || '';
      if (item.isTurnHeader || noteText.endsWith(' 结束回合') || noteText.includes('等待（这一回合不行动）')) {
        continue;
      }
    }
    const prev = out.at(-1);
    if (item.kind === 'item_spent' && prev && prev.actor && prev.actor === item.actor && !prev.resourceSpent
        && ['effect_applied', 'action_applied'].includes(prev.kind)) {
      const itemName = String(item.actionLabel || '').replace(/^消耗\s*/, '').trim();
      const qtyText = [itemName, item.resourceSpent].filter(Boolean).join(' ');
      out[out.length - 1] = {
        ...prev,
        resourceSpent: qtyText,
        lines: [...(prev.lines || []), ...(item.lines || [])],
      };
      continue;
    }
    if (pendingRound && !item.roundBadge) {
      out.push({ ...item, roundBadge: pendingRound });
      pendingRound = '';
      pendingRoundItem = null;
    } else {
      out.push(item);
    }
  }
  if (pendingRound && pendingRoundItem) {
    out.push(pendingRoundItem);
  }
  return out.length ? out : list;
}

function _isDialogueParagraph(paragraph) {
  const text = String(paragraph.text || '').trim();
  if (!text) return false;
  if (/^["“「『].*["”」』][。！？…]?$/.test(text)) return true;
  if (!paragraph.dialogue) return false;
  const outsideQuotes = text.replace(/["“「『][^"”」』]*["”」』]/g, '').trim();
  return outsideQuotes.length < 8 && !/[刺砍劈扫击施放低语冲扑斩倒死退拉开]/.test(outsideQuotes);
}

function _isClosingHandoff(paragraph, index, total) {
  if (index !== total - 1 || total < 2 || _isDialogueParagraph(paragraph)) return false;
  const text = String(paragraph.text || '');
  const hasHandoffCue = /(?:空当|机会|视线).{0,16}(?:落回|落在|转向|停在)|(?:停|落)在.{0,8}(?:出手空当|决断)|等(?:着|待|她|他|你)?.{0,6}(?:出手|决断|下一步|反应)/.test(text);
  const hasResultVerb = /(?:刺入|刺穿|贯入|砍中|劈中|扫中|击中|命中|落空|未中|挥空|擦过|施放|低语|没了动静|砸在|倒地|栽倒|吞下|饮下|包扎)/.test(text);
  return hasHandoffCue && !hasResultVerb;
}

export function interleaveSettlements(paragraphs, settlements) {
  const list = compactSettlements(settlements);
  const byParagraph = Array.from({ length: paragraphs.length }, () => []);
  const trailing = [];
  if (!paragraphs.length || !list.length) return { byParagraph, trailing: list };
  const main = [];
  for (const item of list) {
    if (['combat_ended', 'xp_awarded'].includes(item.kind)) trailing.push(item);
    else main.push(item);
  }
  const skipPara = paragraphs.map((p, index) => Boolean(_isDialogueParagraph(p) || _isClosingHandoff(p, index, paragraphs.length)));
  const hasActionPara = skipPara.some(skip => !skip);
  const usedCounts = Array(paragraphs.length).fill(0);
  let cursor = 0;
  let prevActor = '';
  main.forEach((item, idx) => {
    const remItems = main.length - idx;
    const remUnusedAction = paragraphs.reduce((acc, _p, i) => (
      i >= cursor && !skipPara[i] && usedCounts[i] === 0 ? acc + 1 : acc
    ), 0);
    const remAtLeastCurrent = remUnusedAction + (usedCounts[cursor] === 0 && !skipPara[cursor] ? 0 : (skipPara[cursor] ? 0 : 1));
    const cadenceMode = main.length >= 2 && remUnusedAction >= remItems;
    const spreadOut = main.length >= 2 && remAtLeastCurrent >= remItems;
    const preferredNext = (() => {
      for (let i = cursor; i < paragraphs.length; i++) {
        if (!skipPara[i] && usedCounts[i] === 0) return i;
      }
      return -1;
    })();
    let bestIdx = cursor;
    let bestScore = -Infinity;
    for (let i = cursor; i < paragraphs.length; i++) {
      const pText = paragraphs[i].text || '';
      let score = _settlementMatchScore(pText, item);
      if (hasActionPara && skipPara[i]) score -= 20;
      if (prevActor && item.actor === prevActor && i > cursor && i <= cursor + 1
          && !pText.toLowerCase().includes(item.actor.toLowerCase())
          && /(?:^|[，。；])(?:她|他|紧接着|旋即|尾音|趁势|脚下)/.test(pText.slice(0, 28))) {
        score += 4;
      }
      if (spreadOut && usedCounts[i] > 0) score -= 3 * usedCounts[i];
      if (cadenceMode && preferredNext >= 0) {
        if (i === preferredNext) score += 2;
        else if (i > preferredNext) score -= Math.min(3, i - preferredNext);
      }
      if (score > bestScore) {
        bestScore = score;
        bestIdx = i;
      }
    }
    cursor = bestIdx;
    usedCounts[bestIdx] += 1;
    if (item.actor) prevActor = item.actor;
    byParagraph[bestIdx].push(item);
  });
  return { byParagraph, trailing };
}

function SettlementEntryBody({ settlement }) {
  const { actor, actionLabel, target, rollText, acOrDc, outcome, impact, resourceSpent, roundBadge, rows, lines } = settlement;
  return <>
    <div className="settlement-row">
      {roundBadge && <span className="settlement-chip">{roundBadge}</span>}
      <strong>{[actor, actionLabel, target].filter(Boolean).join(' ')}</strong>
      <SettlementValues {...{ rollText, acOrDc, outcome, impact }} />
      {resourceSpent && <span className="settlement-chip settlement-resource">{resourceSpent}</span>}
    </div>
    {rows?.map(({ target: name, ...values }) => <div className="settlement-row settlement-target-row" key={name}>
      <span>{name}</span><SettlementValues {...values} />
    </div>)}
    {lines?.length > 1 && <details className="settlement-breakdown">
      <summary>结算明细</summary>
      <ul>{lines.map((line, index) => <li key={index}>{line}</li>)}</ul>
    </details>}
  </>;
}

export function InlineSettlementCue({ settlement }) {
  return <aside className="inline-settlement-cue" aria-label="引擎结算插条">
    <SettlementEntryBody settlement={settlement} />
  </aside>;
}

export function BeatProse({ payload = {}, className = 'beat-body', event, settlements = null }) {
  const paragraphs = proseParagraphs(payload.prose, payload.npc_lines);
  if (!settlements?.length) {
    return <div className={className}>{paragraphs.map(paragraph => <AudioParagraph event={event} payload={payload} paragraph={paragraph}
      key={paragraph.start} className={`${paragraph.dialogue ? 'prose-dialogue' : 'prose-narration'} ${speakerClass(paragraph.speaker)}`.trim()}
      >{stripDndSys(paragraph.text, { brackets: false })}</AudioParagraph>)}</div>;
  }
  if (!paragraphs.length) {
    return <div className={className}>{compactSettlements(settlements).map(item => <InlineSettlementCue key={item.event_id} settlement={item} />)}</div>;
  }
  const { byParagraph, trailing } = interleaveSettlements(paragraphs, settlements);
  return <div className={className}>
    {paragraphs.map((paragraph, index) => <React.Fragment key={paragraph.start}>
      <AudioParagraph event={event} payload={payload} paragraph={paragraph}
        className={`${paragraph.dialogue ? 'prose-dialogue' : 'prose-narration'} ${speakerClass(paragraph.speaker)}`.trim()}
        >{stripDndSys(paragraph.text, { brackets: false })}</AudioParagraph>
      {(byParagraph[index] || []).map(item => <InlineSettlementCue key={item.event_id} settlement={item} />)}
    </React.Fragment>)}
    {trailing.map(item => <InlineSettlementCue key={item.event_id} settlement={item} />)}
  </div>;
}

export function SettlementStrip({ settlements }) {
  const visible = (settlements?.length || 0) > 1 ? compactSettlements(settlements) : settlements || [];
  return <section className="settlement-strip" aria-label="引擎结算">
    {visible.map(settlement => <div className="settlement-entry" key={settlement.event_id}>
      <SettlementEntryBody settlement={settlement} />
    </div>)}
  </section>;
}

function SettlementValues({ rollText, acOrDc, outcome, impact }) {
  return <>
    {rollText && <span className="settlement-roll">{rollText}</span>}
    {acOrDc && <span className="settlement-chip">{acOrDc}</span>}
    {outcome && <span className="settlement-chip settlement-outcome">{outcome}</span>}
    {impact && <span>{impact}</span>}
  </>;
}

export function DirectorBadge({ badge }) {
  return <span className={`director-badge director-badge--${badge.tone}`} role="status">{badge.label}</span>;
}

export function TimelineContent({ event }) {
  return event.type === 'narration.rendered' ? <><BeatPlayer event={event} /><BeatProse payload={event.payload} event={event} className="timeline-prose" />{event.payload?.speech && <SpeechCopy payload={event.payload} />}</>
    : <p className={event.type === 'npc.line' ? speakerClass(event.payload?.npc_ref) : ''}>{stripDndSys(eventSummary(event), { brackets: false })}</p>;
}

export function SuggestionHeading({ person, children }) {
  return <small className={speakerClass(person)}>{children}</small>;
}

export function BranchChoices({ state, projection, client, setDraft, disabled }) {
  const latest = projection.currentNarration?.payload;
  const options = latest?.stop?.reason === 'consequential_branch' && Array.isArray(latest.options) ? latest.options : [];
  if (state.readOnly || state.loading || state.call || state.submitting || pendingEncounter(state, projection) || !options.length) return null;
  const choose = async text => {
    if (disabled) return;
    setDraft(text);
    const result = await client.submit({ kind: 'act', text });
    if (result) setDraft('');
  };
  return <section className="branch-choices" aria-label="此刻的分岔"><small>此刻的分岔</small><div className="branch-grid">{options.map((option, index) => <button
    type="button" className="branch-choice" key={index} disabled={disabled} onClick={() => choose(option.text)}>
    <span>{option.text}</span>{option.engages != null && <small className="engages-tag">会开战</small>}
  </button>)}</div></section>;
}

export function EncounterDialog({ state, projection, client, Modal, canWrite, onClose, onCheckBegin, beginBusy = false }) {
  const event = pendingEncounter(state, projection);
  if (!event) return null;
  const p = event.payload;
  const answered = encounterAnswered(event, projection);
  const disabled = !canWrite || answered || Boolean(state.encounterConfirmation);
  const choose = choice => {
    if (disabled || onCheckBegin) return;
    const current = client.getSnapshot();
    if (current.encounterConfirmation || current.game?.game_id !== state.game?.game_id || current.game?.branch_id !== state.game?.branch_id
        || pendingEncounter(current, deriveSession(current.events))?.event_id !== event.event_id) return;
    const retry = current.lastAction;
    if (retry?.gameId === current.game?.game_id && retry?.body?.confirms?.proposal_id === p.proposal_id && retry.body.confirms.choice === choice) {
      return client.retrySubmission();
    }
    return client.submit({ kind: 'confirm', confirms: { proposal_id: p.proposal_id, choice } });
  };
  return <Modal title="他们到了跟前" subtitle="开战？" dismissible={Boolean(onClose)} onClose={onClose}>
    <p className="encounter-label">{p.label || '眼前的敌人'}{p.mode && <span className="encounter-mode">{p.mode}</span>}</p>
    <p className="encounter-copy">现在开战，还是先停在这里？</p>
    {onClose && <p className="field-note">关闭只暂时收起这份确认。遭遇仍停在原处，可从输入区重新打开。</p>}
    {state.error?.scope === 'input' && <p className="field-error" role="alert">{state.error.message} 再点同一个回答可重试。</p>}
    {(state.submitting || answered || state.encounterConfirmation) && <p className="field-note" role="status">正在等引擎接回手札…</p>}
    {!state.connected && <p className="field-note" role="status">正在重新连接。你的回答可以在连接恢复后送出。</p>}
    {state.sidebarImporting && <p className="field-note" role="status">正在留下侧栏材料，完成后就能回答。</p>}
    {onCheckBegin && <p className="field-note" role="status">这次开战请求已有原编号，查询只接回原结果。</p>}
    <div className="dialog-actions"><button type="button" className="button" disabled={disabled || Boolean(onCheckBegin)} onClick={() => choose('hold')}>先不</button>
      {onCheckBegin ? <button type="button" className="button primary" autoFocus disabled={beginBusy || !state.connected} onClick={onCheckBegin}>{beginBusy ? '正在查询…' : '查询原开战结果…'}</button>
        : <button type="button" className="button primary" autoFocus disabled={disabled} onClick={() => choose('begin')}>开战</button>}
    </div>
  </Modal>;
}
