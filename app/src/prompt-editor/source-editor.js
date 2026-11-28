import { Annotation, EditorSelection, EditorState, Facet, Prec, RangeSet, StateEffect, StateField, Transaction } from '@codemirror/state';
import { Decoration, EditorView, GutterMarker, WidgetType, drawSelection, dropCursor, keymap, lineNumberMarkers, lineNumbers } from '@codemirror/view';
import { defaultKeymap, history, historyKeymap, invertedEffects, isolateHistory, redo, redoDepth, undo, undoDepth } from '@codemirror/commands';
import { compileSources, editorText, projectChanges } from './source-document.js';

export const rawInsertions = Annotation.define();
const restoreRaw = StateEffect.define();
const changeFold = StateEffect.define();
const sectionMetadata = Facet.define({ combine: values => values[0] || [] });

function projected(transaction, current) {
  const restored = transaction.effects.filter(effect => effect.is(restoreRaw)).at(-1)?.value;
  if (restored) {
    if (restored.length !== current.ranges.length || restored.some((source, index) => source.source_key !== current.ranges[index].source_key || typeof source.text !== 'string')) return { ok: false, reason: '原始文本恢复范围不匹配。' };
    const sources = current.ranges.map(({ from, to, ...source }, index) => ({ ...source, text: restored[index].text }));
    return { ok: true, sources, ...compileSources(sources) };
  }
  const changes = [], raw = transaction.annotation(rawInsertions) || [];
  transaction.changes.iterChanges((from, to, _newFrom, _newTo, insert) => changes.push({ from, to, insert: insert.toString(), raw: raw.find(item => item.from === from && item.to === to)?.raw }));
  return projectChanges(current.ranges, changes);
}

export const sourceState = StateField.define({
  create: () => ({ doc: '', ranges: [], sources: [] }),
  update(value, transaction) {
    if (!transaction.docChanged && !transaction.effects.some(effect => effect.is(restoreRaw))) return value;
    const next = projected(transaction, value);
    if (!next.ok || next.doc !== transaction.newDoc.toString()) throw new Error('Source projection does not match the editor transaction');
    return next;
  },
});
export const foldState = StateField.define({
  create: () => new Set(),
  update(value, transaction) {
    let next = value;
    for (const effect of transaction.effects) if (effect.is(changeFold)) {
      next = new Set(next);
      for (const [key, folded] of effect.value) { if (folded) next.add(key); else next.delete(key); }
    }
    return next;
  },
});

class FoldSummary extends WidgetType {
  constructor(key, lines) { super(); this.key = key; this.lines = lines; }
  eq(other) { return this.key === other.key && this.lines === other.lines; }
  get estimatedHeight() { return 30; }
  toDOM(view) {
    const button = view.dom.ownerDocument.createElement('button');
    button.type = 'button'; button.className = 'pe-fold-summary'; button.textContent = `已折叠 · ${this.lines}行 · 展开`;
    button.setAttribute('aria-label', `展开来源 ${this.key}`);
    button.onclick = () => setSourceFold(view, this.key, false);
    return button;
  }
}
class EmptySource extends WidgetType {
  constructor(key, sourceEditable) { super(); this.key = key; this.sourceEditable = sourceEditable; }
  eq(other) { return this.key === other.key && this.sourceEditable === other.sourceEditable; }
  toDOM(view) {
    const element = view.dom.ownerDocument.createElement(this.sourceEditable ? 'button' : 'span');
    element.className = 'pe-empty-source'; element.textContent = this.sourceEditable ? '空模板 · 点击开始输入' : '这段尚无内容';
    if (this.sourceEditable) { element.type = 'button'; element.onclick = () => { const source = view.state.field(sourceState).ranges.find(item => item.source_key === this.key); if (source) { view.dispatch({ selection: EditorSelection.cursor(source.from) }); view.focus(); } }; }
    return element;
  }
}

function decorations(state) {
  const result = [], folded = state.field(foldState), sections = new Map(state.facet(sectionMetadata).map(section => [section.source_key, section]));
  for (const source of state.field(sourceState).ranges) {
    const tone = sections.get(source.source_key)?.tone || 'base';
    if (folded.has(source.source_key) && source.to > source.from) result.push(Decoration.replace({ widget: new FoldSummary(source.source_key, editorText(source.text).split('\n').length), inclusive: false }).range(source.from, source.to));
    else {
      for (let number = state.doc.lineAt(source.from).number; number <= state.doc.lineAt(source.to).number; number++) {
        result.push(Decoration.line({ class: `pe-source-line pe-tone-${tone}${source.access === 'readonly' ? ' pe-readonly-line' : ''}`, attributes: { 'data-source-key': source.source_key } }).range(state.doc.line(number).from));
      }
      if (source.from === source.to) result.push(Decoration.widget({ widget: new EmptySource(source.source_key, source.access === 'editable' && !state.readOnly), side: 1 }).range(source.from));
    }
  }
  return Decoration.set(result, true);
}
const sourceDecorations = StateField.define({
  create: decorations,
  update: (value, transaction) => transaction.docChanged || transaction.effects.some(effect => effect.is(changeFold) || effect.is(restoreRaw)) ? decorations(transaction.state) : value,
  provide: field => EditorView.decorations.from(field),
});

