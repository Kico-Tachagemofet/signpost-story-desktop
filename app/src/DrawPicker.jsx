import React, { useState } from 'react';
import { spiritTools, toolLabel } from './sidebar.js';

export function DrawPicker({ Modal, status, initialSelection = ['tarot'], supplementEligible = false, blockReason = '',
  batch = null, busy = false, onClose, onConfirm, onSelectionChange, onRecover, onSettings }) {
  const [selected, setSelected] = useState(initialSelection);
  const rows = status?.tools || [], pending = Boolean(batch?.items?.some(item => ['pending', 'unknown'].includes(item.phase)));
  const reasonFor = (tool, currentSelected = selected) => {
    const available = rows.find(row => row.id === tool.id);
    if (!available) return '工具状态正在读取…';
    if (available.available === false) return available.detail || available.reason || '资料尚未就绪';
    if (tool.id === 'supplement' && !supplementEligible && !currentSelected.includes('tarot')) return '需先勾选塔罗，或当前已有抽到奇迹牌的塔罗结果';
    return '';
  };
  const toggleTool = (toolId, nextChecked) => {
    setSelected(values => {
      let next = nextChecked ? [...new Set([...values, toolId])] : values.filter(id => id !== toolId);
      if (toolId === 'tarot' && !nextChecked && !supplementEligible) next = next.filter(id => id !== 'supplement');
      const ordered = spiritTools.filter(tool => next.includes(tool.id)).map(tool => tool.id);
      onSelectionChange?.(ordered);
      return ordered;
    });
  };
  const selectedReason = spiritTools.filter(tool => selected.includes(tool.id)).map(tool => reasonFor(tool, selected)).find(Boolean);
  return <Modal title={pending ? '继续完成本组抽取' : '占卜方式说明与组合'} subtitle="默认记住你的常用组合；面板上可直接点胶囊一键抽取。" onClose={() => { if (!busy) onClose(); }}>
    {pending ? <>
      <p className="field-note">已抽出的结果会保留，点击继续将补完剩余项目。</p>
      <ol className="spirit-draw-progress">{batch.items.map((item, idx) => <li key={item.payload?.request_id || idx}>{toolLabel(item.tool)} · {({ completed: '已完成', pending: '待抽取', unknown: '待确认', stopped: '已暂停', not_executed: '未执行' })[item.phase] || item.phase}</li>)}</ol>
    </> : <fieldset className="spirit-draw-choices" disabled={busy}>
      <legend className="sr-only">选择占卜系统</legend>
      {spiritTools.map(tool => {
        const reason = reasonFor(tool, selected), checked = selected.includes(tool.id);
        return <label key={tool.id} className={reason ? 'unavailable' : ''}>
          <input type="checkbox" checked={checked} disabled={Boolean(reason) && !checked}
            onChange={event => toggleTool(tool.id, event.target.checked)} />
          <span>
            <strong>{tool.label}</strong>
            <small>{reason || (tool.id === 'supplement' ? '主牌出现奇迹牌时自动补抽，否则安静跳过' : tool.caption)}</small>
          </span>
        </label>;
      })}
    </fieldset>}
    {!pending && <p className="field-note">{selected.length ? `当前记忆组合：${spiritTools.filter(tool => selected.includes(tool.id)).map(tool => tool.label).join('、')}` : '请至少勾选一种占卜方式。'}</p>}
    {blockReason && <p className="field-error" role="status">{blockReason}</p>}
    {!pending && selectedReason && <p className="field-note">{selectedReason}</p>}
    <div className="dialog-actions">
      <button type="button" className="button" disabled={busy} onClick={onClose}>{pending ? '稍后处理' : '保存组合并返回'}</button>
      {onSettings && <button type="button" className="text-button" disabled={busy} onClick={onSettings}>字卡与对象设置</button>}
      <button type="button" className="button primary" disabled={busy || Boolean(blockReason) || !pending && (!selected.length || Boolean(selectedReason))}
        onClick={() => pending ? onRecover() : onConfirm(spiritTools.filter(tool => selected.includes(tool.id)).map(tool => tool.id))}>
        {busy ? '正在抽取…' : pending ? '继续完成抽取' : `立即抽取（${selected.length} 项）`}
      </button>
    </div>
  </Modal>;
}
