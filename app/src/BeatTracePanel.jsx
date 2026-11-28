import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { loadBeatTrace, queryStateName, promptComposition, traceScope, traceSections, directorStatusName, directorMaterialState } from './beat-trace-client.js';

const rows = value => Array.isArray(value) ? value : [];
const contentOf = value => {
  if (typeof value === 'string') return value;
  return [value?.text, value?.prose, value?.summary, value?.content, value?.focus, value?.detail, value?.message].find(item => typeof item === 'string') || '';
};
const displayNumber = value => Number.isFinite(value) ? value.toLocaleString('zh-CN') : '当时未记录';
const roleName = value => ({ system: '系统规则', user: '本次输入', assistant: '先前答复', tool: '补读结果' })[value] || value || '消息';
const reasonName = value => ({ user_request: '你主动提出的问题', actor_request: '演员提出请求', probe: '正文检查触发',
  before_current: '本拍继续前咨询', after_previous: '上一拍之后复核', automatic: '既有调度触发' })[value] || value;

function Missing({ values }) {
  const items = rows(values).map(value => typeof value === 'string' ? value : value?.detail || value?.message || value?.name).filter(Boolean);
  return items.length > 0 ? <div className="trace-missing"><strong>记录覆盖说明</strong><ul>{items.map((value, index) => <li key={index}>{value}</li>)}</ul></div> : null;
}

function RawRecord({ value, label = '记录详情' }) {
  if (value == null) return null;
  return <details className="trace-record"><summary>{label}</summary><pre>{JSON.stringify(value, null, 2)}</pre></details>;
}

function CopyText({ text, clipboard, label = '复制原文' }) {
  const [message, setMessage] = useState('');
  const copy = async () => {
    try {
      if (clipboard) await clipboard(text);
      else if (globalThis.navigator?.clipboard?.writeText) await navigator.clipboard.writeText(text);
      else throw new Error('unavailable');
      setMessage('已复制原文');
    } catch { setMessage('复制暂未完成，可在原文中选择文字。'); }
  };
  return <span className="trace-copy"><button type="button" className="text-button" onClick={() => void copy()}>{label}</button>{message && <small role="status">{message}</small>}</span>;
}

function OriginalText({ text, clipboard, label = '展开实际原文' }) {
  if (typeof text !== 'string') return <p className="field-note">这段原文当时未保存。</p>;
  return <details className="trace-original"><summary>{label}</summary><CopyText text={text} clipboard={clipboard} /><pre tabIndex={0}>{text}</pre></details>;
}

function Usage({ usage }) {
  if (!usage || !Object.keys(usage).length) return <p className="field-note">供应商未报告 token 用量。</p>;
  const known = [['input_tokens', '输入 token'], ['prompt_tokens', '输入 token'], ['output_tokens', '输出 token'],
    ['completion_tokens', '输出 token'], ['cache_read_input_tokens', '缓存读取 token'], ['cache_creation_input_tokens', '缓存写入 token']];
  return <details className="trace-usage"><summary>供应商报告的 token 用量</summary><dl>{known.filter(([key]) => Number.isFinite(usage[key])).map(([key, label]) => <React.Fragment key={key}><dt>{label}</dt><dd>{displayNumber(usage[key])}</dd></React.Fragment>)}</dl><RawRecord value={usage} label="完整用量回执" /></details>;
}

