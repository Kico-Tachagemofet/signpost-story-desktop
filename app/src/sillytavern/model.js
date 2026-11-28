// Pure helpers shared by the 小剧场 panel and its tests.
// No DOM, no React, no controller state: safe to import from node:test.

/** A source reference carries source_id + version. Empty/incomplete references are never equal. */
export const sameSource = (a, b) => Boolean(a?.source_id) && Boolean(b?.source_id)
  && a.source_id === b.source_id && a.version === b.version;

/** Stable cache key for one exact source version. Empty when no source id. */
export const sourceKey = value => value?.source_id ? `${value.source_id}:${value.version ?? ''}` : '';

/** Select-value encoding; round-trips through decodeReference. */
export const reference = value => value?.source_id ? JSON.stringify([value.source_id, value.version]) : '';

export const decodeReference = (value, catalog = null) => {
  try {
    const parsed = JSON.parse(value);
    if (!Array.isArray(parsed)) return null;
    const [source_id, version, encodedFilename] = parsed;
    if (!source_id) return null;
    const source = catalog?.sources?.find(item => item?.source_id === source_id);
    const matchedVersion = source?.versions?.find(item => item?.version === version);
    const filename = encodedFilename || matchedVersion?.filename || source?.filename || '';
    return filename ? { source_id, version, filename } : { source_id, version };
  } catch {
    return null;
  }
};

/** Resolve a human-readable source name from ref + catalog without exposing raw source_id when avoidable. */
export const sourceLabel = (catalog, value, fallback = '未命名资料') => {
  if (!value) return fallback;
  if (typeof value === 'string') {
    const matched = catalog?.sources?.find(item => item?.source_id === value);
    return matched?.filename || fallback;
  }
  const matched = catalog?.sources?.find(item => item?.source_id === value.source_id);
  const ver = matched?.versions?.find(item => item?.version === value.version);
  return value.filename || ver?.filename || matched?.filename || fallback;
};

/** Resolve a human-readable branch title without falling back to raw branch_id. */
export const branchLabel = (view, fallback = '主线') => {
  const id = view?.scope?.branch_id;
  const matched = (view?.branches || []).find(branch => branch?.branch_id === id);
  return matched?.title || view?.branch_title || fallback;
};

/** True when user input looks like an out-of-character note addressed to the director. */
export const looksLikeDirectorMessage = text =>
  /^\s*(?:to\s*导演|@导演|导演\s*[:：,，]|【场外】)/i.test(String(text || ''));

/** True only when a loaded directory belongs to the given source reference. Null on either side is false. */
export const matchesDirectory = (directory, source) => sameSource(directory?.source, source);

/** A prompt entry the file marks as private-looking; ordinary mode leaves these off until confirmed. */
export const markedPrivate = record => record?.private_candidate === true || record?.classification === 'private'
  || /(^|[^a-z])nsfw([^a-z]|$)/i.test(`${record?.identifier || ''} ${record?.name || ''}`)
  || /私人|私密|成人|情色|色情/.test(record?.name || '');

/** The prompts a preset already has switched on in its own file, excluding dividers. */
export const presetEnabledIds = (records = []) => (records || [])
  .filter(record => record?.record_type === 'preset_prompt' && record.enabled === true && record.is_divider !== true)
  .map(record => record.identifier).filter(Boolean);

/** Group preset_prompt records into collapsible sections, keeping dividers out of selectable items. */
export function groupPresetRecords(records = []) {
  const sections = [];
  const byId = new Map();
  let current = { id: 'core', title: '基础与系统槽位', exclusive: false };
  for (const record of records || []) {
    if (!record || (record.record_type && record.record_type !== 'preset_prompt')) continue;
    const isDivider = record.is_divider === true;
    const sectionId = record.section_id || (isDivider ? (record.identifier || record.record_id || 'core') : current.id) || 'core';
    const sectionTitle = record.section_title || (isDivider ? (record.name || sectionId) : current.title) || '基础与系统槽位';
    const exclusive = typeof record.section_exclusive === 'boolean'
      ? record.section_exclusive
      : (isDivider ? /选一|单选|互斥|choose\s*one/i.test(sectionTitle) : (sectionId === current.id ? current.exclusive : false));
    if (isDivider) {
      current = { id: sectionId, title: sectionTitle, exclusive };
    }
    let bucket = byId.get(sectionId);
    if (!bucket) {
      bucket = { id: sectionId, title: sectionTitle, exclusive, items: [] };
      byId.set(sectionId, bucket);
      sections.push(bucket);
    } else {
      if (record.section_title) bucket.title = record.section_title;
      if (typeof record.section_exclusive === 'boolean') bucket.exclusive = record.section_exclusive;
    }
    if (!isDivider) bucket.items.push(record);
  }
  return sections.filter(section => section.items.length > 0);
}

