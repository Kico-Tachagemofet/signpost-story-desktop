import React, { useEffect, useSyncExternalStore } from 'react';

function resultText(value) {
  if (!value) return '';
  if (value.already_claimed) return '这份物品之前已领取；本次没有重复增加。';
  return value.text || value.message || ({ quest_accepted: '已记下这项任务。', quest_tracked: '已跟踪这项任务。',
    entitlement_claimed: '领取结果已保存，请查看背包。', room_entered: '已到达所选位置。', object_observed: '已查看眼前物件。' }[value.kind]) || '本次操作已保存。';
}
export function currentPlayEncounters(view) {
  const room = view?.position?.current_room_id;
  return room ? (view.pending_encounters || []).filter(row => row.status === 'pending' && row.room_id === room
    && typeof row.pending_id === 'string' && row.pending_id && typeof row.encounter_id === 'string' && row.encounter_id) : [];
}

export function PlayPanel({ controller, page = 'exploration', onEncounter, actionsBlocked = false }) {
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot);
  useEffect(() => { void controller.refresh(); }, [controller, page]);
  const view = state.view, busy = actionsBlocked || state.pending || state.loading || Boolean(state.attempt) || state.peerBlocked || state.worldBlocked;
  const inventory = view?.inventory || {};
  return <section className="play-panel" aria-label={page === 'quests' ? '当前任务' : page === 'inventory' ? '实际背包' : '当前探索'}>
    <div className="row wrap"><h3>{view?.current_room?.name || '当前旅程'}</h3><button className="button small" disabled={state.loading || state.pending} onClick={() => void controller.refresh()}>重新查看</button></div>
    {state.loading && <p role="status">正在查看当前手札…</p>}
    {state.error && <p role="alert">{state.error}</p>}
    {(state.peerBlocked || state.worldBlocked) && <p role="status">另一项操作仍在确认中，请先查回它的结果。</p>}
    {state.attempt && <div className="notice"><p>本次操作仍待确认。</p><button className="button" disabled={state.pending || state.checking} onClick={() => void controller.check()}>查询原结果</button></div>}
    {page === 'quests' && <ul>{(view?.quests || []).map(row => <li key={row.id}><strong>{row.name}</strong> · {row.accepted ? row.tracked ? '正在跟踪' : '已接取' : '可接取'}
      <ul>{(row.conditions || []).map(condition => <li key={condition.id}>{condition.fulfilled ? '已完成一项条件' : '还有条件待完成'}</li>)}</ul></li>)}</ul>}
    {page === 'inventory' && <><p>金币：{inventory.gold ?? '尚未读取'}</p><ul>{(inventory.items || []).map(row => <li key={row.item}>{row.item} × {row.qty}</li>)}</ul>
      {view && !(inventory.items || []).length && <p>尚无已记入库存的收获或消耗品；已装备物件以角色战斗资料为准。</p>}
      {inventory.mechanical_use_supported === false && <p className="muted">当前页面先展示实际库存；物品的战斗施用会在对应能力接好后出现。</p>}</>}
    {page === 'exploration' && <ul>{(view?.objects || []).map(row => <li key={row.id}><strong>{row.name}</strong><p>{row.public_text}</p></li>)}</ul>}
    {page === 'exploration' && onEncounter && currentPlayEncounters(view).map(row => <section className="notice" key={row.pending_id} aria-label="当前房间的已知遭遇">
      <p>当前房间有一项已经发生、仍待处理的遭遇。</p>
      <button type="button" className="button" disabled={busy} onClick={() => onEncounter(row)}>处理眼前遭遇</button>
    </section>)}
    <p className="field-note">移动、查看、开门、拿取和任务交接可直接写入正文。这里保留资料和已有请求查询。</p>
    {state.result && <p role="status">{resultText(state.result)}</p>}
  </section>;
}
