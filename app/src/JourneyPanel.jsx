import React, { useEffect, useSyncExternalStore } from 'react';

const sourceLabel = { author_default: '应用采用的时长', module_value: '模组原文约定', derived: '由已采用速度折算', rule_derived: '按旅速规则折算', pending_source: '尚缺完整距离' };
const duration = seconds => Number.isInteger(seconds) ? seconds < 60 ? `${seconds} 秒` : `${seconds / 60} 分钟` : '时长待核定';

export function JourneyPanel({ controller }) {
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot);
  const view = state.view;
  useEffect(() => { void controller.refresh(); }, [controller]);
  return <section className="play-panel journey-panel" aria-label="路线与时间资料">
    <div className="row wrap"><h3>路线与时间</h3><button className="button small" disabled={state.loading || state.pending} onClick={() => void controller.refresh()}>更新资料</button></div>
    <p>{view?.clock?.label || '本局时间尚未记录。'}{view?.clock?.tide?.label && ` · ${view.clock.tide.label}`}</p>
    {state.error && <p role="alert">{state.error}</p>}
    {(state.peerBlocked || state.worldBlocked) && <p role="status">另一项操作仍在确认中，请先查回它的结果。</p>}
    {state.attempt && <div className="notice"><p>本次旅行或等待仍待确认。</p><button className="button" disabled={state.pending || state.checking} onClick={() => void controller.check()}>查询原旅程结果</button></div>}
    <ul>{(view?.routes || []).map(route => <li key={route.route_id}>
      <strong>{route.display_label}</strong>
      <small> · {duration(route.duration_seconds)} · {sourceLabel[route.kind] || '已核定路线'}</small>
      {!route.executable && <p className="muted">{route.block?.detail || '这条路线尚未准备好。'}</p>}
    </li>)}</ul>
    <p className="muted">旅行、等待和休息请写在正文输入中，演员会结合当前场景与规则承接。</p>
    {state.result && <p role="status">{state.result.kind === 'journey_completed' ? '已到达并保存' : '等待时间已保存'} · {state.result.clock_after?.label}。</p>}
  </section>;
}