/** Toggle one preset prompt id while enforcing single-select inside section_exclusive groups unless allowMulti. */
export function togglePresetPrompt(records = [], selectedIds = [], targetId, { allowMulti = false } = {}) {
  const current = Array.isArray(selectedIds) ? selectedIds : [];
  if (!targetId) return current;
  if (current.includes(targetId)) return current.filter(id => id !== targetId);
  const target = (records || []).find(record => (record?.identifier || record?.record_id) === targetId);
  if (!target || target.is_divider === true) return current;
  if (target.section_exclusive === true && !allowMulti && target.section_id) {
    const siblings = new Set(
      (records || [])
        .filter(record => record && record.is_divider !== true && record.section_id === target.section_id)
        .map(record => record.identifier || record.record_id)
        .filter(Boolean),
    );
    return [...current.filter(id => !siblings.has(id)), targetId];
  }
  return [...current, targetId];
}

/** Compute human-readable diff items for a director candidate when backend candidate_diff is absent. */
export function computeCandidateDiff(view, message, catalog = null, directories = null) {
  if (Array.isArray(message?.candidate_diff) && message.candidate_diff.length > 0) {
    return message.candidate_diff
      .map(item => (typeof item === 'string' ? { kind: 'change', label: item } : item))
      .filter(item => item?.label);
  }
  const items = [];
  const curArr = view?.arrangement || {};
  const nextArr = message?.arrangement || null;
  if (nextArr) {
    const modeLabel = mode => ({ preset: '酒馆预设', literary: '文游文风' })[mode] || mode || '未设置';
    if (nextArr.mode && nextArr.mode !== curArr.mode) {
      items.push({ kind: 'mode', label: `切换文风模式：${modeLabel(curArr.mode)} → ${modeLabel(nextArr.mode)}` });
    }
    if (!sameSource(nextArr.preset, curArr.preset) && nextArr.preset) {
      items.push({ kind: 'preset', label: `更换预设：${sourceLabel(catalog, nextArr.preset, '新预设')}` });
    }
    const presetRef = nextArr.preset || curArr.preset;
    const presetRecords = presetRef && directories ? (directories[sourceKey(presetRef)]?.data?.records || []) : [];
    const nameOfPrompt = id => presetRecords.find(r => (r.identifier || r.record_id) === id)?.name || id;
    const prevSet = new Set(curArr.enabled_prompt_ids || []);
    const nextSet = new Set(nextArr.enabled_prompt_ids || []);
    const added = [...nextSet].filter(id => !prevSet.has(id)).map(nameOfPrompt);
    const removed = [...prevSet].filter(id => !nextSet.has(id)).map(nameOfPrompt);
    if (added.length) items.push({ kind: 'prompt_on', label: `开启预设条目（${added.length}）：${added.slice(0, 6).join('、')}${added.length > 6 ? ' 等' : ''}` });
    if (removed.length) items.push({ kind: 'prompt_off', label: `关闭预设条目（${removed.length}）：${removed.slice(0, 6).join('、')}${removed.length > 6 ? ' 等' : ''}` });
    const prevPkgs = new Set(curArr.package_ids || []);
    const nextPkgs = new Set(nextArr.package_ids || []);
    const pkgName = id => catalog?.style_packages?.find(p => p.id === id)?.name || id;
    const addedPkgs = [...nextPkgs].filter(id => !prevPkgs.has(id)).map(pkgName);
    const removedPkgs = [...prevPkgs].filter(id => !nextPkgs.has(id)).map(pkgName);
    if (addedPkgs.length) items.push({ kind: 'package_on', label: `启用文风包：${addedPkgs.join('、')}` });
    if (removedPkgs.length) items.push({ kind: 'package_off', label: `停用文风包：${removedPkgs.join('、')}` });
    if ((nextArr.direction || '') !== (curArr.direction || '')) {
      const preview = String(nextArr.direction || '').trim();
      items.push({ kind: 'direction', label: preview ? `更新文风指引：${preview.slice(0, 60)}${preview.length > 60 ? '…' : ''}` : '清空文风指引' });
    }
    if ((nextArr.hard_rules || '') !== (curArr.hard_rules || '')) {
      items.push({ kind: 'hard_rules', label: nextArr.hard_rules ? '更新最高优先级硬规则' : '清空硬规则' });
    }
  }
  const curSel = view?.selection || {};
  const nextSel = message?.selection || null;
  if (nextSel) {
    if (!sameSource(nextSel.character, curSel.character) && nextSel.character) {
      items.push({ kind: 'character', label: `切换角色卡：${sourceLabel(catalog, nextSel.character, '角色卡')}` });
    }
    const curBooks = new Map((curSel.books || []).map(book => [book.source_id, book]));
    for (const book of nextSel.books || []) {
      const prevBook = curBooks.get(book.source_id);
      const bookName = sourceLabel(catalog, book, '世界书');
      if (!prevBook) {
        items.push({ kind: 'book_add', label: `挂载世界书「${bookName}」（${book.record_ids?.length || 0} 条）` });
      } else {
        if ((book.audience || 'public') !== (prevBook.audience || 'public')) {
          items.push({ kind: 'book_audience', label: `调整「${bookName}」可见范围：${book.audience}` });
        }
        if (Boolean(book.disable_recursion) !== Boolean(prevBook.disable_recursion)) {
          items.push({
            kind: 'book_recursion',
            label: book.disable_recursion ? `关闭「${bookName}」全书递归` : `恢复「${bookName}」全书递归`,
          });
        }
        const prevIds = new Set(prevBook.record_ids || []);
        const nextIds = new Set(book.record_ids || []);
        const onCount = [...nextIds].filter(id => !prevIds.has(id)).length;
        const offCount = [...prevIds].filter(id => !nextIds.has(id)).length;
        if (onCount || offCount) {
          items.push({ kind: 'book_entries', label: `调整「${bookName}」条目：新增 ${onCount} 条，停用 ${offCount} 条` });
        }
        if (JSON.stringify(book.entry_overrides || {}) !== JSON.stringify(prevBook.entry_overrides || {})) {
          items.push({ kind: 'book_overrides', label: `修改「${bookName}」条目插入/递归设置` });
        }
      }
    }
    for (const prevBook of curSel.books || []) {
      if (!(nextSel.books || []).some(book => book.source_id === prevBook.source_id)) {
        items.push({ kind: 'book_remove', label: `移出世界书「${sourceLabel(catalog, prevBook, '世界书')}」` });
      }
    }
    if (JSON.stringify(nextSel.chat || null) !== JSON.stringify(curSel.chat || null)) {
      items.push({ kind: 'chat', label: '调整接续聊天范围' });
    }
  }
  if (!items.length && (nextArr || nextSel)) {
    items.push({ kind: 'unchanged', label: '与当前剧场生效设置一致（暂无额外改动）' });
  }
  return items;
}