function PromptTrace({ prompt = {}, clipboard }) {
  const messages = rows(prompt.messages), sources = rows(prompt.sources);
  const composition = useMemo(() => promptComposition(prompt), [prompt]);
  const [selectedId, setSelectedId] = useState(null), [segmentIndex, setSegmentIndex] = useState(0);
  const selected = composition.groups.find(group => group.id === selectedId) || composition.groups[0];
  const segment = selected?.segments[Math.min(segmentIndex, selected.segments.length - 1)];
  const inputTokens = prompt.usage?.input_tokens ?? prompt.usage?.prompt_tokens;
  const outputTokens = prompt.usage?.output_tokens ?? prompt.usage?.completion_tokens;
  const selectGroup = id => { setSelectedId(id); setSegmentIndex(0); };
  const colorOf = index => `var(--trace-color-${index % 7 + 1})`;
  const origin = selected?.origin;
  return <div className="trace-page" aria-label="这一拍实际提示词">
    <p className="trace-explanation">本次实际发送的文字，按已记录的来源拆分。选一项查看用途、来源和原文。</p>
    {!prompt.available ? <p className="trace-empty">这一拍未保存可回看的完整实际请求。下方保留已经记录的身份与覆盖说明。</p> : <>
      <div className="trace-measure"><strong>实际文字 {displayNumber(composition.total)} <span>字符</span></strong>
        <p>{Number.isFinite(inputTokens) ? <>已记录输入 <b>{displayNumber(inputTokens)}</b> token</> : '输入 token 当时未记录'}
          {Number.isFinite(outputTokens) && <> · 输出 <b>{displayNumber(outputTokens)}</b> token</>}</p>
        <small>组成图按 Unicode 字符计量；token 另用供应商回执，不按字符估算。</small>
      </div>
      {composition.groups.length > 0 ? <>
        <div className="trace-composition">
          <figure className="trace-composition-figure"><div className="trace-composition-chart" role="img" aria-label={`实际请求共 ${composition.total} 字符；各项占比见右侧列表`}>
            {composition.groups.map((group, index) => <span key={group.id} title={`${group.name}：${displayNumber(group.characterCount)} 字符`}
              className={selected?.id === group.id ? 'is-selected' : ''} style={{ flexGrow: group.characterCount, backgroundColor: colorOf(index) }} />)}
          </div><figcaption>实际请求组成</figcaption></figure>
          <div className="trace-composition-list"><table><thead><tr><th scope="col">内容分类</th><th scope="col">字符</th><th scope="col">占比</th></tr></thead>
            <tbody>{composition.groups.map((group, index) => <tr key={group.id} className={selected?.id === group.id ? 'is-selected' : ''}>
              <th scope="row"><button type="button" aria-pressed={selected?.id === group.id} onClick={() => selectGroup(group.id)}>
                <span className="trace-swatch" aria-hidden="true" style={{ backgroundColor: colorOf(index) }} /><span>{group.name}</span></button></th>
              <td>{displayNumber(group.characterCount)}</td><td>{(group.characterCount / composition.total * 100).toFixed(1)}%</td>
            </tr>)}</tbody><tfoot><tr><th scope="row">合计</th><td>{displayNumber(composition.total)}</td><td>100%</td></tr></tfoot>
          </table></div>
        </div>
        {selected && segment && <section className="trace-selected-detail" aria-label="所选内容详情">
          <div className="trace-detail-heading"><h3>{selected.name}</h3><span>{displayNumber(selected.characterCount)} 字符</span></div>
          <p>{selected.purpose}</p><p className="trace-source-line">来源：{selected.sourceName}{selected.revision != null && <> · 版本 {selected.revision}</>}</p>
          {origin && <p className="field-note">{typeof origin === 'string' ? origin : origin.description || origin.name || ({ builtin: '随应用提供的原件', personal: '本机个人版本', user: '本机个人版本' })[origin.kind] || '原件信息已保存，详见来源目录'}</p>}
          {selected.overlap && <p className="field-note">部分来源位置相互重叠，重叠文字归入未细分，每个字符仅计算一次。</p>}
          <div className="trace-excerpt-tools">
            {selected.segments.length > 1 ? <label>原文位置 <select value={Math.min(segmentIndex, selected.segments.length - 1)} onChange={event => setSegmentIndex(Number(event.target.value))}>
              {selected.segments.map((item, index) => <option key={index} value={index}>{index + 1} / {selected.segments.length} · 消息 {item.message_index + 1} · {roleName(item.role)} · {displayNumber(item.end - item.start)} 字符</option>)}
            </select></label> : <span>消息 {segment.message_index + 1} · {roleName(segment.role)} · {displayNumber(segment.end - segment.start)} 字符</span>}
            <CopyText key={`${selected.id}-${segmentIndex}`} text={segment.text} clipboard={clipboard} label="复制当前原文" />
          </div>
          <pre className="trace-selected-original" tabIndex={0}>{segment.text}</pre>
        </section>}
      </> : <p className="trace-empty">{composition.available ? '本次实际消息没有文字内容。' : '当前记录无法完整分段，请在下方查看完整实际消息。'}</p>}
      <details className="trace-full-messages"><summary>完整实际消息 · {messages.length} 条</summary>
        <p className="field-note">这是发送时的权威原文，保留顺序、空行与重复内容；此处不再计入组成图。</p>
        {messages.map((message, index) => <OriginalText key={index} text={message.content} clipboard={clipboard} label={`${index + 1} · ${roleName(message.role)}原文`} />)}
      </details>
      <Usage usage={prompt.usage} />
      {sources.length > 0 && <details className="trace-record"><summary>已记录的来源目录 · {sources.length} 项</summary><ul>{sources.map((source, index) => <li key={source.source_id || index}><strong>{source.name || '未命名来源'}</strong>{source.revision != null && <> · 版本 {source.revision}</>}<RawRecord value={source} label="原件与版本" /></li>)}</ul></details>}
      <RawRecord value={rows(prompt.sections)} label="已记录片段与使用位置" />
    </>}
    <Missing values={prompt.missing} />
  </div>;
}

