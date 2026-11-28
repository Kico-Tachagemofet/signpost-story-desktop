import React, { useEffect, useRef, useState } from 'react';
import { OpeningSceneCard } from './OpeningSceneCard.jsx';
import { buildOpeningBody, knownOpeningRejection, openingQueryId, openingTicketSettled, readOpeningTickets, sameOpeningScene, storeOpeningTicket } from './scene-opening.js';

const storage = () => { try { return globalThis.localStorage; } catch { return null; } };
const terminalMarker = events => events.findLast(row => ['player.action', 'action.narration_requested', 'narration.rendered', 'beat.failed', 'scene.entered', 'record.voided', 'model.call_recorded'].includes(row.type) || row.type?.startsWith('director.'))?.event_id || null;

export function OpeningScene({ state, client, host, empty, actors, moduleLabel, locationLabel, onOpenSettings, onOpenDirector }) {
  const [ticket, setTicket] = useState(null), [busy, setBusy] = useState(false), [message, setMessage] = useState('');
  const [history, setHistory] = useState([]);
  const [modelStatus, setModelStatus] = useState('配置就绪状态尚未读回');
  const generation = useRef(0), working = useRef(false), currentTicket = useRef(null), lastScope = useRef(null);
  const scopeKey = JSON.stringify([state.game?.game_id, state.game?.branch_id, client.epoch]);
  const eligible = Boolean(state.game && state.connected && !state.loading && !state.readOnly && !state.sidebarImporting && !state.recovery && !state.openFailure && state.endpoint?.status === 'ready');
  const marker = terminalMarker(state.events || []), view = state.opening;
  const unresolved = Boolean(ticket && !['recorded', 'rejected'].includes(ticket.phase));
  const belongs = view?.source && sameOpeningScene(state, view.source);
  const persist = value => { storeOpeningTicket(state, value, storage()); currentTicket.current = value; setTicket(value);
    setHistory(old => [...old.filter(row => row.body.request_id !== value.body.request_id), value]); };
  const read = async (record = currentTicket.current, currentOnly = false) => {
    if (!eligible || working.current) return;
    const epoch = generation.current, clientEpoch = client.epoch;
    working.current = true; setBusy(true); setMessage('');
    try {
      const result = await client.getSceneOpening(currentOnly ? null : openingQueryId(record), currentOnly ? null : record);
      if (epoch !== generation.current || clientEpoch !== client.epoch || !result) return;
      if (currentOnly) { currentTicket.current = null; setTicket(null); setMessage('已刷新当前场景，之前的开场记录仍保留。'); }
      else if (record && openingTicketSettled(record, result)) persist({ ...record, phase: 'recorded', opening_request_id: result.opening_request_id || openingQueryId(record) });
      if (record && !openingTicketSettled(record, result)) setMessage('结果还未确认，请刷新状态查看；刷新不会再次调用模型。');
    } catch (failure) { if (epoch === generation.current && clientEpoch === client.epoch) setMessage(failure?.message || '开场状态暂未读到，请刷新状态。'); }
    finally { if (epoch === generation.current && clientEpoch === client.epoch) { working.current = false; setBusy(false); } }
  };
  useEffect(() => {
    if (lastScope.current !== scopeKey) {
      generation.current++; working.current = false; setBusy(false); setMessage(''); lastScope.current = scopeKey;
      const records = readOpeningTickets(state, storage()), saved = records.at(-1) || null;
      setHistory(records);
      currentTicket.current = saved; setTicket(saved);
    }
    if (eligible && (empty || currentTicket.current && !['recorded', 'rejected'].includes(currentTicket.current.phase))) void read();
    return () => { generation.current++; working.current = false; };
  }, [scopeKey, eligible, marker, empty]);
  useEffect(() => {
    if (!eligible || !empty || !host.models?.describe) return;
    let active = true;
    host.models.describe().then(result => { if (!active) return; const actor = result?.purposes?.find(row => row.purpose === 'beat');
      setModelStatus(!actor ? '演员配置尚未读回' : actor.state === 'ready' ? `已配置 · ${actor.model || 'CLI默认型号'}` : actor.issues?.map(row => row.detail).join('；') || '演员连接尚未就绪');
    }).catch(() => { if (active) setModelStatus('演员配置尚未读回；可打开设置核对'); });
    return () => { active = false; };
  }, [scopeKey, eligible, empty, state.settings, host]);
  const act = async operation => {
    if (!eligible || working.current || unresolved || state.openingOutcomeUnknown) return;
    let body; try { body = buildOpeningBody(state, view, operation, `opening-${crypto.randomUUID()}`); }
    catch (failure) { setMessage(failure.message); return; }
    const original = { schema: 'scene-opening-ticket/1', body, opening_request_id: view.opening_request_id || null,
      previous_call_id: view.call_id || null, phase: 'prepared' };
    persist(original); working.current = true; setBusy(true); setMessage('');
    const epoch = generation.current, clientEpoch = client.epoch;
    try {
      const result = await client.actSceneOpening(body);
      if (epoch !== generation.current || clientEpoch !== client.epoch || !result) return;
      persist({ ...original, phase: 'recorded', opening_request_id: result.opening_request_id || openingQueryId(original) });
      setMessage(result.status === 'completed' ? '开场正文已保存。' : '开场状态已更新。');
    } catch (failure) {
      const saved = { ...original, phase: knownOpeningRejection(failure) ? 'rejected' : 'outcome_unknown' };
      storeOpeningTicket(state, saved, storage());
      if (epoch === generation.current && clientEpoch === client.epoch) { persist(saved); setMessage(`${failure?.message || '这次开场结果还未确认。'} 请刷新状态查看，原操作仍保留。`); }
    } finally { if (epoch === generation.current && clientEpoch === client.epoch) { working.current = false; setBusy(false); } }
  };
  const retryDirector = async () => {
    if (!eligible || working.current || !view?.director_task_id || state.director?.busy) return;
    working.current = true; setBusy(true); setMessage('');
    const epoch = generation.current, clientEpoch = client.epoch;
    try {
      await client.retryDirectorTask(view.director_task_id);
      if (epoch !== generation.current || clientEpoch !== client.epoch) return;
      setMessage('已发起重试导演开场，正在等待结果…');
      await read(null, false);
    } catch (failure) {
      if (epoch === generation.current && clientEpoch === client.epoch) {
        setMessage(failure?.message || '导演重试暂未发起，请查看导演问题。');
      }
    } finally {
      if (epoch === generation.current && clientEpoch === client.epoch) { working.current = false; setBusy(false); }
    }
  };
  if (!empty && !unresolved && !state.openingOutcomeUnknown) return null;
  const shown = view && { ...view, can_start: belongs && view.can_start && !unresolved && !state.openingOutcomeUnknown,
    allowed_actions: belongs && !unresolved && !state.openingOutcomeUnknown ? view.allowed_actions : [] };
  return <>
    <OpeningSceneCard view={shown} moduleLabel={moduleLabel} locationLabel={locationLabel} actors={actors} modelStatus={modelStatus}
      busy={busy} disabled={!eligible || state.submitting} message={state.openingError || message} onStart={() => void act('start')} onContinue={() => void act('continue')} onRetryDirector={() => void retryDirector()} onCancel={() => void act('cancel')}
      onQuery={() => void read()} onOpenSettings={onOpenSettings} onOpenDirector={onOpenDirector} />
    {history.length > 0 && <details className="opening-operation-history"><summary>之前的开场记录</summary>{history.map(row => <p key={row.body.request_id}><button type="button" className="text-button" disabled={busy || !eligible} onClick={() => { currentTicket.current = row; setTicket(row); void read(row); }}>查询 {row.body.request_id}</button> · {({ start: '载入', continue: '继续', cancel: '取消' })[row.body.operation]} · {({ prepared: '原编号已保留', outcome_unknown: '结果待确认', recorded: '状态已读回', rejected: '本次未完成' })[row.phase] || '原记录'}</p>)}</details>}
    {(ticket || view?.status === 'stale' || view?.source && !belongs) && <details className="opening-operation-history"><summary>查看当前场景</summary><p className="field-note">可以刷新当前场景，之前的开场记录仍保留。</p><button type="button" className="text-button" disabled={busy || !eligible} onClick={() => void read(null, true)}>刷新当前场景</button><span className="field-note">不调用模型</span></details>}
  </>;
}