export const display = value => value == null ? '' : typeof value === 'string' ? value : JSON.stringify(value, null, 2);

/** Chapter rail entries: titled scenes, plus long untitled scenes; short openers stay out. */
export const outlineScenes = (items = []) => (items || []).filter(item =>
  item?.role === 'assistant' && item.title && (item.heading === true || (item.character_count || 0) >= 800));

/** True when a branch still follows the imported file's line order. */
export const isSourceOrdered = (items = []) => {
  let previous = -Infinity;
  for (const item of items || []) {
    if (!Number.isInteger(item?.line)) continue;
    if (item.line < previous) return false;
    previous = item.line;
  }
  return true;
};

export const itemCount = value => Array.isArray(value) ? value.length : typeof value === 'number' ? value : value && typeof value === 'object' ? Object.keys(value).length : 0;

/** The latest exchange is rerollable only when this app generated the reply from the user's own input. */
export const latestRerollableReply = (items = []) => {
  const all = items || [], last = all[all.length - 1], previous = all[all.length - 2];
  return last?.role === 'assistant' && last?.origin === 'model' && !last?.hidden
    && previous?.role === 'user' && previous?.origin === 'user' && !previous?.hidden
    && last?.message_id ? last : null;
};

/** Resolve display title for a worldbook entry record. */
export const worldbookEntryTitle = record =>
  String(record?.name ?? '').trim() || String(record?.comment ?? '').trim() || String(record?.record_id ?? '');

/** Normalize worldbook entry name/comment for cross-book duplicate detection. */
export const normalizeWorldbookEntryName = record =>
  (String(record?.name ?? '').trim() || String(record?.comment ?? '').trim()).toLowerCase();