function MemoryItems({ title, items, available, explanation }) {
  const values = rows(items);
  return <details className="trace-memory-group"><summary>{title} · {available ? `${values.length} 条` : '当时未记录'}</summary>
    {explanation && <p className="field-note">{explanation}</p>}
    {!available ? <p>这一分组当时未保存，不能据空白判断是否带入。</p> : !values.length ? <p>本次没有带入这一组条目。</p> : <ol>{values.map((item, index) => <li key={item.event_id || item.fact_id || item.id || index}>
      <strong>{item.source_name || item.title || item.name || `${title} ${index + 1}`}</strong>
      {item.source?.page_id && <p className="trace-source-line">来自记忆页 {item.source.page_id}{item.source.fact_n != null ? ` · 第 ${item.source.fact_n} 条事实` : ''}</p>}
      {!item.source?.page_id && (item.beat_id || item.source?.event_id) && <p className="trace-source-line">来自已保存的正文或事件记录，原编号见来源详情。</p>}
      {contentOf(item) && <p className="trace-memory-text">{contentOf(item)}</p>}
      {item.conditions && <p className="field-note">适用条件：{item.conditions}</p>}
      {item.knowledge?.level && <p className="field-note">知情等级：{({ known: '已知', reported: '听闻', inferred: '推断', partial: '部分可知', mixed: '按事实分别可知', unknown: '未知' })[item.knowledge.level] || item.knowledge.level}</p>}
      <RawRecord value={item} label="来源、条件与知情依据" />
    </li>)}</ol>}
  </details>;
}