class SeparatorLineNumber extends GutterMarker {
  toDOM(view) {
    const node = view.dom.ownerDocument.createElement('span');
    node.setAttribute('data-prompt-virtual-line', ''); node.setAttribute('aria-hidden', 'true');
    return node;
  }
}
const separatorNumber = new SeparatorLineNumber();
function separatorLineNumbers(state) {
  const ranges = state.field(sourceState).ranges, markers = [];
  if (!ranges.length) return RangeSet.empty;
  let index = 0;
  // Only actual document lines are source-mapped. CodeMirror's formatter also
  // receives synthetic width probes (9, 99, ...), so it stays the official String.
  for (let number = 1; number <= state.doc.lines; number++) {
    const position = state.doc.line(number).from;
    while (index < ranges.length && position > ranges[index].to) index++;
    if (index === ranges.length || position < ranges[index].from) markers.push(separatorNumber.range(position));
  }
  return RangeSet.of(markers);
}

export const sourceTexts = state => state.field(sourceState).ranges.map(({ from, to, ...source }) => source);
export const historyStatus = state => ({ undo: undoDepth(state) > 0, redo: redoDepth(state) > 0 });
export const undoSourceEdit = view => undo(view);
export const redoSourceEdit = view => redo(view);
export function setSourceFold(view, key, folded) { view.dispatch({ effects: changeFold.of([[key, folded]]), annotations: Transaction.addToHistory.of(false) }); }
export function expandSources(view) { view.dispatch({ effects: changeFold.of(view.state.field(sourceState).ranges.map(source => [source.source_key, false])), annotations: Transaction.addToHistory.of(false) }); }
export function restoreSourceTexts(view, saved) {
  if (view.state.readOnly) return false;
  const expected = new Map(saved.map(source => [source.source_key, source.text])), raw = [], changes = [];
  for (const source of view.state.field(sourceState).ranges) if (source.access === 'editable' && expected.has(source.source_key) && source.text !== expected.get(source.source_key)) {
    changes.push({ from: source.from, to: source.to, insert: editorText(expected.get(source.source_key)) });
    raw.push({ from: source.from, to: source.to, raw: expected.get(source.source_key) });
  }
  if (!changes.length) return false;
  view.dispatch({ changes, annotations: [rawInsertions.of(raw), isolateHistory.of('full')], userEvent: 'input.restore-saved' }); return true;
}

export function createSourceEditorState({ sources, sections = [], readOnly = false, onChange, onNotice, onSave, onLayout }) {
  const compiled = compileSources(sources);
  return EditorState.create({ doc: compiled.doc, extensions: [
    sourceState.init(() => ({ ...compiled, sources })), foldState, sectionMetadata.of(sections), sourceDecorations,
    EditorState.readOnly.of(readOnly), EditorView.editable.of(!readOnly),
    EditorState.transactionFilter.of(transaction => {
      if (!transaction.docChanged) return transaction;
      if (readOnly) { onNotice?.('这个版本只读；编辑请回到模板草稿。'); return []; }
      const next = projected(transaction, transaction.startState.field(sourceState));
      if (!next.ok || next.doc !== transaction.newDoc.toString()) { onNotice?.(next.reason || '来源边界未确认，这次修改已保留原文。'); return []; }
      return transaction;
    }),
    history(), invertedEffects.of(transaction => transaction.docChanged ? [restoreRaw.of(sourceTexts(transaction.startState).map(source => ({ source_key: source.source_key, text: source.text })))] : []),
    drawSelection(), dropCursor(), EditorView.lineWrapping,
    lineNumbers(), lineNumberMarkers.compute([sourceState], separatorLineNumbers),
    Prec.highest(keymap.of([{ key: 'Mod-s', run: () => { onSave?.(); return true; }, preventDefault: true }])), keymap.of([...historyKeymap, ...defaultKeymap]),
    EditorView.contentAttributes.of({ 'aria-label': readOnly ? '只读提示词文档' : '连续提示词文档', 'aria-multiline': 'true', spellcheck: 'false' }),
    EditorView.domEventHandlers({ paste(event, view) {
      if (readOnly || !event.clipboardData) return false;
      const raw = event.clipboardData.getData('text/plain'), selection = view.state.selection.main;
      event.preventDefault();
      const insert = editorText(raw);
      view.dispatch({ changes: { from: selection.from, to: selection.to, insert }, selection: { anchor: selection.from + insert.length }, annotations: [rawInsertions.of([{ from: selection.from, to: selection.to, raw }]), isolateHistory.of('full')], userEvent: 'input.paste' });
      return true;
    } }),
    EditorView.updateListener.of(update => { if (update.docChanged) onChange?.(sourceTexts(update.state)); if (update.docChanged || update.geometryChanged || update.viewportChanged || update.selectionSet || update.transactions.some(transaction => transaction.effects.some(effect => effect.is(changeFold)))) onLayout?.(); }),
  ] });
}
