import React, { useEffect, useRef, useState } from 'react';
import { EditorView } from '@codemirror/view';
import { createSourceEditorState, expandSources, foldState, historyStatus, rawInsertions, redoSourceEdit, restoreSourceTexts, setSourceFold, sourceState, sourceTexts, undoSourceEdit } from './source-editor.js';
import { editorText, occurrenceOffsets } from './source-document.js';

export function SourceDocument({ documentKey, sources, sections, readOnly, apiRef, onChange, onSave, onNotice, onHistory }) {
  const host = useRef(null), rail = useRef(null), viewRef = useRef(null), callbacks = useRef(null), cache = useRef(new Map()), activeKey = useRef(documentKey), scheduleRef = useRef(() => {});
  const [labels, setLabels] = useState([]), [selectedSource, setSelectedSource] = useState(sources[0]?.source_key || '');
  callbacks.current = { documentKey, sources, sections, readOnly, onChange, onSave, onNotice, onHistory };
  const makeState = () => createSourceEditorState({ sources: callbacks.current.sources, sections: callbacks.current.sections, readOnly: callbacks.current.readOnly || !callbacks.current.sources.length,
    onChange: value => callbacks.current.onChange?.(value), onNotice: value => callbacks.current.onNotice?.(value), onSave: () => callbacks.current.onSave?.(), onLayout: () => scheduleRef.current() });
  useEffect(() => {
    let frame = 0, lastLabels = '', lastHistory = '';
    const view = new EditorView({ parent: host.current, state: makeState() }); viewRef.current = view;
    const measure = () => {
      frame = 0;
      view.requestMeasure({ read() {
        const box = rail.current.getBoundingClientRect(), ranges = view.state.field(sourceState).ranges, documentTop = view.documentTop - box.top, folded = view.state.field(foldState);
        return { history: historyStatus(view.state), labels: ranges.map((source, index) => {
          const top = documentTop + view.lineBlockAt(source.from).top;
          const bottom = documentTop + (index + 1 < ranges.length ? view.lineBlockAt(ranges[index + 1].from).top : view.contentHeight);
          const labelTop = Math.round(Math.min(Math.max(top, 4), bottom - 44));
          return { key: source.source_key, top: labelTop, visible: bottom > 0 && top < box.height && labelTop >= 0 && labelTop + 44 <= box.height, folded: folded.has(source.source_key) };
        }) };
      }, write(result) {
        const labelJSON = JSON.stringify(result.labels), historyJSON = JSON.stringify(result.history);
        if (labelJSON !== lastLabels) { lastLabels = labelJSON; setLabels(result.labels); }
        if (historyJSON !== lastHistory) { lastHistory = historyJSON; callbacks.current.onHistory?.(result.history); }
      } });
    };
    const schedule = () => { if (!frame) frame = requestAnimationFrame(measure); };
    scheduleRef.current = schedule;
    const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(schedule) : null;
    observer?.observe(host.current); observer?.observe(rail.current);
    view.scrollDOM.addEventListener('scroll', schedule, { passive: true });
    apiRef.current = { undo: () => undoSourceEdit(view), redo: () => redoSourceEdit(view), expandAll: () => expandSources(view),
      fold: (key, value) => setSourceFold(view, key, value), restore: saved => restoreSourceTexts(view, saved),
      inspect: () => ({ sources: sourceTexts(view.state), ranges: view.state.field(sourceState).ranges.map(source => ({ source_key: source.source_key, from: source.from, to: source.to })), folded: [...view.state.field(foldState)], doc: view.state.doc.toString(), readOnly: view.state.readOnly }),
      focusSource(key) { const source = view.state.field(sourceState).ranges.find(row => row.source_key === key); if (source) { setSelectedSource(key); setSourceFold(view, key, false); view.dispatch({ selection: { anchor: source.from }, scrollIntoView: true }); view.focus(); } },
      focusOccurrence(key, occurrence, unit) {
        const source = view.state.field(sourceState).ranges.find(row => row.source_key === key), raw = callbacks.current.sources.find(row => row.source_key === key)?.text;
        if (!source || typeof raw !== 'string') return false;
        const offsets = occurrenceOffsets(raw, occurrence, unit); if (!offsets) return false;
        setSelectedSource(key); setSourceFold(view, key, false);
        view.dispatch({ selection: { anchor: source.from + editorText(raw.slice(0, offsets.from)).length, head: source.from + editorText(raw.slice(0, offsets.to)).length }, scrollIntoView: true }); view.focus(); return true;
      },
      // Used only by the explicit fake-data demo's regression hook.
      replaceSelection(from, to, raw) { const insert = editorText(raw); view.dispatch({ changes: { from, to, insert }, selection: { anchor: from + insert.length }, annotations: rawInsertions.of([{ from, to, raw }]), userEvent: 'input.test-intent' }); },
    };
    schedule();
    return () => { if (frame) cancelAnimationFrame(frame); observer?.disconnect(); view.scrollDOM.removeEventListener('scroll', schedule); cache.current.clear(); apiRef.current = null; viewRef.current = null; scheduleRef.current = () => {}; view.destroy(); };
  }, []);
  useEffect(() => {
    const view = viewRef.current;
    if (!view || activeKey.current === documentKey) return;
    cache.current.set(activeKey.current, view.state);
    view.setState(cache.current.get(documentKey) || makeState()); activeKey.current = documentKey;
    // Keep the draft undo state and at most a handful of immutable previews.
    for (const key of [...cache.current.keys()]) if (cache.current.size > 5 && !key.startsWith('draft:') && key !== documentKey) cache.current.delete(key);
    scheduleRef.current();
  }, [documentKey]);
  useEffect(() => { if (!sources.some(source => source.source_key === selectedSource)) setSelectedSource(sources[0]?.source_key || ''); }, [documentKey, sources, selectedSource]);
  const meta = new Map(sections.map(section => [section.source_key, section])), sourceMap = new Map(sources.map(source => [source.source_key, source]));
  const selected = sourceMap.get(selectedSource) || sources[0], selectedMeta = selected && meta.get(selected.source_key);
  const occurrenceText = occurrence => occurrence.kind === 'resident' ? `常驻 · 第 ${occurrence.index + 1} 段`
    : occurrence.kind === 'package' ? `${occurrence.package_name || occurrence.package_id} · 第 ${occurrence.index + 1} 段`
      : `${occurrence.source_id || '来源未记录'} · ${occurrence.revision || '版本未记录'}`;
  return <div className="pe-document-layout"><div className="pe-document-frame" data-document-key={documentKey}>
    <nav className="pe-source-rail" ref={rail} aria-label="提示词来源">{labels.map(label => {
      const section = meta.get(label.key), source = sourceMap.get(label.key); if (!section || !source) return null;
      const readonly = readOnly || source.access !== 'editable';
      return <div key={label.key} className={`pe-source-label pe-label-${section.tone}`} style={{ top: label.top }} hidden={!label.visible} data-source-key={label.key}>
        <button type="button" className="pe-fold-toggle" aria-label={`${label.folded ? '展开' : '折叠'}${section.title}`} aria-expanded={!label.folded} onClick={() => apiRef.current?.fold(label.key, !label.folded)}>{label.folded ? '+' : '−'}</button>
        <button type="button" className="pe-source-select" title={section.title} onClick={() => setSelectedSource(label.key)}>{section.title}</button><code title={label.key}>{label.key}</code><span>{source.technical_protocol ? '技术交付协议 · 只读' : source.kind === 'generated' ? '实际内容 · 只读' : readonly ? '来源 · 只读' : `可编辑 · ${source.revision == null ? '未保存' : `v${source.revision}`}`}</span>
      </div>;
    })}</nav>
    <div className="pe-code-host" ref={host} />
  </div><aside className="pe-provenance" aria-label="来源与使用位置">
    <h3>来源与使用位置</h3>
    {selected ? <>
      <label>查看来源<select value={selected.source_key} onChange={event => setSelectedSource(event.target.value)}>{sources.map(source => <option key={source.source_key} value={source.source_key}>{meta.get(source.source_key)?.title || source.source_key}</option>)}</select></label>
      <strong>{selectedMeta?.title}</strong><code>{selected.source_key}</code>
      <dl><dt>来源版本</dt><dd>{selected.revision ?? '尚未保存'}</dd>
        {selected.original_revision != null && <><dt>内置原件</dt><dd>版本 {selected.original_revision}</dd></>}
        {selected.origin && <><dt>当前用稿</dt><dd>{selected.origin === 'builtin' ? '内置原件' : '个人版本'}</dd></>}
        <dt>应用配置</dt><dd>{selected.applied_config_revision ?? '此范围尚未采用工具箱 / 未记录'}</dd>
        {selected.saved_config_revision != null && <><dt>保存配置</dt><dd>{selected.saved_config_revision}</dd></>}
        {selected.derived_from && <><dt>源自</dt><dd>{selected.derived_from.source_id || selected.derived_from.package_id || selected.derived_from.id || '原记录'} · {selected.derived_from.revision ?? selected.derived_from.version ?? '未记录'}</dd></>}
        {selected.provenance?.path && <><dt>原件位置</dt><dd>{selected.provenance.path}{Array.isArray(selected.provenance.lines) ? ` · 行 ${selected.provenance.lines.join('–')}` : ''}</dd></>}
        {selected.provenance?.source_version && <><dt>来源记录</dt><dd>{selected.provenance.source_version}</dd></>}
      </dl>
      {selected.kind === 'generated' ? <>
        <p>原记录的位置单位：{selected.coordinate_unit === 'unicode_codepoint' ? 'Unicode 码点（跳转时换算）' : selected.coordinate_unit || '未提供'}</p>
        {selected.occurrences?.length ? <ul>{selected.occurrences.map((occurrence, index) => <li key={`${occurrence.source_id}-${index}`}>
          <span>{occurrenceText(occurrence)} · [{occurrence.start}, {occurrence.end})</span>
          <button type="button" disabled={!occurrenceOffsets(selected.text, occurrence, selected.coordinate_unit)} onClick={() => apiRef.current?.focusOccurrence(selected.source_key, occurrence, selected.coordinate_unit)}>跳到原记录位置</button>
        </li>)}</ul> : <p>原记录未提供来源位置；正文仍可完整查看。</p>}
      </> : <>
        <p>已保存的共享位置</p>{selected.occurrences?.length ? <ul>{selected.occurrences.map((occurrence, index) => <li key={index}>{occurrenceText(occurrence)}</li>)}</ul> : <p>尚未加入保存配置的常驻或完整包。</p>}
        {selected.draft_occurrences?.length > 0 && <details><summary>待保存配置的位置</summary><ul>{selected.draft_occurrences.map((occurrence, index) => <li key={index}>{occurrenceText(occurrence)}</li>)}</ul></details>}
        <p>{selected.technical_protocol ? '技术交付协议由业务层提供，这里只读展示。' : '同一来源只编辑一份。修改后会影响引用此来源的完整包；保存后另行应用。'}</p>
      </>}
    </> : <p>这个视图没有来源。</p>}
  </aside></div>;
}