function MemoryTrace({ memory = {}, prompt = {} }) {
  const packetRecorded = prompt.input_packet && typeof prompt.input_packet === 'object';
  const hasGroup = key => packetRecorded && Object.hasOwn(prompt.input_packet, key) || Object.hasOwn(memory, key) && memory[key] != null;
  const retrieval = memory.retrieval || {}, diagnostics = retrieval.diagnostics || {};
  const people = memory.memory_by_character && typeof memory.memory_by_character === 'object' ? Object.entries(memory.memory_by_character) : [];
  return <div className="trace-page" aria-label="这一拍记忆读取">
    <p className="trace-explanation">以下是这次请求保存的记忆输入。最近正文、在场要点和额外检索分别计数，人物可知内容另列。</p>
    <MemoryItems title="最近正文" items={memory.recent_beats} available={hasGroup('recent_beats')} explanation="近期直接带入的正文，不计作额外语义命中。" />
    <MemoryItems title="在场要点" items={memory.standing} available={hasGroup('standing')} explanation="本次常驻在场的事实与来源，不计作额外检索命中。" />
    <MemoryItems title="额外检索" items={memory.retrieved} available={hasGroup('retrieved')} explanation="经过本次选择、去重与知情裁剪后，实际追加的条目。" />
    <section className="trace-retrieval"><h3>本次查询状态</h3><p><strong>{retrieval.recorded === false ? queryStateName('not_recorded') : queryStateName(retrieval.query_state)}</strong></p>
      <dl>{[['candidates_before_filter', '准备候选'], ['duplicate_exclusions', '排除重复'], ['candidates_after_filter', '剩余候选'], ['items', '最终注入'], ['cache_hits', '缓存文本条数'], ['requested_queries', '提交查询文本条数'], ['provider_calls', '供应商请求次数']].filter(([key]) => Number.isFinite(diagnostics[key])).map(([key, label]) => <React.Fragment key={key}><dt>{label}</dt><dd>{displayNumber(diagnostics[key])}</dd></React.Fragment>)}</dl>
      {diagnostics.query_count_unit === 'query_texts' && <p className="field-note">查询文本条数与缓存文本条数按文字计量，不能据此推算付费请求次数。</p>}
      {diagnostics.reason && <p>{typeof diagnostics.reason === 'string' ? diagnostics.reason : contentOf(diagnostics.reason)}</p>}
      <RawRecord value={diagnostics} label="原检索诊断" /><Missing values={retrieval.missing} />
    </section>
    <h3>人物可知</h3>
    {people.length ? people.map(([id, value]) => <details className="trace-memory-group" key={id}><summary>{value?.name || value?.character_name || id}</summary>
      <MemoryItems title="最近正文" items={value?.recent_beats} available={Array.isArray(value?.recent_beats)} />
      <MemoryItems title="在场要点" items={value?.standing} available={Array.isArray(value?.standing)} />
      <MemoryItems title="额外检索" items={value?.retrieved} available={Array.isArray(value?.retrieved)} />
      <RawRecord value={value} label="人物知情原投影" />
    </details>) : <p className="trace-empty">{hasGroup('memory_by_character') ? '本次没有保存人物分别可知的条目。' : '人物知情细节当时未记录。'}</p>}
  </div>;
}

function Guidance({ value, label, presence = 'not_recorded' }) {
  if (value == null) return <p className="field-note">{presence === 'absent' ? `本拍未带入${label}。` : `当时未保存${label}的采用记录。`}</p>;
  const text = contentOf(value) || contentOf(value.reply);
  return <section className="trace-guidance"><h4>{label}</h4>{text && <p>{text}</p>}
    {value.scene_arrangement && <p>{value.scene_arrangement}</p>}
    {rows(value.techniques).length > 0 && <ul>{value.techniques.map((item, index) => <li key={index}>{contentOf(item)}</li>)}</ul>}
    {value.style && <p>{value.style}</p>}
    <RawRecord value={value} label="当时的版本、范围与来源" />
  </section>;
}

function ReadCoverage({ read, clipboard }) {
  const coverage = read.coverage || {}, results = rows(coverage.results);
  return <div className="trace-read-coverage">
    {Number.isFinite(coverage.requested) && <p>已返回 {coverage.requested} 项资料操作{Number.isFinite(coverage.read) ? `，其中 ${coverage.read} 段资料文字已实际读取` : ''}。</p>}
    {results.map((result, index) => {
      const actualText = typeof result.text === 'string' && ['ok', 'read'].includes(result.status);
      const operation = ({ materials_read: '资料读取', materials_list: '可发现目录', materials_search: '资料检索', materials_get: '资料回查' })[result.operation] || '资料操作';
      return <div key={result.read_id || index}><strong>{result.name || result.title || result.label || operation}</strong>
        <p className="field-note">{actualText ? '已实际读取文字' : ['ok', 'read'].includes(result.status) ? '目录或查询结果已返回' : ({ missing: '原资料未找到', out_of_scope: '超出本次可读范围', failed: '本次读取失败', invalid: '原读取选择无效' })[result.status] || result.status || '读取结果当时未记录'}</p>
        {result.detail && <p>{contentOf(result.detail)}</p>}
        {actualText && <OriginalText text={result.text} clipboard={clipboard} label="当时实际读取的文字" />}
        <RawRecord value={result} label="原件、页段与读取回执" />
      </div>;
    })}
    <RawRecord value={read} label="这次补读的完整原记录" />
  </div>;
}

