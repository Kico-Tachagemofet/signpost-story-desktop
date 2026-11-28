import React, { useEffect, useState, useSyncExternalStore } from 'react';
import { WorldAbilityBrowser } from './WorldAbilityDock.jsx';
import { companionOptions } from './party-world.js';

const phases = { generating: '他正在考虑。', ready: '这是他的选择，动作还没有执行。', declined: '他没有接受这次请求。',
  clarification_required: '他需要你补充这次请求。', outcome_unknown: '这次回应结果未知。', interrupted: '原回应需要查回。',
  local_pending: '原回应需要补齐本地保存。', context_changed: '原来源或前提已经改变，请保存当前的意思。', executed: '原选择已执行并保存。',
  cancelled: '本次考虑已取消。', failed: '本次考虑未完成。', invalid_output: '本次回应格式未能确认。' };
const abilityLabels = { str: '力量', dex: '敏捷', con: '体质', int: '智力', wis: '感知', cha: '魅力' };
const spellName = (view, definitionId) => view?.public?.known_spells?.find(row => row.definition_id === definitionId)?.name;
const subjectLabel = (view, command) => {
  const publicView = view?.public;
  if (!command || !publicView) return '';
  if (command.anchor_id) return publicView.anchors?.find(row => row.anchor_id === command.anchor_id)?.label || '当前落点';
  const targets = publicView.targets || publicView.party || [];
  const ids = command.target_ids || (command.target_id ? [command.target_id] : []);
  return ids.map(id => targets.find(row => row.entity_id === id)?.name
    || publicView.objects?.find(row => row.object_id === id)?.label || '当前对象').join('、');
};

function clarificationMaterial(state) {
  const material = state.material, response = state.choice;
  const source = material?.result, choice = response?.result;
  return !state.actionPending && material?.status === 'committed' && material.committed === true
    && response?.status === 'committed' && response.committed === true && choice?.phase === 'clarification_required'
    && source?.source_effective === true && source.window_id == null && choice.window_id == null
    && source.source_request_id === choice.source_request_id
    && ['game_id', 'branch_id', 'session_id'].every(key => state.scope?.[key]
      && material.scope?.[key] === state.scope[key] && response.scope?.[key] === state.scope[key])
    && companionOptions(state.rawView, material.actor_id).some(row => row.option_id === source.requested_option_id) ? source : null;
}

export function WorldActionPanel({ controller, task = 'abilities', onReselect }) {
  return task === 'abilities' ? <WorldAbilityBrowser controller={controller} /> : <>
    <WorldRequestPanel controller={controller} task={task} />
    {task === 'pending' && <WorldActionProgress controller={controller} onReselect={onReselect} />}
  </>;
}

