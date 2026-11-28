import React, { useSyncExternalStore } from 'react';

export function RuntimeBegin({ controller, recoveryOnly = false, encounterIds, encounterProposal = null, contextAvailable = true, blocked = false, blockedReason = '' }) {
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot);
  if (recoveryOnly) return state.attempt ? <section className="runtime-combat rc-begin" aria-label="原开战请求">
    <strong>原开战请求待确认</strong><p>查询只接回原请求的结果，不会另开战斗。</p>
    <button type="button" className="rc-button" disabled={state.pending} onClick={() => void controller.check()}>查询原开战结果</button>
    {state.error && <p role="alert">{state.error}</p>}
  </section> : <p role="status">原开战请求已处理，当前状态以手札为准。</p>;
  const actualProposal = state.options?.encounter_proposal;
  const proposalMatches = actualProposal && actualProposal.proposal_id === encounterProposal?.proposal_id && actualProposal.event_id === encounterProposal?.event_id;
  const proposalIssue = encounterProposal && state.options ? !proposalMatches ? '原遭遇提议已变化，请返回手札重新查看。'
    : actualProposal.status !== 'supported' ? actualProposal.reason || '这项遭遇尚无已接入的新规则来源，可先保留或先不开战。' : ''
    : !encounterProposal && actualProposal ? '当前有一份遭遇提议，请从手札的原确认打开模式选择。' : '';
  const permittedIds = encounterProposal ? actualProposal?.encounter_ids || [] : encounterIds;
  const choices = !state.loading && !state.error && !proposalIssue ? (state.options?.choices || []).filter(choice => !permittedIds || permittedIds.includes(choice.encounter_id)) : [];
  const selected = contextAvailable && choices.find(choice => choice.encounter_id === state.selected?.encounter_id
    && choice.source_sha256 === state.selected?.source_sha256 && JSON.stringify(choice.selection) === JSON.stringify(state.selected?.selection));
  const unavailable = blocked || !contextAvailable || Boolean(proposalIssue);
  return <section className="runtime-combat rc-begin" aria-label="眼前遭遇的可用模式">
    <strong>选择这次遭遇的模式</strong>
    {!contextAvailable && <p role="status">{encounterProposal ? '原遭遇提议或手札已变化，请返回手札重新查看。' : '原遭遇已不在当前房间的待办中，或手札会话已变化。请回到查阅重新查看。'}</p>}
    {proposalIssue && <p role="status">{proposalIssue}</p>}
    {blocked && blockedReason && <p role="status">{blockedReason}</p>}
    {!state.attempt && <button type="button" className="rc-button" disabled={blocked || !contextAvailable || state.loading || state.pending} onClick={() => void controller.refresh()}>{state.loading ? '正在查看…' : state.options ? '重新查看当前遭遇' : '查看这次遭遇的可用模式'}</button>}
    {state.options?.unavailable_reason && <p>{state.options.unavailable_reason}</p>}
    {contextAvailable && !proposalIssue && !state.loading && !state.error && state.options && !state.options.unavailable_reason && !choices.length && <p role="status">当前没有与这项已知遭遇对应的可用模式；没有另选其他遭遇。</p>}
    {contextAvailable && choices.map(choice => <label className="rc-mode-choice" key={JSON.stringify([choice.encounter_id, choice.source_sha256, choice.selection])}>
      <input type="radio" name="combat-mode" disabled={unavailable || state.pending || Boolean(state.attempt)}
        checked={selected === choice} onChange={() => { if (!unavailable) controller.select(choice); }} />
      <span><strong>{choice.mode_label}</strong>{choice.summary && <small>{choice.summary}</small>}</span>
    </label>)}
    {selected && !state.attempt && <div className="rc-preview"><p>确认以“{selected.mode_label}”处理这次遭遇；本场模式会随手札保存。</p>
      {selected.clock?.required && <fieldset><legend>采用开局时间</legend>
        <p>当前还没有时间记录。请选择本模组的开场时间；查看页面不会开始计时。</p>
        {selected.clock.declarations.map(row => <label key={row.id}>
          <input type="radio" name="combat-clock" checked={state.clockDeclarationId === row.id}
            onChange={() => { if (!unavailable) controller.selectClock(row.id); }} disabled={unavailable || state.pending} />
          {row.name}<small>{row.detail}</small>
        </label>)}
      </fieldset>}
      {selected.clock && !selected.clock.required && <p>本场沿用手札当前时间。</p>}
      <button type="button" className="rc-button primary" onClick={() => { if (!unavailable) void controller.begin(encounterProposal); }}
        disabled={unavailable || state.pending || Boolean(selected.clock?.required && !state.clockDeclarationId)}>确认开战</button>
    </div>}
    {state.attempt && <p>本次开战仍待确认。<button className="rc-button" disabled={state.pending} onClick={() => void controller.check()}>查询原结果</button></p>}
    {state.result?.archived && <p role="status">原开战已保存在战斗历史中，当前战斗保持。</p>}
    {state.error && <p role="alert">{state.error}</p>}
  </section>;
}