function DirectorTask({ task, clipboard }) {
  const relation = ({ used_in_beat: '本拍已用', before_beat_consultation: '拍前咨询', after_beat_discussion: '事后讨论' })[task.relation] || '关联任务';
  const adoption = task.adoption || {}, reply = task.chat_reply || task.reply;
  return <details className="trace-director-task"><summary>{relation} · {directorStatusName(task.status)}{task.generation != null ? ` · 第 ${task.generation} 次处理` : ''}</summary>
    {task.relation === 'after_beat_discussion' && <p className="field-note">这条讨论发生在正文发表之后，不能视作本拍当时采用的指导。</p>}
    {task.question && <div><h4>当时的问题</h4><p>{contentOf(task.question)}</p></div>}
    {rows(task.reasons).length > 0 && <div><h4>触发理由</h4><ul>{task.reasons.map((reason, index) => <li key={index}>{reasonName(contentOf(reason) || reason?.kind)}</li>)}</ul></div>}
    {reply ? <div><h4>导演公开答复</h4><p>{contentOf(reply)}</p>{reply.gap && <p>仍需材料：{reply.gap}</p>}</div> : <p className="field-note">公开答复当时未记录。</p>}
    <p><strong>更新结果：</strong>{({ applied: '正式更新已采用', not_applied: '附带更新未生效', none: '仅聊天，没有更新笔记或指导' })[adoption.status] || '采用结果当时未记录'}</p>
    {adoption.reason && <p>{contentOf(adoption.reason)}</p>}
    {task.guidance && <Guidance value={task.guidance} label={task.relation === 'after_beat_discussion' ? '讨论后的指导（供后续使用）' : '本次任务给出的指导'} />}
    {rows(task.read_results).length > 0 && <details className="trace-record"><summary>按需补读 · {task.read_results.length} 条实际回执</summary>{task.read_results.map((read, index) => <ReadCoverage key={read.event_id || index} read={read} clipboard={clipboard} />)}</details>}
    {rows(task.requests).map((request, index) => <details className="trace-record" key={request.event_id || index}><summary>当时提出的问题与触发{rows(task.requests).length > 1 ? ` ${index + 1}` : ''}</summary>
      <p>{contentOf(request.user_request_body) || contentOf(request.question) || contentOf(request.issue) || '具体问题见原请求记录。'}</p>
      <RawRecord value={request} label="原判断请求" />
    </details>)}
    {rows(task.calls).map((call, index) => <details className="trace-record" key={call.call_id || index}><summary>实际调用 · {call.model || '模型名当时未记录'}</summary>
      <p className="field-note">本次已发送的上下文与按需可发现目录见原请求。目录可发现、实际读取和最终采用分别记录。</p>
      {call.request && <><PromptTrace prompt={call.request} clipboard={clipboard} /><RawRecord value={call.request.input_packet} label="当时已发送的上下文材料" /></>}
      {!call.request && <Usage usage={call.usage} />}<RawRecord value={{ ...call, request: undefined }} label="调用身份与交付状态" />
    </details>)}
    <RawRecord value={{ task_id: task.task_id, generation: task.generation, relation: task.relation, used_in_beat: task.used_in_beat, adoption }} />
    <Missing values={task.missing} />
  </details>;
}

