import React, { useEffect, useState, useSyncExternalStore } from 'react';
import { memoryManagementUnknown } from './memory-management-controller.js';
import './memory-management.css';

const LEVELS = { known: '确知', reported: '转述', suspected: '怀疑', unknown: '未知 / 撤回' };
const KINDS = { promise: '承诺', secret: '秘密', conflict: '冲突', relation: '关系', open_question: '未决问题', event: '事件' };
const selectedKeys = (state, gid) => state.selections.find(row => row.group_id === gid)?.page_keys || [];

function Evidence({ rows, selected, setSelected }) {
  return <fieldset className="mm-evidence"><legend>已发生的依据</legend><p>选择明确支持本次更正或告知的原记录；引用本身仍须核对含义。</p>
    {rows.length ? rows.map(row => <label key={row.event_id}><input type="checkbox" checked={selected.includes(row.event_id)}
      onChange={e => setSelected(e.target.checked ? [...selected, row.event_id] : selected.filter(x => x !== row.event_id))} />
      <span>{row.text}<small>{row.type} · {row.event_id}</small></span></label>) : <p>最近的记录中没有可选依据。</p>}
  </fieldset>;
}

function FactEditor({ controller, row, evidence, disabled }) {
  const [text, setText] = useState(row.fact.text || ''), [conditions, setConditions] = useState(row.fact.conditions || '');
  const [kind, setKind] = useState(row.fact.kind), [status, setStatus] = useState(row.fact.status);
  const [reason, setReason] = useState(''), [sources, setSources] = useState([]);
  const people = Object.keys(row.knowledge), [person, setPerson] = useState(people[0] || '');
  const [level, setLevel] = useState(row.knowledge[people[0]]?.level || 'unknown');
  const [basis, setBasis] = useState(''), [attributed, setAttributed] = useState('');
  return <section className="mm-fact"><h4>{row.fact.text}</h4><p className="mm-muted">{row.fact_ref}</p>
    <div className="mm-knowledge">{people.map(who => <p key={who}><strong>{who}</strong>：{LEVELS[row.knowledge[who].level] || '未知'}
      {row.knowledge[who].basis && <small>依据：{row.knowledge[who].basis}</small>}</p>)}</div>
    <Evidence rows={evidence} selected={sources} setSelected={setSources} />
    <details><summary>更正事实、条件或兑现状态</summary><form onSubmit={e => { e.preventDefault(); void controller.reviseFact(row,
      { text, conditions, kind, status }, reason, sources); }}>
      <label>事实<textarea value={text} onChange={e => setText(e.target.value)} maxLength={65536} required /></label>
      <label>条件<textarea value={conditions} onChange={e => setConditions(e.target.value)} maxLength={65536} /></label>
      <div className="mm-fields"><label>类别<select value={kind} onChange={e => setKind(e.target.value)}>{Object.entries(KINDS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        <label>兑现状态<select value={status} onChange={e => setStatus(e.target.value)}><option value="open">仍待处理</option><option value="resolved">已解决 / 兑现</option></select></label></div>
      <label>更正说明<textarea value={reason} onChange={e => setReason(e.target.value)} maxLength={65536} required /></label>
      <p>更正保留原页和原文，人物知情仍按各自的有效依据判断。</p><button type="submit" className="button" disabled={disabled || !text.trim() || !reason.trim()}>保存更正</button>
    </form></details>
    <details><summary>告知、标记怀疑或撤回知情</summary><form onSubmit={e => { e.preventDefault(); void controller.declareKnowledge(row, person, level, sources, basis, attributed); }}>
      <div className="mm-fields"><label>人物<select value={person} onChange={e => { setPerson(e.target.value); setLevel(row.knowledge[e.target.value]?.level || 'unknown'); }}>{people.map(who => <option key={who}>{who}</option>)}</select></label>
        <label>状态<select value={level} onChange={e => setLevel(e.target.value)}>{Object.entries(LEVELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label></div>
      <label>观察或告知说明<textarea value={basis} onChange={e => setBasis(e.target.value)} maxLength={65536} /></label>
      <label>转述来自谁<input value={attributed} onChange={e => setAttributed(e.target.value)} maxLength={200} /></label>
      <p>只改变所选人物；撤回后该人物在检索、摘要和原文材料中失去这条许可。</p>
      <button type="submit" className="button" disabled={disabled || !person || level !== 'unknown' && (!sources.length || !basis.trim())}>保存人物知情</button>
    </form></details>
  </section>;
}

function HistoryLibrary({ controller, state, disabled }) {
  const [confirmed, setConfirmed] = useState(false), [newCall, setNewCall] = useState(false);
  const group = state.group?.group, keys = group ? selectedKeys(state, group.group_id) : [];
  const rawKeys = group ? group.pages.flatMap((p, n) => !p.facts?.length && keys.includes(state.group.selection_keys[n]) ? [state.group.selection_keys[n]] : []) : [];
  const uncertain = state.attempt?.state === 'unknown' || state.view.history_jobs?.some(memoryManagementUnknown);
  useEffect(() => { setConfirmed(false); setNewCall(false); }, [group?.group_id, JSON.stringify(rawKeys)]);
  return <section className="mm-library"><h3>历史资料库</h3><p>先选组查看原页，再逐页选择本局继承的材料。资料库与这一局的经历分别保留。</p>
    <div className="mm-library-layout"><ul className="mm-list" aria-label="历史组">{state.view.library.groups.map(g => <li key={g.group_id}>
      <button type="button" className="button small" onClick={() => void controller.openGroup(g.group_id)}>{g.label} · {g.pages}页</button>
      {state.view.library.selected_group_ids.includes(g.group_id) && <span> 本局已选</span>}</li>)}</ul>
      {group && <section className="mm-source"><h4>{group.label}</h4>{group.pages.map((page, n) => {
        const key = state.group.selection_keys[n];
        return <details key={key + ':' + n}><summary><label onClick={e => e.stopPropagation()}><input type="checkbox" checked={keys.includes(key)} disabled={disabled}
          onChange={e => controller.togglePage(group.group_id, key, e.target.checked)} />{page.title} · {page.processing === 'ready' ? '已有事实' : '保留原文'}</label></summary>
          <p className="mm-origin">{page.origin.system} / {page.origin.group_key} / {page.origin.page_key}</p><pre>{page.raw}</pre>
          {(page.facts || []).map((f, i) => <p key={i}>{f.text}{f.conditions && `（${f.conditions}）`}<small>知情：{f.known_by?.join('、') || '未声明'}</small></p>)}</details>;
      })}<p>选择保留原页完整身份、事实和知情版本。冲突时须选定其中一版。</p>
        <div className="mm-action"><button type="button" className="button primary" disabled={disabled || ['unknown', 'running'].includes(state.attempt?.state) || !state.selections.length} onClick={() => void controller.inherit()}>在本局继承所选页</button>
          <button type="button" className="button" disabled={disabled || ['unknown', 'running'].includes(state.attempt?.state)} onClick={() => void controller.stopInheritance()}>停止本局历史继承</button></div>
        <fieldset><legend>处理选中原文</legend><p>每个所选原页调用一次记忆模型；原页保留，处理后仍需明确继承新组。</p>
          <label><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} />我确认处理 {rawKeys.length} 页原文会调用模型并可能计费</label>
          {uncertain && <label><input type="checkbox" checked={newCall} onChange={e => setNewCall(e.target.checked)} />原结果未知，仍明确另开新调用；旧记录继续保留</label>}
          <button type="button" className="button" disabled={disabled || state.view.busy || !rawKeys.length || !confirmed || uncertain && !newCall}
            onClick={() => { setConfirmed(false); setNewCall(false); void controller.processSelected(group.group_id, rawKeys, true, newCall); }}>处理所选原文</button>
        </fieldset>
      </section>}
    </div>
    {state.view.library.selection_status === 'conflict' && <p role="alert">当前旧选择含冲突版本，请重新逐页选择一版；冲突资料不会进入人物材料。</p>}
  </section>;
}

function HistoryImport({ controller, state, disabled }) {
  const [groups, setGroups] = useState([]), [partial, setPartial] = useState(false);
  useEffect(() => { setGroups([]); setPartial(false); }, [state.preview?.digest]);
  return <details className="mm-import"><summary>导入选定历史JSON</summary><p>粘贴明确选中的导出文本。预览和导入只保存资料，继承与模型处理分别确认。</p>
    <label>历史JSON<textarea value={state.document} onChange={e => controller.setDocument(e.target.value)} placeholder="粘贴 groups / pages 导出" /></label>
    <button type="button" className="button" onClick={() => void controller.preview()} disabled={!state.document.trim()}>预览资料</button>
    {state.preview && <section><p>{state.preview.pages} 页，其中 {state.preview.source_only} 页仅有原文。</p>
      {state.preview.groups.map(g => <label key={g.group_id}><input type="checkbox" checked={groups.includes(g.group_id)} onChange={e => setGroups(e.target.checked ? [...groups, g.group_id] : groups.filter(x => x !== g.group_id))} />{g.label} · {g.pages.length}页</label>)}
      {state.preview.errors.length > 0 && <><ul>{state.preview.errors.map((x, i) => <li key={i}>组 {x.group + 1}，页 {x.page === null ? '整体' : x.page + 1}：{x.detail}</li>)}</ul>
        <label><input type="checkbox" checked={partial} onChange={e => setPartial(e.target.checked)} />已核对失败项，只导入选定的可用组</label></>}
      {state.preview.conflicts.length > 0 && <p>存在同源版本差异；资料可保留，继承时必须逐页选定一版。</p>}
      <button type="button" className="button" disabled={disabled || !groups.length || state.preview.errors.length > 0 && !partial}
        onClick={() => void controller.importGroups(groups, partial)}>将选定组保存到资料库</button></section>}
  </details>;
}

export function MemoryManagementPanel({ controller, Modal, onClose }) {
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot);
  useEffect(() => { controller.setVisible(true); return () => controller.setVisible(false); }, [controller]);
  const [tab, setTab] = useState('facts');
  const disabled = !state.view || Boolean(state.unavailable || state.view.read_only || state.attempt?.state === 'submitting');
  return <Modal title="历史与事实" subtitle="核对原件，选择继承资料，并分别管理人物知道什么。" onClose={onClose} wide>
    <div className="memory-management">
      {state.unavailable && <p role="status">{state.unavailable}</p>}
      {state.error && <p className="mm-error" role="alert">{state.error}</p>}
      {state.attempt && <section className="mm-receipt" aria-live="polite"><strong>{state.attempt.state === 'submitting' ? '正在提交…' : state.attempt.state === 'complete' ? state.attempt.error ? '这次操作未开始' : '原操作已收好' : state.attempt.state === 'not_recorded' ? '尚未找到原操作记录' : state.attempt.state === 'running' ? '所选原文正在处理' : '原操作的结果还未确认'}</strong>
        <p>原操作：{state.attempt.request_id}</p>{state.attempt.state === 'unknown' && <p>模型可能已计费。查回只读原记录；新处理需要另行明确确认。</p>}
        <button type="button" className="button small" disabled={state.checking || state.attempt.state === 'submitting'} onClick={() => void controller.checkResult()}>查询原操作</button>
        {state.attempt.result?.group_id && <button type="button" className="button small" onClick={() => void controller.openGroup(state.attempt.result.group_id)}>查看处理后的组</button>}
      </section>}
      <div className="mm-action"><button type="button" className="button" disabled={state.loading} onClick={() => void controller.refresh()}>刷新资料</button>
        <button type="button" className="button" aria-pressed={tab === 'facts'} onClick={() => setTab('facts')}>本局事实与知情</button>
        <button type="button" className="button" aria-pressed={tab === 'history'} onClick={() => setTab('history')}>历史资料与继承</button></div>
      {state.loading && !state.view && <p role="status">正在读取当前手札…</p>}
      {state.view && !state.unavailable && <>
        {state.view.pages_blocked_reason === 'history_conflict' && <p role="alert">历史选择存在版本冲突。请先到“历史资料与继承”为每条来源选定一版，再查看本局事实。</p>}
        {tab === 'history' ? <><HistoryImport controller={controller} state={state} disabled={disabled} /><HistoryLibrary controller={controller} state={state} disabled={disabled} /></>
          : <section><h3>本局记忆页</h3><p>原文回查供作者核对；人物材料继续按各自有效依据裁切。</p>
            <ul className="mm-list">{state.view.pages.map(p => <li key={p.page_id}><button type="button" className="button small" onClick={() => void controller.openPage(p.page_id)}>{p.summary || p.page_id}</button> · {p.facts} 条事实 · {p.active ? '有效' : '已停用'}</li>)}</ul>
            {!state.view.pages.length && <p>本局尚无记忆页。可以先选择历史资料，再在这里核对。</p>}
            {state.page && <article className="mm-source"><h3>原页与依据</h3><p>{state.page.citation_note}</p>
              {state.page.sources.map((source, n) => <div key={source.event_id || n}><p className="mm-muted">{source.status} · {source.event_id || source.origin?.page_key}</p><pre>{source.text}</pre>{source.truncated && <p>此处为原文节选；完整外部原页可在历史组中回查。</p>}</div>)}
              {state.page.fact_rows.map(row => <FactEditor key={row.fact_ref + row.fact_version + Object.values(row.knowledge).map(x => x.knowledge_version).join('')} controller={controller} row={row} evidence={state.view.evidence} disabled={disabled || !state.page.active} />)}
            </article>}
          </section>}
        {state.view.history_jobs.length > 0 && <section><h3>历史处理记录</h3><ul className="mm-list">{state.view.history_jobs.map(job => <li key={job.job_id}>
          <strong>{job.status === 'outcome_unknown' ? '结果未知，可能已计费' : job.status === 'ok' ? '处理已完成' : '仍需核对'} · {job.request_id}</strong>
          <button type="button" className="button small" onClick={() => void controller.checkHistory(job.job_id)}>查询原记录</button>
          {job.group_id && <button type="button" className="button small" onClick={() => void controller.openGroup(job.group_id)}>查看组</button>}
          {job.can_recover_locally && <button type="button" className="button small" disabled={disabled} onClick={() => void controller.recoverHistory(job.job_id)}>收好已存材料（零模型）</button>}</li>)}</ul>
          {state.historyResult && <p role="status">原请求 {state.historyResult.request_id}：{state.historyResult.status}；查询没有重发。</p>}
        </section>}
      </>}
      <div className="dialog-actions"><button type="button" className="button" onClick={onClose}>回到记忆</button></div>
    </div>
  </Modal>;
}