function WorldRequestPanel({ controller, task }) {
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot);
  const [text, setText] = useState(''), [again, setAgain] = useState(false);
  const [clarificationText, setClarificationText] = useState('');
  useEffect(() => { void controller.refresh(); }, [controller]);
  useEffect(() => { controller.cancelPreview(); }, [controller, task]);
  useEffect(() => { setText(''); setAgain(false); },
    [state.scope?.game_id, state.scope?.branch_id, state.actionPending?.pending_window?.window_id]);
  useEffect(() => { setClarificationText(state.material?.result?.text || ''); },
    [state.scope?.game_id, state.scope?.branch_id, state.material?.result?.source_request_id, state.choice?.result?.choice_request_id]);
  const view = state.view, pending = state.actionPending, window = pending?.pending_window;
  const choice = !window || state.choice?.result?.window_id === window.window_id ? state.choice?.result : null;
  const source = !window || state.material?.result?.window_id === window.window_id ? state.material?.result : null;
  const companionBusy = !controller.writable('companion_material');
  const clarification = clarificationMaterial(state);
  const clarificationBusy = companionBusy || Boolean(state.checking) || state.tickets.length > 0;
  const saveClarification = () => {
    const latest = controller.getSnapshot(), current = clarificationMaterial(latest);
    if (!current || current.source_request_id !== clarification?.source_request_id
        || latest.choice?.result?.choice_request_id !== choice?.choice_request_id
        || latest.checking || latest.tickets.length || !controller.writable('companion_material')) return;
    void controller.saveMaterial(clarificationText, current.requested_option_id);
  };
  const uncertain = state.tickets.some(row => row.kind === 'companion_request' && row.source_request_id === source?.source_request_id)
    || choice?.source_request_id === source?.source_request_id && state.choice?.model_outcome === 'outcome_unknown';
  const heading = '原行动与回应';
  const responder = (state.rawView?.actors || []).find(actor => actor.actor_id === window?.responder_id);
  return <section className="play-panel world-panel" aria-label={heading}>
    <div className="row wrap"><h3>{heading}</h3><button className="button small" disabled={state.loading || state.pending}
      onClick={() => void controller.refresh()}>查看当前能力与资源</button></div>
    <p className="muted">保留原行动、原回应和已经支付的部分；查询不会新调用模型。</p>
    {state.error && <p role="alert">{state.error}</p>}
    {state.peerBlocked && !pending && <p role="status">另一项行动还在确认，请先查询它的原结果。</p>}
    {window && <div className="notice" aria-label="场外豁免回应" data-window-id={window.window_id}>
      <h4>{pending.can_respond ? '你的豁免回应' : `等待${responder?.name || '同伴'}的本人回应`}</h4>
      <p>原{abilityLabels[window.ability] || '本次'}豁免合计：{window.rolled_total}。</p>
      <p className="muted">回应后继续原动作，原骰与已经支付的部分沿原记录续接。</p>
      {pending.can_respond ? <>
        {(window.options || []).map(row => <button className="button" key={row.option_id}
          disabled={!controller.writable('pending_response')} onClick={() => void controller.respond('accept', row.option_id)}>{row.label}</button>)}
        {window.can_decline && <button className="button" disabled={!controller.writable('pending_response')}
          onClick={() => void controller.respond('decline')}>保留这份激励，继续原结果</button>}
      </> : <p>先与他沟通，再在下方保存这次回应的原话。</p>}
      <button className="button small" disabled={state.pending || Boolean(state.checking)}
        onClick={() => void controller.check(controller.pendingRequestId())}>查询原行动</button>
    </div>}
    {(view?.public?.objects?.length > 0 || view?.public?.anchors?.length > 0) && <details>
      <summary>当前已知对象与固定落点</summary>
      {(view.public.objects || []).map(row => <p key={row.object_id}>{row.label}</p>)}
      {(view.public.anchors || []).map(row => <p key={row.anchor_id}>{row.label}</p>)}
    </details>}
    {(window && !pending.can_respond || source || choice) && <><h4>原行动的同伴回应</h4>
    {window && !pending.can_respond && <><p className="muted">这是真实行动停下的回应窗口。由你沟通并转述，原行动和已经支付的部分继续保留。</p>
    <label className="field">这次回应的原话 <textarea aria-label="转述这次同伴回应" value={text} disabled={companionBusy}
      onChange={event => setText(event.target.value)} maxLength={3000} /></label>
    <button className="button" disabled={companionBusy || !text.trim()} onClick={() => void controller.saveMaterial(text, '')}>保存这次原话（不调用模型）</button></>}
    {source && <div className="notice"><p>已保存：{source.text}</p><p className="muted">这一步没有调用模型，也没有替他执行。</p>
      {uncertain && <label><input type="checkbox" checked={again} onChange={event => setAgain(event.target.checked)} />另一次考虑会新调用模型；原未知结果仍保留。</label>}
      {clarification && <p className="field-note">先在补问卡片中保存补充后的原话，再明确让他考虑。</p>}
      <button className="button" disabled={Boolean(clarification) || !controller.writable('companion_request') || !source.source_effective || uncertain && !again}
        onClick={() => void controller.consider({ confirmUnknown: uncertain && again })}>让他考虑这次请求</button></div>}
    {choice && <div className="notice"><p role="status">{phases[choice.phase] || '原回应仍需确认。'}</p>
      {choice.reply && <blockquote>{choice.reply}</blockquote>}
      {clarification && <details key={choice.choice_request_id}>
        <summary>补充这次请求</summary>
        <p className="field-note">保留原请求的动作，补充对象或条件。保存只更新原话；之后再由你明确让他考虑。</p>
        <label className="field">补充后的完整原话<textarea aria-label="补充这次请求的原话" value={clarificationText}
          disabled={clarificationBusy} maxLength={3000} onChange={event => setClarificationText(event.target.value)} /></label>
        <button type="button" className="button" disabled={clarificationBusy || !clarificationText.trim()}
          onClick={saveClarification}>保存补充原话（不调用模型）</button>
      </details>}
      {choice.chosen_label && <p>他的选择：{choice.chosen_label}。</p>}
      {choice.command?.action === 'cast' && subjectLabel(view, choice.command) && <p>实际对象：{subjectLabel(view, choice.command)}。</p>}
      {choice.decision && <p>{choice.decision === 'accept' ? '他选择使用这次激励。' : choice.decision === 'decline'
        ? '他选择保留激励，继续原结果。' : '他需要你补充这次回应。'}</p>}
      <button className="button" disabled={state.pending || Boolean(state.checking)} onClick={() => void controller.check(choice.choice_request_id)}>查询原回应</button>
      {choice.can_continue && <button className="button primary" disabled={!controller.writable('companion_continue')} onClick={() => void controller.continueChoice()}>按他的选择继续</button>}
    </div>}
    </>}
    {state.tickets.map(ticket => <div className="notice" key={ticket.request_id}><p>这次{ticket.kind === 'companion_request' ? '回应' : '操作'}仍待确认。</p>
      <button className="button" disabled={state.pending || Boolean(state.checking)} onClick={() => void controller.check(ticket.request_id)}>查询原结果</button></div>)}

  </section>;
}