/** Extract non-empty trigger keys from a worldbook entry record as strings. */
export const worldbookEntryKeys = record => Array.isArray(record?.key)
  ? record.key.filter(Boolean).map(String)
  : record?.key ? [String(record.key)] : [];

/** Extract a compact single-line snippet from entry text, centering and highlighting query matches. */
export function extractMatchSnippet(text, query, maxLen = 76) {
  const clean = String(text ?? '').replace(/\s+/g, ' ').trim();
  if (!clean) return null;
  const limit = Math.max(1, Number(maxLen) || 76);
  const needle = String(query ?? '').replace(/\s+/g, ' ').trim();
  if (needle) {
    const lowerClean = clean.toLowerCase();
    const lowerNeedle = needle.toLowerCase();
    if (lowerClean.length === clean.length) {
      const idx = lowerClean.indexOf(lowerNeedle);
      if (idx >= 0) {
        const matchLen = Math.min(needle.length, limit);
        let start = Math.max(0, idx - Math.floor((limit - matchLen) / 2));
        let end = Math.min(clean.length, start + limit);
        if (end - start < limit && start > 0) {
          start = Math.max(0, end - limit);
        }
        const matchEnd = Math.min(end, idx + matchLen);
        return {
          before: clean.slice(start, idx),
          match: clean.slice(idx, matchEnd),
          after: clean.slice(matchEnd, end),
          prefix: start > 0 ? '…' : '',
          suffix: end < clean.length ? '…' : '',
          matchedInText: true,
        };
      }
    } else {
      const re = new RegExp(needle.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'i');
      const m = re.exec(clean);
      if (m) {
        const idx = m.index;
        const matchLen = Math.min(m[0].length, limit);
        let start = Math.max(0, idx - Math.floor((limit - matchLen) / 2));
        let end = Math.min(clean.length, start + limit);
        if (end - start < limit && start > 0) {
          start = Math.max(0, end - limit);
        }
        const matchEnd = Math.min(end, idx + matchLen);
        return {
          before: clean.slice(start, idx),
          match: clean.slice(idx, matchEnd),
          after: clean.slice(matchEnd, end),
          prefix: start > 0 ? '…' : '',
          suffix: end < clean.length ? '…' : '',
          matchedInText: true,
        };
      }
    }
  }
  const slice = clean.slice(0, limit);
  return {
    before: slice,
    match: '',
    after: '',
    prefix: '',
    suffix: clean.length > limit ? '…' : '',
    matchedInText: false,
  };
}