function DirectorTrace({ director = {}, prompt = {}, clipboard }) {
  const tasks = rows(director.tasks), log = rows(director.work_log);
  const materials = [['director_guidance', 'actual_guidance', '导演指导'], ['director_reply', 'actual_reply', '导演答复'], ['direction', 'actual_direction', '旧版导演安排']]
    .map(([key, field, label]) => ({ key, label, value: director[field], presence: directorMaterialState(prompt, key, director[field]) }));
  const noneUsed = materials.every(item => item.presence === 'absent');
  return <div className="trace-page" aria-label="这一拍导演安排">
    <p className="trace-explanation">先看本拍实际采用的内容，再看拍前咨询和事后讨论。这里显示原问题、公开答复与采用结果。</p>
    <h3>本拍实际采用</h3>
    {noneUsed ? <div className="trace-director-empty"><strong>这一拍没有带入导演指导或答复。</strong><p>导演按需要参与，不会每拍重新安排。</p></div>
      : materials.map(item => <Guidance key={item.key} value={item.value} label={item.label} presence={item.presence} />)}
    <h3>关联任务</h3>
    {tasks.length ? tasks.map((task, index) => <DirectorTask key={`${task.task_id}-${task.generation}-${index}`} task={task} clipboard={clipboard} />) : <p className="trace-empty">没有可可靠关联的导演任务。不会用现在的指导补写过去。</p>}
    <h3>当时工作记录</h3>
    {log.length ? <ol className="director-work-log">{log.map((item, index) => <li key={item.event_id || index}><strong>{item.name || '导演事件'}</strong>{item.detail && <p>{contentOf(item.detail)}</p>}<small>{item.relation === 'after_beat_discussion' ? '事后讨论 · ' : ''}记录 #{item.seq ?? '未记录'}{item.ts ? ` · ${new Date(item.ts).toLocaleString('zh-CN')}` : ''}</small><RawRecord value={item} /></li>)}</ol> : <p className="trace-empty">细分工作过程当时未记录。</p>}
    <Missing values={director.missing} />
  </div>;
}

export function BeatTracePanel({ state, client, selection, section = 'prompt', onSection, onLocate, onClose, clipboard }) {
  const [value, setValue] = useState(null), [error, setError] = useState(''), [pending, setPending] = useState(false), [reload, setReload] = useState(0);
  const generation = useRef(0), heading = useRef(null), scroll = useRef(null), tabList = useRef(null), identityId = useId();
  const scope = traceScope(state), scopeKey = JSON.stringify([scope.game_id, scope.branch_id, client.epoch]);
  useEffect(() => {
    const turn = ++generation.current, controller = new AbortController();
    setValue(null); setError('');
    if (!selection?.event_id) { setPending(false); return () => controller.abort(); }
    setPending(true);
    void loadBeatTrace(client, selection.event_id, { signal: controller.signal }).then(result => {
      if (turn === generation.current && !controller.signal.aborted && result) setValue(result);
    }).catch(failure => { if (turn === generation.current && !controller.signal.aborted) setError(failure?.message || '这一拍暂未读到，请重新读取。'); })
      .finally(() => { if (turn === generation.current && !controller.signal.aborted) setPending(false); });
    return () => controller.abort();
  }, [client, scopeKey, selection?.event_id, selection?.request, reload]);
  useEffect(() => { if (selection?.event_id) heading.current?.focus({ preventScroll: true }); }, [selection?.event_id, selection?.request]);
  useEffect(() => { if (scroll.current) scroll.current.scrollTop = 0; }, [section, selection?.event_id]);
  const currentSection = traceSections.some(([key]) => key === section) ? section : 'prompt';
  return <section className="beat-trace-panel" aria-label="本拍来源">
    <header className="trace-heading"><div><h2 ref={heading} tabIndex={-1}>{selection?.event_id ? `第 ${String(selection.number || '').padStart(2, '0')} 拍 · 本拍来源` : '本拍来源'}</h2>
      <p className="trace-actual-model">实际模型：{value?.beat.model || (pending ? '正在读取…' : '当时未记录')}</p><p>只读原记录 · 查看不会启动模型</p></div>
      <div className="trace-heading-actions">{selection?.event_id && <><button type="button" className="text-button" onClick={() => { onClose?.(); onLocate?.(selection.event_id); }}>返回正文</button><button type="button" className="text-button" disabled={pending} onClick={() => setReload(value => value + 1)}>刷新原记录</button></>}
        {onClose && <button type="button" className="trace-close" onClick={onClose} aria-label="关闭本拍来源">关闭</button>}
      </div></header>
    <nav className="trace-tabs" role="tablist" ref={tabList} aria-label="本拍来源内容" onKeyDown={event => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
      event.preventDefault();
      const buttons = [...tabList.current.querySelectorAll('[role="tab"]')], index = buttons.indexOf(document.activeElement);
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1 : (index + (event.key === 'ArrowRight' ? 1 : -1) + buttons.length) % buttons.length;
      onSection?.(traceSections[next][0]); buttons[next]?.focus();
    }}>{traceSections.map(([key, label]) => <button key={key} type="button" role="tab" id={`${identityId}-tab-${key}`} aria-controls={`${identityId}-page`} aria-selected={currentSection === key} tabIndex={currentSection === key ? 0 : -1} onClick={() => onSection?.(key)}>{label}</button>)}</nav>
    <div className="trace-scroll" ref={scroll} role="tabpanel" id={`${identityId}-page`} aria-labelledby={`${identityId}-tab-${currentSection}`}>
      {!selection?.event_id && <div className="trace-page trace-empty"><h3>选择一拍，查看它的来源</h3><p>在正文右上角点“···”，选择实际提示词、记忆读取或导演安排。</p></div>}
      {pending && <div className="trace-loading" role="status"><strong>正在读取这一拍的原记录…</strong><span /><span /><span /></div>}
      {error && <div className="trace-error" role="alert"><p>这一拍暂未读到：{error}</p><button type="button" className="button small" onClick={() => setReload(value => value + 1)}>重新读取这一拍</button></div>}
      {value && <>
        {currentSection === 'prompt' ? <PromptTrace key={`${selection.event_id}-prompt`} prompt={value.prompt} clipboard={clipboard} /> : currentSection === 'memory' ? <MemoryTrace memory={value.memory} prompt={value.prompt} /> : <DirectorTrace director={value.director} prompt={value.prompt} clipboard={clipboard} />}
        <details className="trace-identity"><summary>原请求定位与技术身份{value.beat.source_branch_id !== scope.branch_id ? ' · 来自祖先分支' : ''}</summary><p>{value.prompt?.exact ? '已定位本拍实际请求' : '已定位本拍，部分记录缺失'}</p><dl>
          <dt>当前手札分支</dt><dd>{scope.branch_id}</dd><dt>此拍原始分支</dt><dd>{value.beat.source_branch_id || '当时未记录'}</dd>
          <dt>原调用</dt><dd>{value.beat.call_id || '当时未记录'}</dd><dt>实际尝试</dt><dd>{value.beat.model_attempt_id || '未能唯一定位'}</dd>
          <dt>场景</dt><dd>{value.beat.scene_id || '当时未记录'}</dd>
        </dl></details>
      </>}
    </div>
  </section>;
}

export function BeatTraceModal({ onClose, ...props }) {
  const dialog = useRef(null), close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const opener = document.activeElement, element = dialog.current;
    element.showModal();
    element.querySelector('h2')?.focus({ preventScroll: true });
    return () => {
      element.close();
      if (opener?.isConnected && !opener.disabled && opener.getClientRects().length) opener.focus?.({ preventScroll: true });
      else document.querySelector('.beat-more, [data-return-focus]')?.focus?.({ preventScroll: true });
    };
  }, []);
  return createPortal(<dialog ref={dialog} className="beat-trace-dialog" aria-label="本拍来源" onCancel={event => { event.preventDefault(); close.current?.(); }} onKeyDown={event => {
    if (event.key !== 'Tab') return;
    const controls = [...dialog.current.querySelectorAll('button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]')]
      .filter(element => element.tabIndex >= 0 && element.getClientRects().length);
    if (!controls.length) { event.preventDefault(); return; }
    const first = controls[0], last = controls.at(-1), active = document.activeElement;
    if (event.shiftKey && (active === first || !controls.includes(active))) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && (active === last || !controls.includes(active))) { event.preventDefault(); first.focus(); }
  }}><BeatTracePanel {...props} onClose={onClose} /></dialog>, document.body);
}