export function WorldActionProgress({ controller, runtime, onReselect }) {
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot);
  useEffect(() => { void controller.refresh(); }, [controller, runtime?.combat_id]);
  const openings = (state.openings || []).filter(row => !runtime?.combat_id || row.combat_id === runtime.combat_id);
  const tickets = state.tickets.filter(row => row.kind === 'opening_continue'
    || row.kind === 'command' && ['cast', 'use_item'].includes(row.command?.action))
    .filter(ticket => !openings.some(row => row.request_id === ticket.request_id));
  if (!openings.length && !tickets.length) return null;
  const busy = state.pending || Boolean(state.checking);
  const names = runtime?.known_spells || [];
  return <section className="play-panel world-opening-progress" aria-label="原敌对起手进度">
    <div className="row wrap"><h3>原行动进度</h3><button className="button small" disabled={busy || state.loading}
      onClick={() => void controller.refresh()}>查看原行动进度</button></div>
    {state.error && <p role="alert">{state.error}</p>}
    {openings.map(row => <div className="notice" key={row.request_id} data-opening-request-id={row.request_id}>
      <strong>{names.find(item => item.definition_id === row.command?.definition_id)?.name
        || spellName(state.view, row.command?.definition_id) || (row.command?.action === 'use_item' ? '原卷轴行动' : '原施法')}</strong>
      <p role="status">{row.status === 'executed' ? '原行动已执行并保存。' : row.status === 'needs_reselect'
        ? '原目标或前提已改变，请在当前战斗面板重新选择合法动作。' : '正在等待本人的合法回合。先按战斗顺序推进，再继续原行动。'}</p>
      <button className="button" disabled={busy} onClick={() => void controller.check(row.request_id)}>查询原请求</button>
      {row.status === 'waiting_turn' && row.can_continue && <button className="button primary"
        disabled={!controller.writable('opening_continue')} onClick={() => void controller.continueOpening(row.request_id)}>继续原行动</button>}
      {row.status === 'needs_reselect' && <button className="button" disabled={!onReselect} onClick={onReselect}>前往战斗动作重新选择</button>}
    </div>)}
    {tickets.map(ticket => <div className="notice" key={ticket.request_id}><p>这次原行动的结果仍待确认。</p>
      <button className="button" disabled={busy} onClick={() => void controller.check(ticket.request_id)}>查询这次原结果</button></div>)}
  </section>;
}
