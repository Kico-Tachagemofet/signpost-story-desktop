import React, { useEffect, useRef, useState } from 'react';
import { probeExecutionNote, savedPurposeMatches } from './model-ui.js';

export function DirectorSettings({ settings, state, client, host, disabled, onSaved, onSettingsReceipt, onBusy, onDirtyChange, onModels }) {
  const [mode, setMode] = useState(settings.director?.mode || 'off');
  const [probe, setProbe] = useState(settings.director?.probe?.enabled === true);
  const [dirty, setDirty] = useState(false), [message, setMessage] = useState(''), [busy, setBusy] = useState(false);
  const working = useRef(false), active = useRef(true);
  useEffect(() => { if (!dirty) { setMode(settings.director?.mode || 'off'); setProbe(settings.director?.probe?.enabled === true); } }, [settings]);
  useEffect(() => { onDirtyChange?.(dirty); }, [dirty, onDirtyChange]);
  useEffect(() => { active.current = true; return () => { active.current = false; onDirtyChange?.(false); }; }, []);
  const save = async () => {
    if (working.current || disabled || state.readOnly) return;
    if (probe && mode !== 'on') { setMessage('正文探针需要按需导演开启。请调整模式，或关闭探针。'); return; }
    working.current = true; setBusy(true); onBusy?.(true); setMessage('');
    try {
      const result = await client.setDirectorConfig({ mode, probe: { enabled: probe } });
      if (!active.current) return;
      if (!result || result.ok === false || result.status !== 'committed' || !result.settings) throw new Error(result?.detail || '保存结果尚未确认，请查询原保存。');
      if (result.operation_id) onSettingsReceipt?.(result);
      setDirty(false); onSaved?.(result.settings); setMessage(result.synced === false ? '已保存，引擎同步待完成。' : '导演设置已保存。');
    } catch (error) {
      try { const receipt = await host?.settings?.saveStatus?.(); if (active.current && receipt?.operation_id) onSettingsReceipt?.(receipt); } catch { /* Keep the existing receipt available. */ }
      if (active.current) setMessage(error.message || '保存暂未完成。');
    }
    finally { working.current = false; if (active.current) { setBusy(false); onBusy?.(false); } }
  };
  const locked = disabled || busy || state.readOnly;
  const probeProvider = settings.providers?.find(provider => provider.id === settings.roles?.director_probe?.provider);
  const probeRole = state.director?.probe?.model_role;
  const probeExecution = savedPurposeMatches(settings, 'director_probe', probeRole) ? probeRole?.probe_execution : null;
  return <section className="settings-form director-settings" aria-label="导演与正文检查">
    <h3>导演与正文检查</h3><p>导演处理剧情和表达上的问题；探针负责在正文提交后发现需要交给导演处理的事项。</p>
    <label>导演模式<select aria-label="导演模式设置" value={mode} disabled={locked} onChange={event => { setMode(event.target.value); setDirty(true); }}>
      <option value="off">关闭</option><option value="on">按需开启</option>
      {!['off', 'on'].includes(mode) && <option value={mode}>保留现有模式 · {mode}</option>}
    </select></label><p className="field-note">按需开启后，局部问题先交轻指导，需要扩大判断时再交主导演。也可在右侧聊天窗主动讨论。</p>
    <label className="setup-check"><input type="checkbox" role="switch" aria-label="启用正文探针" checked={probe} disabled={locked} onChange={event => { setProbe(event.target.checked); setDirty(true); }} />启用正文探针</label>
    <p className="field-note">正式正文提交后增加一次检查调用，需要独立的 CLI 或 HTTP 连接。打开此设置页不会发起检查。</p>
    {probeProvider && <p className="field-note">{probeExecutionNote(probeProvider.kind, settings.roles?.director_probe?.reasoning_effort, probeExecution)}</p>}
    <div className="row wrap"><button type="button" className="button" disabled={locked} onClick={() => onModels('director')}>选择导演模型</button><button type="button" className="button" disabled={locked} onClick={() => onModels('director_probe')}>选择探针模型</button></div>
    <details><summary>旧模式与检查策略</summary><label>兼容模式<select aria-label="导演兼容模式" value={mode} disabled={locked} onChange={event => { setMode(event.target.value); setDirty(true); }}><option value="off">关闭</option><option value="on">按需开启</option><option value="shadow">影子模式 · 旧版</option><option value="pre_beat">拍前指导 · 旧版</option></select></label><p className="field-note">探针检查采用引擎的专用参数，模型连接的测试参数不覆盖检查策略。</p></details>
    {message && <p role="status">{message}</p>}
    <div className="row wrap"><button type="button" className="button primary" disabled={locked || !dirty} onClick={() => void save()}>{busy ? '保存中…' : '保存导演设置'}</button><button type="button" className="text-button" disabled={locked || !dirty} onClick={() => { setMode(settings.director?.mode || 'off'); setProbe(settings.director?.probe?.enabled === true); setDirty(false); setMessage('已放弃未保存修改。'); }}>放弃修改</button></div>
  </section>;
}