/** Detect checked cross-book duplicate entry names and high-overlap character × worldbook pairs. */
export function analyzeWorldbookConflicts({ books = [], directories = {}, catalog = null, character = null } = {}) {
  const bookList = Array.isArray(books) ? books : [];
  const byBook = bookList.map(() => ({
    conflictRecordIds: new Set(),
    conflictCount: 0,
    peersByRecordId: new Map(),
  }));
  const byName = new Map();

  const bookMeta = bookList.map((book, bookIndex) => {
    if (!book) return null;
    const catSource = catalog?.sources?.find(item => item?.source_id === book.source_id);
    const bookKind = catSource?.kind || (character?.source_id === book.source_id ? 'character' : 'worldbook');
    const bookName = sourceLabel(catalog, book, '未命名世界书');
    const bookRef = reference(book);
    const dirEntry = directories?.[sourceKey(book)];
    if (dirEntry?.status !== 'ready') return null;

    const selectedSet = new Set(book.record_ids || []);
    const namedSet = new Set();
    const records = (dirEntry.data?.records || []).filter(record => record?.record_type === 'worldbook_entry');
    for (const record of records) {
      if (!selectedSet.has(record.record_id)) continue;
      const normName = normalizeWorldbookEntryName(record);
      if (!normName) continue;
      namedSet.add(normName);
      const bucket = byName.get(normName) || [];
      bucket.push({
        bookIndex,
        bookRef,
        bookName,
        bookKind,
        recordId: record.record_id,
      });
      byName.set(normName, bucket);
    }
    return { bookIndex, bookRef, bookName, bookKind, namedSet };
  });

  for (const occurrences of byName.values()) {
    const distinctBooks = new Set(occurrences.map(item => item.bookIndex));
    if (distinctBooks.size < 2) continue;
    for (const occ of occurrences) {
      const target = byBook[occ.bookIndex];
      target.conflictRecordIds.add(occ.recordId);
      const peers = target.peersByRecordId.get(occ.recordId) || [];
      const seenPeerBooks = new Set(peers.map(peer => peer.bookIndex));
      for (const other of occurrences) {
        if (other.bookIndex === occ.bookIndex || seenPeerBooks.has(other.bookIndex)) continue;
        seenPeerBooks.add(other.bookIndex);
        peers.push({
          bookIndex: other.bookIndex,
          bookRef: other.bookRef,
          bookName: other.bookName,
          bookKind: other.bookKind,
        });
      }
      target.peersByRecordId.set(occ.recordId, peers);
    }
  }

  let totalConflictEntries = 0;
  for (const info of byBook) {
    info.conflictCount = info.conflictRecordIds.size;
    totalConflictEntries += info.conflictCount;
  }

  const overlapPairs = [];
  const charBooks = bookMeta.filter(meta => meta && meta.bookKind === 'character' && meta.namedSet.size > 0);
  const wbBooks = bookMeta.filter(meta => meta && meta.bookKind === 'worldbook' && meta.namedSet.size > 0);
  for (const charMeta of charBooks) {
    for (const wbMeta of wbBooks) {
      let overlapCount = 0;
      for (const name of charMeta.namedSet) {
        if (wbMeta.namedSet.has(name)) overlapCount += 1;
      }
      const minCount = Math.min(charMeta.namedSet.size, wbMeta.namedSet.size);
      const maxCount = Math.max(charMeta.namedSet.size, wbMeta.namedSet.size);
      if (!minCount) continue;
      const ratioMin = overlapCount / minCount;
      const ratioMax = overlapCount / maxCount;
      const meetsMax = ratioMax >= 0.5 && (overlapCount >= 2 || maxCount <= 2);
      const meetsSubBook = overlapCount >= 5 && ratioMin >= 0.5;
      if (meetsMax || meetsSubBook) {
        overlapPairs.push({
          charBookIndex: charMeta.bookIndex,
          charBookRef: charMeta.bookRef,
          charBookName: charMeta.bookName,
          wbBookIndex: wbMeta.bookIndex,
          wbBookRef: wbMeta.bookRef,
          wbBookName: wbMeta.bookName,
          overlapCount,
          ratio: ratioMax,
        });
      }
    }
  }
  overlapPairs.sort((a, b) => b.overlapCount - a.overlapCount || b.ratio - a.ratio);

  return { byBook, overlapPairs, totalConflictEntries };
}

const normalizeSelectionMapping = mapping => ({
  user_name: String(mapping?.user_name ?? ''),
  character_name: String(mapping?.character_name ?? ''),
  persona: String(mapping?.persona ?? ''),
});

const normalizeContextMessages = value => (value === undefined || value === null || value === '' ? 12 : Number(value));

const normalizeChatSelection = chat => {
  if (!chat?.source_id) return null;
  return {
    source_id: String(chat.source_id),
    version: chat.version ?? null,
    start_line: chat.start_line === '' || chat.start_line == null ? '' : Number(chat.start_line),
    end_line: chat.end_line === '' || chat.end_line == null ? '' : Number(chat.end_line),
    include_hidden: chat.include_hidden === true,
  };
};

const normalizeMemorySelection = memory => {
  if (!memory?.source_id) return null;
  return {
    source_id: String(memory.source_id),
    version: memory.version ?? null,
    page_ids: [...new Set((memory.page_ids || []).map(String))].sort(),
  };
};

const RECURSION_OVERRIDE_KEYS = new Set(['prevent_recursion', 'exclude_recursion']);

const pickBookOverrides = (overrides, predicate) => {
  const result = {};
  for (const key of Object.keys(overrides || {}).sort()) {
    const raw = overrides[key];
    if (!raw || typeof raw !== 'object') continue;
    const cleaned = {};
    for (const field of Object.keys(raw).sort()) {
      if (!predicate(field)) continue;
      const value = raw[field];
      if (value !== undefined && value !== null && value !== '') cleaned[field] = value;
    }
    if (Object.keys(cleaned).length > 0) result[key] = cleaned;
  }
  return result;
};

const normalizeBookOverrides = overrides => pickBookOverrides(overrides, () => true);

const normalizeBookSelection = book => ({
  key: sourceKey(book),
  audience: book?.audience || 'public',
  disable_recursion: book?.disable_recursion === true,
  record_ids: [...new Set((book?.record_ids || []).map(String))].sort(),
  entry_overrides: normalizeBookOverrides(book?.entry_overrides),
  placement_overrides: pickBookOverrides(book?.entry_overrides, field => !RECURSION_OVERRIDE_KEYS.has(field)),
  recursion_overrides: pickBookOverrides(book?.entry_overrides, field => RECURSION_OVERRIDE_KEYS.has(field)),
});

/** Compare draft selection against saved branch selection and summarize differences in Chinese. */
export function computeSelectionDiff(draftSelection, savedSelection, catalog = null) {
  void catalog;
  const isFirstAdopt = !savedSelection
    || (!savedSelection.chat && !savedSelection.character && !(savedSelection.books || []).length && !savedSelection.memory);
  const draft = draftSelection || {};
  const saved = savedSelection || {};

  const draftBooks = (draft.books || []).filter(book => book?.source_id).map(normalizeBookSelection);
  const savedBooks = (saved.books || []).filter(book => book?.source_id).map(normalizeBookSelection);
  const savedByKey = new Map(savedBooks.map(book => [book.key, book]));
  const draftByKey = new Map(draftBooks.map(book => [book.key, book]));

  let addedBooks = 0;
  let removedBooks = 0;
  let entryToggledCount = 0;
  let audienceOrOverrideChanged = false;
  let recursionChanged = false;

  for (const dBook of draftBooks) {
    const sBook = savedByKey.get(dBook.key);
    if (!sBook) {
      addedBooks += 1;
      continue;
    }
    const dSet = new Set(dBook.record_ids);
    const sSet = new Set(sBook.record_ids);
    for (const id of dSet) if (!sSet.has(id)) entryToggledCount += 1;
    for (const id of sSet) if (!dSet.has(id)) entryToggledCount += 1;
    if (dBook.audience !== sBook.audience
      || JSON.stringify(dBook.placement_overrides) !== JSON.stringify(sBook.placement_overrides)) {
      audienceOrOverrideChanged = true;
    }
    if (dBook.disable_recursion !== sBook.disable_recursion
      || JSON.stringify(dBook.recursion_overrides) !== JSON.stringify(sBook.recursion_overrides)) {
      recursionChanged = true;
    }
  }
  for (const sBook of savedBooks) {
    if (!draftByKey.has(sBook.key)) removedBooks += 1;
  }

  const chatChanged = JSON.stringify(normalizeChatSelection(draft.chat)) !== JSON.stringify(normalizeChatSelection(saved.chat));
  const charChanged = Boolean(draft.character?.source_id) !== Boolean(saved.character?.source_id)
    || (Boolean(draft.character?.source_id) && !sameSource(draft.character, saved.character));
  const memoryChanged = JSON.stringify(normalizeMemorySelection(draft.memory)) !== JSON.stringify(normalizeMemorySelection(saved.memory));
  const mappingChanged = JSON.stringify(normalizeSelectionMapping(draft.mapping)) !== JSON.stringify(normalizeSelectionMapping(saved.mapping));
  const contextChanged = normalizeContextMessages(draft.context_messages) !== normalizeContextMessages(saved.context_messages);

  const otherChanged = chatChanged || charChanged || memoryChanged || mappingChanged || contextChanged;
  const isDirty = addedBooks > 0 || removedBooks > 0 || entryToggledCount > 0 || audienceOrOverrideChanged || recursionChanged || otherChanged;

  const parts = [];
  if (addedBooks > 0 || removedBooks > 0) {
    const bookDiffs = [];
    if (addedBooks > 0) bookDiffs.push(`+${addedBooks} 本`);
    if (removedBooks > 0) bookDiffs.push(`-${removedBooks} 本`);
    parts.push(`世界书变动：${bookDiffs.join(' / ')}`);
  }
  if (entryToggledCount > 0) parts.push(`已改 ${entryToggledCount} 条开关`);
  if (audienceOrOverrideChanged) parts.push('已改可见范围或深度');
  if (recursionChanged) parts.push('已改递归设置');
  if (otherChanged) {
    const labels = [];
    if (chatChanged || contextChanged) labels.push('聊天');
    if (charChanged || mappingChanged) labels.push('角色');
    if (memoryChanged) labels.push('记忆');
    parts.push(`已改${labels.join('/')}设置`);
  }

  const summaryText = isDirty ? parts.join(' · ') : (isFirstAdopt ? '' : '与当前分支一致');
  return {
    isDirty,
    isFirstAdopt,
    summaryText,
    addedBooks,
    removedBooks,
    entryToggledCount,
    audienceOrOverrideChanged,
    recursionChanged,
    otherChanged,
  };
}
