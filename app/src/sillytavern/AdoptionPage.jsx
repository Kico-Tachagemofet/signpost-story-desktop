import React, { useEffect, useMemo, useRef, useState } from 'react';
import { AUDIENCES, BOOK_KINDS, WORLDBOOK_FILTERS, worldbookStatusBadge } from './labels.js';
import { ApplicationPreview, SourceSelect } from './shared.jsx';
import {
  analyzeWorldbookConflicts,
  branchLabel,
  computeSelectionDiff,
  extractMatchSnippet,
  reference,
  sourceKey,
  sourceLabel,
  worldbookEntryKeys,
  worldbookEntryTitle,
} from './model.js';
import { EntryWorkbench } from './EntryWorkbench.jsx';

const DEFAULT_RECORD_LIMIT = 524288;
const CHAT_LIMIT = 131072;
const emptySelection = () => ({
  chat: null,
  character: null,
  books: [],
  memory: null,
  mapping: { user_name: '', character_name: '', persona: '' },
  context_messages: 12,
});
const visibleLines = records => (records || [])
  .filter(record => record.record_type === 'chat_message' && record.is_system !== true && record.hidden !== true)
  .map(record => record.source_line)
  .filter(Number.isInteger);
const bookOf = (selection, source) => (selection.books || []).some(book => reference(book) === reference(source));
const cleanOverridesMap = (overrides = {}) => Object.fromEntries(
  Object.entries(overrides || {}).filter(([, values]) => values && Object.keys(values).length > 0),
);
const isRecordEnabledByDefault = record => record?.enabled !== false && record?.disable !== true
  && record?.source_settings?.disable !== true && record?.source_settings?.enabled !== false;

function initSelectionFromView(view, userProfile) {
  if (view?.selection) {
    return {
      ...emptySelection(),
      ...view.selection,
      mapping: { ...emptySelection().mapping, ...view.selection.mapping },
    };
  }
  const base = emptySelection();
  if (userProfile) base.mapping = { ...base.mapping, ...userProfile };
  return base;
}

function initialExpandedBooks(books = []) {
  if (!Array.isArray(books) || books.length !== 1) return {};
  const ref = reference(books[0]);
  return ref ? { [ref]: true } : {};
}

function buildDefaultBookConfig(source, catalog) {
  const catSource = catalog?.sources?.find(item => item.source_id === source.source_id);
  const defaults = catSource?.defaults || {};
  return {
    ...source,
    record_ids: [],
    audience: defaults.audience || 'public',
    disable_recursion: defaults.disable_recursion === true,
    entry_overrides: defaults.entry_overrides ? JSON.parse(JSON.stringify(defaults.entry_overrides)) : {},
  };
}

function ChevronIcon() {
  return <svg className="st-book-card-chevron" viewBox="0 0 12 12" width="12" height="12" aria-hidden="true">
    <path d="M4.2 2.5L7.8 6L4.2 9.5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
  </svg>;
}

function WarnTriangleIcon() {
  return <svg className="st-icon-warn" viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
    <path d="M8 2.2L14.3 13.2H1.7L8 2.2Z" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
    <path d="M8 6.3V9.6" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    <circle cx="8" cy="11.5" r="0.8" fill="currentColor" />
  </svg>;
}

function ClearIcon() {
  return <svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true">
    <path d="M3 3L9 9M9 3L3 9" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
  </svg>;
}

export function AdoptionPage({ state, controller, blocked, params, go }) {
  const view = state.view;
  const signature = JSON.stringify([view?.scope?.theater_id, view?.scope?.branch_id]);
  const savedSelectionKey = JSON.stringify(view?.selection || null);
  const [selection, setSelection] = useState(() => initSelectionFromView(view, state.userProfile));
  const [busy, setBusy] = useState(false);
  const isBusyOrBlocked = Boolean(blocked || busy);
  const [entryEditor, setEntryEditor] = useState(null);
  const [searchQuery, setSearchQuery] = useState('');
  const [filter, setFilter] = useState('all');
  const [expandedBooks, setExpandedBooks] = useState(() => initialExpandedBooks(initSelectionFromView(view, state.userProfile).books));
  const [secondaryOpen, setSecondaryOpen] = useState(() => params?.preselect?.kind === 'chat' || params?.preselect?.kind === 'character');
  const [previewScrollTick, setPreviewScrollTick] = useState(0);

  const pendingAutoSelectRef = useRef(new Set());
  const removedCharBooksRef = useRef(new Set());
  const lastCheckedByBookRef = useRef(new Map());
  const autoFilled = useRef(new Set());
  const openedWorkbench = useRef(null);
  const prevBookRefsRef = useRef(null);
  if (prevBookRefsRef.current === null) {
    prevBookRefsRef.current = new Set((selection.books || []).map(reference).filter(Boolean));
  }
  const lastSignatureRef = useRef(signature);
  const prevSavedSelectionKeyRef = useRef(savedSelectionKey);
  const prevNeedleRef = useRef('');
  const preSearchExpandedRef = useRef(null);
  const skipAutoExpandRef = useRef(false);
  const previewAnchorRef = useRef(null);
  const handledScrollTickRef = useRef(0);
  const maxRecordLimit = Number(state.catalog?.limits?.max_record_characters) || DEFAULT_RECORD_LIMIT;

  useEffect(() => {
    if (lastSignatureRef.current !== signature) {
      lastSignatureRef.current = signature;
      prevSavedSelectionKeyRef.current = savedSelectionKey;
      pendingAutoSelectRef.current.clear();
      removedCharBooksRef.current.clear();
      lastCheckedByBookRef.current.clear();
      autoFilled.current.clear();
      preSearchExpandedRef.current = null;
      prevNeedleRef.current = '';
      skipAutoExpandRef.current = false;
      const next = initSelectionFromView(view, state.userProfile);
      setSelection(next);
      setExpandedBooks(initialExpandedBooks(next.books));
      prevBookRefsRef.current = new Set((next.books || []).map(reference).filter(Boolean));
      setSearchQuery('');
      setFilter('all');
      setEntryEditor(null);
      setSecondaryOpen(params?.preselect?.kind === 'chat' || params?.preselect?.kind === 'character');
      return;
    }
    if (prevSavedSelectionKeyRef.current !== savedSelectionKey) {
      prevSavedSelectionKeyRef.current = savedSelectionKey;
      lastCheckedByBookRef.current.clear();
      const next = initSelectionFromView(view, state.userProfile);
      setSelection(next);
      prevBookRefsRef.current = new Set((next.books || []).map(reference).filter(Boolean));
    }
  }, [signature, savedSelectionKey]);

  const catalogOf = source => source ? state.catalog?.sources?.find(item => item.source_id === source.source_id) : null;

  const selectCharacterSource = source => {
    if (isBusyOrBlocked) return;
    controller.clearApplyPreview();
    if (!source) {
      setSelection(prev => ({ ...prev, character: null }));
      return;
    }
    const key = sourceKey(source);
    removedCharBooksRef.current.delete(key);
    const catalogLoaded = Array.isArray(state.catalog?.sources);
    const catSource = catalogOf(source);
    const defaults = catSource?.defaults || {};
    const embeddedCount = catSource?.summary?.embedded_entry_count ?? source.summary?.embedded_entry_count ?? 0;
    const shouldAutoMount = catalogLoaded && embeddedCount > 0 && defaults.auto_character_book !== false && !bookOf(selection, source);
    if (shouldAutoMount) pendingAutoSelectRef.current.add(key);
    setSelection(prev => {
      const nextBooks = shouldAutoMount && !bookOf(prev, source)
        ? [...(prev.books || []), buildDefaultBookConfig(source, state.catalog)]
        : prev.books;
      return { ...prev, character: source, books: nextBooks };
    });
    void controller.loadDirectory(source.source_id, source.version);
  };

  const addWorldbookSource = source => {
    if (!source || isBusyOrBlocked) return;
    if (bookOf(selection, source)) {
      const ref = reference(source);
      if (ref) setExpandedBooks(prev => ({ ...prev, [ref]: true }));
      return;
    }
    controller.clearApplyPreview();
    const key = sourceKey(source);
    removedCharBooksRef.current.delete(key);
    pendingAutoSelectRef.current.add(key);
    setSelection(prev => {
      if (bookOf(prev, source)) return prev;
      return { ...prev, books: [...(prev.books || []), buildDefaultBookConfig(source, state.catalog)] };
    });
    void controller.loadDirectory(source.source_id, source.version);
  };

  useEffect(() => {
    const source = params?.preselect;
    if (!source) return;
    if (source.kind === 'chat') {
      controller.clearApplyPreview();
      setSecondaryOpen(true);
      setSelection(prev => ({ ...prev, chat: { ...source, start_line: '', end_line: '', include_hidden: false } }));
      void controller.loadDirectory(source.source_id, source.version);
    } else if (source.kind === 'character') {
      setSecondaryOpen(true);
      selectCharacterSource(source);
    } else if (source.kind === 'worldbook') {
      addWorldbookSource(source);
    }
  }, [JSON.stringify(params?.preselect)]);

  const update = values => {
    if (isBusyOrBlocked) return;
    controller.clearApplyPreview();
    setSelection(previous => ({ ...previous, ...values }));
  };
  const load = source => {
    if (source) void controller.loadDirectory(source.source_id, source.version);
  };
  const chatEntry = selection.chat ? state.directories[sourceKey(selection.chat)] : null;
  const charEntry = selection.character ? state.directories[sourceKey(selection.character)] : null;
  const chatRecords = (chatEntry?.data?.records || []).filter(record => record.record_type === 'chat_message');
  const charEmbeddedRecords = (charEntry?.data?.records || []).filter(record => record.record_type === 'worldbook_entry');
  const hiddenCount = chatRecords.filter(record => record.hidden === true).length;
  const lines = visibleLines(chatRecords);
  const startLine = Number(selection.chat?.start_line) || 0;
  const endLine = Number(selection.chat?.end_line) || 0;
  const oversizedChat = selection.chat ? chatRecords.filter(record => (record.character_count || 0) > CHAT_LIMIT
    && (!startLine || !endLine || (record.source_line >= startLine && record.source_line <= endLine))) : [];
  const bookEntry = book => state.directories[sourceKey(book)];
  const booksTotal = (selection.books || []).reduce((sum, book) => sum + (book.record_ids?.length || 0), 0);
  const memoryEntry = selection.memory ? state.directories[sourceKey(selection.memory)] : null;

  useEffect(() => {
    if (!view?.scope || !view?.selection?.books?.length) return;
    void controller.loadWorldbookDebug?.();
  }, [view?.scope?.theater_id, view?.scope?.branch_id, view?.revision, view?.selection?.books?.length]);

  useEffect(() => {
    if (!selection.chat?.source_id) return;
    if (state.directories[sourceKey(selection.chat)]) return;
    void controller.loadDirectory(selection.chat.source_id, selection.chat.version);
  }, [selection.chat?.source_id, selection.chat?.version]);

  useEffect(() => {
    if (!selection.character?.source_id) return;
    if (state.directories[sourceKey(selection.character)]) return;
    void controller.loadDirectory(selection.character.source_id, selection.character.version);
  }, [selection.character?.source_id, selection.character?.version]);

  // Auto-mount character card's embedded worldbook once both catalog defaults and directory confirm embedded entries exist.
  useEffect(() => {
    if (!selection.character || !Array.isArray(state.catalog?.sources) || charEntry?.status !== 'ready' || !charEmbeddedRecords.length) return;
    const key = sourceKey(selection.character);
    if (removedCharBooksRef.current.has(key) || bookOf(selection, selection.character)) return;
    const catSource = catalogOf(selection.character);
    const defaults = catSource?.defaults || {};
    if (defaults.auto_character_book === false) return;
    const savedChar = view?.selection?.character;
    if (savedChar && sourceKey(savedChar) === key && Array.isArray(view?.selection?.books)) return;
    pendingAutoSelectRef.current.add(key);
    setSelection(prev => bookOf(prev, selection.character)
      ? prev
      : { ...prev, books: [...(prev.books || []), buildDefaultBookConfig(selection.character, state.catalog)] });
  }, [charEntry?.status, charEmbeddedRecords.length, selection.character?.source_id, selection.character?.version, state.catalog]);

  useEffect(() => {
    for (const book of selection.books || []) {
      if (book?.source_id && !state.directories[sourceKey(book)]) {
        void controller.loadDirectory(book.source_id, book.version);
      }
    }
  }, [JSON.stringify((selection.books || []).map(book => [book.source_id, book.version]))]);

  // Auto-select all non-disabled entries (respecting source.defaults) when a newly added book's directory becomes ready.
  useEffect(() => {
    if (!pendingAutoSelectRef.current.size) return;
    let changed = false;
    const nextBooks = (selection.books || []).map(book => {
      const key = sourceKey(book);
      if (!pendingAutoSelectRef.current.has(key)) return book;
      const entry = bookEntry(book);
      if (entry?.status !== 'ready') return book;
      pendingAutoSelectRef.current.delete(key);
      changed = true;
      const limit = Number(entry.data?.max_record_characters) || maxRecordLimit;
      const catSource = catalogOf(book);
      const defaults = catSource?.defaults || {};
      const disabledDefaultSet = new Set(defaults.disabled_record_ids || []);
      const records = (entry.data?.records || []).filter(record => record.record_type === 'worldbook_entry');
      const autoIds = records
        .filter(record => isRecordEnabledByDefault(record)
          && (record.character_count || 0) <= limit
          && !disabledDefaultSet.has(record.record_id))
        .map(record => record.record_id);
      const selectedSet = new Set(autoIds);
      const mergedOverrides = cleanOverridesMap(
        Object.fromEntries(
          Object.entries({ ...(defaults.entry_overrides || {}), ...(book.entry_overrides || {}) })
            .filter(([id]) => selectedSet.has(id)),
        ),
      );
      return {
        ...book,
        audience: book.audience || defaults.audience || 'public',
        disable_recursion: typeof book.disable_recursion === 'boolean'
          ? book.disable_recursion
          : defaults.disable_recursion === true,
        record_ids: autoIds,
        entry_overrides: mergedOverrides,
      };
    });
    if (changed) setSelection(prev => ({ ...prev, books: nextBooks }));
  }, [state.directories, selection.books, maxRecordLimit]);

  useEffect(() => {
    const request = params?.workbench;
    if (!request || openedWorkbench.current === request) return;
    const index = (selection.books || []).findIndex(book => bookEntry(book)?.status === 'ready'
      && (bookEntry(book)?.data?.records || []).some(record => record.record_type === 'worldbook_entry'));
    if (index < 0) return;
    openedWorkbench.current = request;
    setEntryEditor(index);
  }, [params?.workbench, state.directories, selection.books]);

  useEffect(() => {
    if (!selection.chat || !lines.length) return;
    const key = sourceKey(selection.chat);
    if (autoFilled.current.has(key)) return;
    autoFilled.current.add(key);
    if (selection.chat.start_line || selection.chat.end_line) return;
    setSelection(prev => prev.chat ? { ...prev, chat: { ...prev.chat, start_line: Math.min(...lines), end_line: Math.max(...lines) } } : prev);
  }, [chatEntry?.status, JSON.stringify(selection.chat)]);

  // Expand only the newly added book when a single book is added; keep >=2 books collapsed by default.
  const bookRefsKey = (selection.books || []).map(reference).join('|');
  useEffect(() => {
    const currentRefs = (selection.books || []).map(reference).filter(Boolean);
    const prevRefs = prevBookRefsRef.current || new Set();
    const added = currentRefs.filter(ref => !prevRefs.has(ref));
    prevBookRefsRef.current = new Set(currentRefs);
    if (added.length === 1) {
      setExpandedBooks({ [added[0]]: true });
    } else if (added.length > 1 && prevRefs.size === 0) {
      setExpandedBooks(initialExpandedBooks(selection.books || []));
    }
  }, [bookRefsKey]);

  const debugByEntry = useMemo(() => {
    const scoped = new Map();
    const unscoped = new Map();
    for (const row of state.worldbookDebug?.worldbook || []) {
      const srcId = row?.source_id || row?.source?.source_id;
      if (srcId && row?.record_id) {
        scoped.set(`${srcId}:${row.record_id}`, row);
      } else if (!srcId && row?.record_id && !unscoped.has(row.record_id)) {
        unscoped.set(row.record_id, row);
      }
    }
    return { scoped, unscoped };
  }, [state.worldbookDebug]);

  const conflicts = useMemo(
    () => analyzeWorldbookConflicts({
      books: selection.books,
      directories: state.directories,
      catalog: state.catalog,
      character: selection.character,
    }),
    [selection.books, state.directories, state.catalog, selection.character],
  );

  const baselineSelection = useMemo(() => initSelectionFromView(view, state.userProfile), [view?.selection, state.userProfile]);
  const diff = useMemo(
    () => computeSelectionDiff(selection, baselineSelection, state.catalog),
    [selection, baselineSelection, state.catalog],
  );

  const needle = searchQuery.trim().toLowerCase();
  const readyBooksKey = (selection.books || []).map(book => `${sourceKey(book)}:${state.directories[sourceKey(book)]?.status || ''}`).join('|');

  const workspaceData = useMemo(() => {
    let totalEntries = 0;
    let totalEnabled = 0;
    let totalActive = 0;
    let totalDisabled = 0;
    let totalChars = 0;

    const books = (selection.books || []).map((book, index) => {
      const bookRef = reference(book);
      const entry = state.directories[sourceKey(book)];
      const bookLimit = Number(entry?.data?.max_record_characters) || maxRecordLimit;
      const records = (entry?.data?.records || []).filter(record => record.record_type === 'worldbook_entry');
      const oversized = records.filter(record => (record.character_count || 0) > bookLimit);
      const usable = records.filter(record => (record.character_count || 0) <= bookLimit);
      const oversizedIds = new Set(oversized.map(record => record.record_id));
      const selectedSet = new Set(book.record_ids || []);
      const catSource = state.catalog?.sources?.find(item => item.source_id === book.source_id);
      const bookKind = catSource?.kind || (selection.character?.source_id === book.source_id ? 'character' : 'worldbook');
      const bookName = sourceLabel(state.catalog, book, '未命名世界书');
      const audience = book.audience || 'public';
      const bookConflicts = conflicts.byBook[index] || { conflictRecordIds: new Set(), conflictCount: 0, peersByRecordId: new Map() };

      let constantCount = 0;
      let hitCount = 0;
      let selectedChars = 0;
      let selectedCount = 0;
      let searchMatchCount = 0;
      const rows = [];
      const visibleRows = [];

      for (const record of records) {
        const id = record.record_id;
        const checked = selectedSet.has(id);
        const debugRow = debugByEntry.scoped.get(`${book.source_id}:${id}`)
          || debugByEntry.unscoped.get(id)
          || null;
        const badge = worldbookStatusBadge(record, debugRow, checked, audience);
        const isConflict = bookConflicts.conflictRecordIds.has(id);
        const conflictPeers = bookConflicts.peersByRecordId.get(id) || [];
        const entryName = worldbookEntryTitle(record);
        const keys = worldbookEntryKeys(record);

        if (checked) {
          selectedCount += 1;
          selectedChars += Number(record.character_count || 0);
          if (badge.code === 'constant') constantCount += 1;
          else if (badge.code === 'hit') hitCount += 1;
        }

        const normalizedNeedle = needle.replace(/\s+/g, ' ');
        const matchesSearch = !normalizedNeedle
          || entryName.toLowerCase().includes(normalizedNeedle)
          || keys.some(keyItem => keyItem.toLowerCase().includes(normalizedNeedle))
          || String(record.text || '').replace(/\s+/g, ' ').toLowerCase().includes(normalizedNeedle);
        if (matchesSearch) searchMatchCount += 1;

        const matchesFilter = filter === 'all'
          || (filter === 'enabled' && checked)
          || (filter === 'active' && (badge.code === 'constant' || badge.code === 'hit'))
          || (filter === 'disabled' && !checked)
          || (filter === 'conflict' && isConflict);

        const snippet = (needle || isConflict) ? extractMatchSnippet(record.text, searchQuery.trim(), 76) : null;
        const row = {
          record,
          id,
          checked,
          debugRow,
          badge,
          isConflict,
          conflictPeers,
          entryName,
          keys,
          snippet,
          matchesSearch,
          matchesFilter,
        };
        rows.push(row);
        if (matchesSearch && matchesFilter) visibleRows.push(row);
      }

      if (entry?.status === 'ready') {
        totalEntries += records.length;
        totalEnabled += selectedCount;
        totalActive += constantCount + hitCount;
        totalDisabled += records.length - selectedCount;
        totalChars += selectedChars;
      } else {
        selectedCount = book.record_ids?.length || 0;
        totalEnabled += selectedCount;
      }

      return {
        book,
        index,
        bookRef,
        entry,
        bookLimit,
        records,
        oversized,
        usable,
        oversizedIds,
        selectedSet,
        bookKind,
        bookName,
        audience,
        bookConflicts,
        constantCount,
        hitCount,
        selectedChars,
        selectedCount,
        searchMatchCount,
        rows,
        visibleRows,
      };
    });

    return {
      books,
      totalBooks: books.length,
      totalEntries,
      totalEnabled,
      totalActive,
      totalDisabled,
      totalChars,
    };
  }, [selection.books, selection.character, state.directories, state.catalog, maxRecordLimit, conflicts, debugByEntry, needle, searchQuery, filter]);

  // Auto-expand books containing hits when searching; restore previous expansion when cleared.
  useEffect(() => {
    const prevNeedle = prevNeedleRef.current;
    prevNeedleRef.current = needle;
    if (skipAutoExpandRef.current) {
      skipAutoExpandRef.current = false;
      return;
    }
    if (needle) {
      if (!prevNeedle && preSearchExpandedRef.current === null) {
        preSearchExpandedRef.current = expandedBooks;
      }
      const next = {};
      for (const item of workspaceData.books) {
        if (item.visibleRows.length > 0) next[item.bookRef] = true;
      }
      setExpandedBooks(next);
    } else if (prevNeedle) {
      if (filter === 'all') {
        const restored = preSearchExpandedRef.current;
        preSearchExpandedRef.current = null;
        setExpandedBooks(restored || initialExpandedBooks(selection.books || []));
      } else {
        const next = {};
        for (const item of workspaceData.books) {
          if (item.visibleRows.length > 0) next[item.bookRef] = true;
        }
        setExpandedBooks(next);
      }
    }
  }, [needle, readyBooksKey]);

  // Scroll ApplicationPreview into view when newly opened for warnings or preview check.
  useEffect(() => {
    if (!state.applyPreview || previewScrollTick <= handledScrollTickRef.current) return;
    handledScrollTickRef.current = previewScrollTick;
    const el = previewAnchorRef.current;
    if (!el || typeof el.scrollIntoView !== 'function') return;
    const reduced = typeof window !== 'undefined'
      && typeof window.matchMedia === 'function'
      && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const actionTarget = typeof el.querySelector === 'function'
      ? (el.querySelector('.st-apply-preview > .st-actions:last-child') || el.querySelector('.st-apply-preview'))
      : null;
    (actionTarget || el).scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'nearest' });
  }, [state.applyPreview, previewScrollTick]);

  if (!view) {
    return <div className="st-page"><p className="st-note">还没有打开小剧场。先在「资料库」新建一个，或者打开已有的。</p>
      <button type="button" className="button" onClick={() => go('home')}>返回资料库</button></div>;
  }

  const materials = [selection.chat, selection.character, ...(selection.books || []), selection.memory].filter(Boolean);
  const rangeMissing = selection.chat && (!selection.chat.start_line || !selection.chat.end_line);
  const oversizedSelected = (selection.books || []).flatMap(book => {
    const entry = bookEntry(book);
    const limit = Number(entry?.data?.max_record_characters) || maxRecordLimit;
    const records = (entry?.data?.records || []).filter(record => record.record_type === 'worldbook_entry');
    const byId = new Map(records.map(record => [record.record_id, record]));
    return (book.record_ids || []).map(id => byId.get(id)).filter(record => record && (record.character_count || 0) > limit);
  });
  const pendingBooks = (selection.books || []).filter(book => pendingAutoSelectRef.current.has(sourceKey(book)));
  const pendingBookError = pendingBooks.some(book => bookEntry(book)?.status === 'error');
  const pendingBookLoading = pendingBooks.some(book => bookEntry(book)?.status !== 'ready');
  const reason = !view ? '先新建或打开小剧场'
    : state.pending || state.loading || busy ? '正在处理上一项'
      : blocked ? '当前有请求或生成正在进行'
        : chatEntry?.status === 'loading' ? '正在读取聊天记录…'
          : pendingBookError ? '新增世界书目录读取失败，请先重试或移出本书'
            : pendingBookLoading ? '正在读取新增世界书条目，请稍候…'
              : rangeMissing ? '填写从第几行到第几行'
                : oversizedChat.length ? `所选聊天范围包含 ${oversizedChat.length} 条超过 ${CHAT_LIMIT.toLocaleString()} 字的聊天消息，请缩小范围`
                  : oversizedSelected.length ? `有 ${oversizedSelected.length} 条世界书条目超过 ${maxRecordLimit.toLocaleString()} 字上限，请先取消勾选`
                    : !materials.length ? '至少选一份聊天记录、角色卡或世界书' : '';
  const booksPayload = (selection.books || []).map(book => ({
    ...book,
    audience: book.audience || 'public',
    disable_recursion: book.disable_recursion === true,
    entry_overrides: cleanOverridesMap(book.entry_overrides),
  }));
  const payload = () => ({ ...selection, books: booksPayload });
  const directorPreview = state.applyPreview?.director_request_id ? state.applyPreview : null;

  const apply = async () => {
    if (reason || isBusyOrBlocked) return;
    setBusy(true);
    try {
      const result = await controller.adoptSelection(payload());
      if (result?.status === 'needs-acknowledgement') {
        setPreviewScrollTick(tick => tick + 1);
      }
    } finally {
      setBusy(false);
    }
  };

  const previewApply = async () => {
    if (isBusyOrBlocked || !materials.length || pendingBookLoading || pendingBookError) return;
    const entry = await controller.previewSelection(payload());
    if (entry) setPreviewScrollTick(tick => tick + 1);
  };

  const resetDraft = () => {
    if (isBusyOrBlocked) return;
    controller.clearApplyPreview();
    lastCheckedByBookRef.current.clear();
    const next = initSelectionFromView(view, state.userProfile);
    setSelection(next);
    setExpandedBooks(initialExpandedBooks(next.books));
    prevBookRefsRef.current = new Set((next.books || []).map(reference).filter(Boolean));
  };

  const fillRange = () => {
    if (lines.length) update({ chat: { ...selection.chat, start_line: Math.min(...lines), end_line: Math.max(...lines) } });
  };

  const toggleBookExpanded = bookRef => {
    setExpandedBooks(prev => ({ ...prev, [bookRef]: !prev[bookRef] }));
  };

  const expandAllBooks = () => {
    const next = {};
    for (const item of workspaceData.books) next[item.bookRef] = true;
    setExpandedBooks(next);
  };

  const collapseAllBooks = () => {
    setExpandedBooks({});
  };

  const selectFilter = nextFilter => {
    if (nextFilter === filter) return;
    if (nextFilter === 'all') {
      setFilter('all');
      if (!needle) {
        const restored = preSearchExpandedRef.current;
        preSearchExpandedRef.current = null;
        if (restored) setExpandedBooks(restored);
      }
      return;
    }
    if (!needle && filter === 'all' && preSearchExpandedRef.current === null) {
      preSearchExpandedRef.current = expandedBooks;
    }
    setFilter(nextFilter);
    const nextExpanded = {};
    for (const item of workspaceData.books) {
      const count = item.rows.filter(row => {
        if (!row.matchesSearch) return false;
        if (nextFilter === 'enabled') return row.checked;
        if (nextFilter === 'active') return row.badge.code === 'constant' || row.badge.code === 'hit';
        if (nextFilter === 'disabled') return !row.checked;
        if (nextFilter === 'conflict') return row.isConflict;
        return true;
      }).length;
      if (count > 0) nextExpanded[item.bookRef] = true;
    }
    setExpandedBooks(nextExpanded);
  };

  const focusBookConflicts = bookRef => {
    if (!needle && filter === 'all' && preSearchExpandedRef.current === null) {
      preSearchExpandedRef.current = expandedBooks;
    }
    if (needle) {
      skipAutoExpandRef.current = true;
      setSearchQuery('');
    }
    setFilter('conflict');
    setExpandedBooks({ [bookRef]: true });
  };

  const focusOverlapConflicts = pairs => {
    if (!needle && filter === 'all' && preSearchExpandedRef.current === null) {
      preSearchExpandedRef.current = expandedBooks;
    }
    if (needle) {
      skipAutoExpandRef.current = true;
      setSearchQuery('');
    }
    setFilter('conflict');
    const next = {};
    for (const pair of pairs) {
      if (pair.charBookRef) next[pair.charBookRef] = true;
      if (pair.wbBookRef) next[pair.wbBookRef] = true;
    }
    setExpandedBooks(next);
  };

  const applyDirectorCandidate = async persistDefaults => {
    if (!directorPreview?.director_request_id || blocked || busy) return;
    setBusy(true);
    try {
      const res = await controller.adoptDirectorCandidate(directorPreview.director_request_id, { persistDefaults });
      if (res) {
        const latestView = controller.getSnapshot().view || view;
        const next = initSelectionFromView(latestView, state.userProfile);
        lastCheckedByBookRef.current.clear();
        removedCharBooksRef.current.clear();
        setSelection(next);
        setExpandedBooks(initialExpandedBooks(next.books));
        prevBookRefsRef.current = new Set((next.books || []).map(reference).filter(Boolean));
      }
    } finally {
      setBusy(false);
    }
  };

  const toggleQuickBook = bookItem => {
    if (isBusyOrBlocked) return;
    const { book, index, bookRef, usable } = bookItem;
    const currentIds = book.record_ids || [];
    if (currentIds.length > 0) {
      lastCheckedByBookRef.current.set(bookRef, {
        ids: [...currentIds],
        overrides: book.entry_overrides ? JSON.parse(JSON.stringify(book.entry_overrides)) : {},
      });
      update({
        books: selection.books.map((item, at) => (at === index ? { ...item, record_ids: [], entry_overrides: {} } : item)),
      });
      return;
    }
    const usableIds = new Set(usable.map(record => record.record_id));
    const disabledDefaultSet = new Set(catalogOf(book)?.defaults?.disabled_record_ids || []);
    const savedSnap = lastCheckedByBookRef.current.get(bookRef);
    lastCheckedByBookRef.current.delete(bookRef);
    let nextIds = savedSnap ? savedSnap.ids.filter(id => usableIds.has(id)) : [];
    if (!nextIds.length) {
      nextIds = usable
        .filter(record => isRecordEnabledByDefault(record) && !disabledDefaultSet.has(record.record_id))
        .map(record => record.record_id);
      if (!nextIds.length) nextIds = usable.filter(isRecordEnabledByDefault).map(record => record.record_id);
      if (!nextIds.length) nextIds = usable.map(record => record.record_id);
    }
    const nextIdSet = new Set(nextIds);
    const restoredOverrides = savedSnap?.overrides
      ? cleanOverridesMap(Object.fromEntries(Object.entries(savedSnap.overrides).filter(([id]) => nextIdSet.has(id))))
      : {};
    update({
      books: selection.books.map((item, at) => (at === index ? { ...item, record_ids: nextIds, entry_overrides: restoredOverrides } : item)),
    });
  };

  const filterCountFor = id => {
    if (id === 'all') return workspaceData.totalEntries;
    if (id === 'enabled') return workspaceData.totalEnabled;
    if (id === 'active') return workspaceData.totalActive;
    if (id === 'disabled') return workspaceData.totalDisabled;
    if (id === 'conflict') return conflicts.totalConflictEntries;
    return 0;
  };

  const chatSummary = selection.chat
    ? `聊天：第 ${selection.chat.start_line || '?'}–${selection.chat.end_line || '?'} 行`
    : '聊天：未接';
  const charSummary = selection.character
    ? `角色：${sourceLabel(state.catalog, selection.character, '角色卡')}`
    : '角色：未选';
  const memorySummary = selection.memory
    ? `旧记忆：${selection.memory.page_ids?.length || 0} 页`
    : '旧记忆：未接';

  const hasFilterOrSearch = Boolean(needle) || filter !== 'all';
  const primaryButtonDisabled = Boolean(reason) || isBusyOrBlocked || (!diff.isFirstAdopt && !diff.isDirty);

  return <div className="st-page st-adopt">
    {directorPreview && <div className="st-director-preview-banner" role="status">
      <div>
        <strong>正在检查导演建议的完整预览</strong>
        <p className="st-note">当前不会改动分支设置；可直接应用此导演建议，或核对下方调整。</p>
      </div>
      <div className="st-actions">
        <button type="button" className="button primary small" disabled={blocked || busy}
          onClick={() => applyDirectorCandidate(false)}>
          仅应用到本剧场
        </button>
        <button type="button" className="button small" disabled={blocked || busy}
          onClick={() => applyDirectorCandidate(true)}>
          应用并存为全局默认
        </button>
        <button type="button" className="text-button" onClick={() => controller.clearApplyPreview()}>关闭预览</button>
      </div>
    </div>}

    <section className="st-wb-workspace" aria-label="世界书管理">
      {selection.character && charEmbeddedRecords.length > 0 && !bookOf(selection, selection.character) && (() => {
        const charWasRemoved = removedCharBooksRef.current.has(sourceKey(selection.character));
        return <div className="st-wb-char-remount" role="status">
          <span>{charWasRemoved
            ? `当前角色卡带有 ${charEmbeddedRecords.length} 条内嵌世界书（已移出列表）`
            : `当前角色卡带有 ${charEmbeddedRecords.length} 条内嵌世界书（尚未启用）`}</span>
          <button type="button" className="button small" disabled={isBusyOrBlocked} onClick={() => addWorldbookSource(selection.character)}>
            {charWasRemoved ? '重新挂载角色卡内嵌世界书' : '挂载角色卡内嵌世界书'}
          </button>
        </div>;
      })()}

      <div className="st-wb-workspace-head">
        <SourceSelect catalog={state.catalog} kinds={['worldbook']} label="加入世界书" value={null} onChange={addWorldbookSource} />
        <div className="st-wb-workspace-actions">
          <span className="st-wb-workspace-stats">
            {workspaceData.totalBooks} 本 · 已启 {booksTotal} 条
            {workspaceData.totalChars > 0 ? ` · 约 ${workspaceData.totalChars.toLocaleString()} 字` : ''}
          </span>
          {workspaceData.totalBooks >= 1 && <div className="st-actions">
            <button type="button" className="text-button" onClick={expandAllBooks}>全部展开</button>
            <button type="button" className="text-button" onClick={collapseAllBooks}>全部收起</button>
          </div>}
        </div>
      </div>

      {workspaceData.totalBooks > 0 && <>
        <div className="st-wb-search-row">
          <div className="st-wb-search-input-wrap">
            <input
              type="text"
              aria-label="搜索世界书条目"
              value={searchQuery}
              onChange={event => setSearchQuery(event.target.value)}
              placeholder="搜条目名、关键词或正文（如 状态栏 / English）…"
            />
            {searchQuery && <button type="button" className="st-wb-search-clear" aria-label="清空搜索" onClick={() => setSearchQuery('')}>
              <ClearIcon />
            </button>}
          </div>
        </div>

        <div className="st-wb-filter-pills" role="group" aria-label="筛选世界书条目">
          {WORLDBOOK_FILTERS.map(item => {
            const count = filterCountFor(item.id);
            const active = filter === item.id;
            const isConflictPill = item.id === 'conflict';
            return <button
              type="button"
              key={item.id}
              aria-pressed={active}
              className={`st-wb-filter-pill${isConflictPill && count > 0 ? ' is-conflict' : ''}`}
              onClick={() => selectFilter(item.id)}
            >
              {item.label}{count > 0 || item.id === 'all' ? ` (${count})` : ''}
            </button>;
          })}
        </div>
      </>}

      {conflicts.overlapPairs.length > 0 && <div className="st-wb-overlap-banner" role="status">
        <div className="st-wb-overlap-copy">
          <WarnTriangleIcon />
          <div>
            {conflicts.overlapPairs.map(pair => (
              <p key={`${pair.charBookRef}:${pair.wbBookRef}`}>
                检测到《{pair.charBookName}》（{BOOK_KINDS.character}）与《{pair.wbBookName}》（{BOOK_KINDS.worldbook}）有 {pair.overlapCount} 条重名条目，建议只保留其中一本。
              </p>
            ))}
          </div>
        </div>
        <div className="st-actions">
          {filter === 'conflict'
            ? <button type="button" className="button small" onClick={() => selectFilter('all')}>显示全部条目</button>
            : <button type="button" className="button small" onClick={() => focusOverlapConflicts(conflicts.overlapPairs)}>仅看重名冲突</button>}
        </div>
      </div>}

      {workspaceData.books.length > 0 ? <div className="st-book-cards">
        {workspaceData.books.map(bookItem => {
          const {
            book,
            index,
            bookRef,
            entry,
            bookLimit,
            records,
            oversized,
            usable,
            oversizedIds,
            selectedSet,
            bookKind,
            bookName,
            audience,
            bookConflicts,
            constantCount,
            hitCount,
            selectedChars,
            selectedCount,
            visibleRows,
          } = bookItem;
          const isExpanded = Boolean(expandedBooks[bookRef]);
          const conflictCount = bookConflicts.conflictCount;

          let summaryLine = '';
          if (entry?.status === 'ready') {
            summaryLine = `已启 ${selectedCount} / ${records.length} 条 · 常驻 ${constantCount} / 本轮命中 ${hitCount} · 已启约 ${selectedChars.toLocaleString()} 字`;
            if (hasFilterOrSearch) {
              summaryLine += ` · 命中 ${visibleRows.length} / ${records.length} 条`;
            }
          } else if (entry?.status === 'error') {
            summaryLine = `读取失败：${entry.error || '请点击重试读取'}`;
          } else {
            summaryLine = `正在读取条目…（已选 ${selectedCount} 条）`;
          }

          return <section
            className={`st-book-card${isExpanded ? ' is-expanded' : ''}${conflictCount > 0 ? ' has-conflicts' : ''}`}
            key={bookRef}
          >
            <div className="st-book-card-head">
              <button
                type="button"
                className="st-book-card-toggle"
                aria-expanded={isExpanded}
                onClick={() => toggleBookExpanded(bookRef)}
              >
                <span className="st-book-card-title-row">
                  <ChevronIcon />
                  <span className={`st-book-kind is-${bookKind}`}>{BOOK_KINDS[bookKind] || BOOK_KINDS.worldbook}</span>
                  <strong className="st-book-card-title">{bookName} · v{book.version}</strong>
                  {audience !== 'public' && <span className="st-book-audience-tag">{AUDIENCES[audience] || audience}</span>}
                  {book.disable_recursion === true && <span className="st-book-audience-tag is-recursion-off">已关递归</span>}
                </span>
                <span className="st-book-card-summary">{summaryLine}</span>
              </button>
              <div className="st-book-card-head-actions">
                {conflictCount > 0 && <button
                  type="button"
                  className="st-conflict-pill"
                  title="筛选并展开本书重名冲突条目"
                  onClick={() => focusBookConflicts(bookRef)}
                >
                  <WarnTriangleIcon />
                  <span>{conflictCount} 条重名冲突</span>
                </button>}
                {entry?.status === 'ready' && usable.length > 0 && <button
                  type="button"
                  className="button small"
                  disabled={isBusyOrBlocked}
                  onClick={() => toggleQuickBook(bookItem)}
                >
                  {selectedCount > 0 ? '停用全书' : '启用'}
                </button>}
                {entry?.status === 'error' && <button
                  type="button"
                  className="button small"
                  onClick={() => controller.loadDirectory(book.source_id, book.version, { force: true })}
                >
                  重试读取
                </button>}
              </div>
            </div>

            {isExpanded && <div className="st-book-card-body">
              <div className="st-book-subbar">
                <div className="st-book-subbar-controls">
                  <label className="st-field st-book-audience">谁能看到
                    <select value={audience} disabled={isBusyOrBlocked} onChange={event => update({
                      books: selection.books.map((item, at) => at === index ? { ...item, audience: event.target.value } : item),
                    })}>
                      {Object.entries(AUDIENCES).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
                    </select>
                  </label>
                  <label
                    className="st-check st-book-recursion-toggle"
                    title="开启后，本书条目既不会触发其他条目，也不会被其他条目递归触发（仅常驻和聊天主关键词生效）"
                  >
                    <input
                      type="checkbox"
                      checked={book.disable_recursion === true}
                      disabled={isBusyOrBlocked}
                      aria-label={`${bookName} 关闭本书递归`}
                      onChange={event => update({
                        books: selection.books.map((item, at) => at === index
                          ? { ...item, disable_recursion: event.target.checked }
                          : item),
                      })}
                    />
                    <span>关闭本书递归</span>
                  </label>
                </div>
                <div className="st-book-subbar-actions">
                  {entry?.status === 'ready' && records.length > 0 && <>
                    <button type="button" className="text-button" disabled={isBusyOrBlocked} onClick={() => {
                      const disabledDefaultSet = new Set(catalogOf(book)?.defaults?.disabled_record_ids || []);
                      const nextIds = usable
                        .filter(record => isRecordEnabledByDefault(record) && !disabledDefaultSet.has(record.record_id))
                        .map(record => record.record_id);
                      const nextIdSet = new Set(nextIds);
                      const nextOverrides = cleanOverridesMap(Object.fromEntries(
                        Object.entries(book.entry_overrides || {}).filter(([id]) => nextIdSet.has(id)),
                      ));
                      update({ books: selection.books.map((item, at) => at === index ? { ...item, record_ids: nextIds, entry_overrides: nextOverrides } : item) });
                    }}>仅选默认启用</button>
                    <button type="button" className="text-button" disabled={isBusyOrBlocked} onClick={() => update({
                      books: selection.books.map((item, at) => at === index ? { ...item, record_ids: usable.map(record => record.record_id) } : item),
                    })}>全选 {usable.length} 条</button>
                    <button type="button" className="text-button" disabled={isBusyOrBlocked} onClick={() => {
                      lastCheckedByBookRef.current.delete(bookRef);
                      update({ books: selection.books.map((item, at) => at === index ? { ...item, record_ids: [], entry_overrides: {} } : item) });
                    }}>清空勾选</button>
                    <button type="button" className="button small" disabled={isBusyOrBlocked} onClick={() => setEntryEditor(index)}>批量调整窗口</button>
                    <button type="button" className="button small" disabled={entry?.status !== 'ready' || isBusyOrBlocked}
                      onClick={() => controller.saveSourceDefaults({
                        source_id: book.source_id,
                        kind: bookKind,
                        defaults: bookKind === 'character'
                          ? {
                              auto_character_book: true,
                              disable_recursion: book.disable_recursion === true,
                              disabled_record_ids: records.map(r => r.record_id).filter(id => !selectedSet.has(id)),
                              entry_overrides: cleanOverridesMap(book.entry_overrides),
                            }
                          : {
                              audience,
                              disable_recursion: book.disable_recursion === true,
                              disabled_record_ids: records.map(r => r.record_id).filter(id => !selectedSet.has(id)),
                              entry_overrides: cleanOverridesMap(book.entry_overrides),
                            },
                      })}>存为该书默认</button>
                  </>}
                  <button type="button" className="text-button danger" disabled={isBusyOrBlocked} onClick={() => {
                    const key = sourceKey(book);
                    pendingAutoSelectRef.current.delete(key);
                    removedCharBooksRef.current.add(key);
                    lastCheckedByBookRef.current.delete(bookRef);
                    update({ books: selection.books.filter((_, item) => item !== index) });
                  }}>移出本书</button>
                </div>
              </div>

              {(!entry || entry.status === 'loading') && <p className="st-note" role="status">正在读取世界书条目…</p>}
              {entry?.status === 'error' && <p className="st-note st-warning" role="alert">读取条目失败：{entry.error || '请点击上方「重试读取」。'}</p>}
              {entry?.status === 'ready' && oversized.length > 0 && <p className="st-note st-warning">
                超过 {bookLimit.toLocaleString()} 字，无法采用：{oversized.map(record => `${record.comment || record.name || record.record_id}（${record.character_count} 字）`).join('、')}。请在来源里拆分或缩小后再选。
              </p>}

              {entry?.status === 'ready' && (records.length > 0
                ? (visibleRows.length > 0
                  ? <ul className="st-wb-inline-list">
                    {visibleRows.map(row => {
                      const { record, id, checked, badge, isConflict, conflictPeers, entryName, keys, snippet } = row;
                      const override = book.entry_overrides?.[id] || {};
                      const sourceDepth = record.source_settings?.depth ?? record.depth ?? 4;
                      return <li key={id} className={`st-wb-inline-row${checked ? '' : ' is-unchecked'}${isConflict ? ' is-conflict' : ''}`}>
                        <div className="st-wb-inline-main">
                          <label className="st-wb-inline-check">
                            <input type="checkbox" checked={checked} disabled={isBusyOrBlocked} aria-label={`启用 ${entryName}`}
                              onChange={() => {
                                if (!checked && oversizedIds.has(id)) return;
                                const nextOverrides = { ...(book.entry_overrides || {}) };
                                if (checked) delete nextOverrides[id];
                                const nextIds = checked ? (book.record_ids || []).filter(item => item !== id) : [...(book.record_ids || []), id];
                                update({ books: selection.books.map((item, at) => at === index ? { ...item, record_ids: nextIds, entry_overrides: nextOverrides } : item) });
                              }} />
                            <span className="st-wb-inline-name">{entryName}</span>
                          </label>
                          <span className={`st-wb-light is-${badge.tone}`} title={badge.detail}>{badge.label}</span>
                          {isConflict && <span className="st-wb-conflict-badge">重名冲突</span>}
                          <label className="st-depth-inline">
                            <span>深度 @D</span>
                            <input type="number" min="0" step="1" aria-label={`${entryName} 深度 @D`}
                              placeholder={String(sourceDepth)}
                              value={override.depth ?? ''}
                              disabled={!checked || isBusyOrBlocked}
                              onChange={event => {
                                const raw = event.target.value;
                                const prevOv = { ...(book.entry_overrides?.[id] || {}) };
                                if (raw === '') {
                                  delete prevOv.depth;
                                } else {
                                  prevOv.depth = Number(raw);
                                  prevOv.position = 4;
                                }
                                const nextOverrides = { ...(book.entry_overrides || {}) };
                                if (Object.keys(prevOv).length) nextOverrides[id] = prevOv;
                                else delete nextOverrides[id];
                                update({ books: selection.books.map((item, at) => at === index ? { ...item, entry_overrides: nextOverrides } : item) });
                              }} />
                          </label>
                        </div>
                        <div className="st-wb-inline-meta">
                          <small>
                            {record.character_count || 0} 字
                            {keys.length ? ` · 关键词：${keys.slice(0, 5).join('、')}${keys.length > 5 ? ' 等' : ''}` : ''}
                            {badge.detail ? ` · ${badge.detail}` : ''}
                            {override.prevent_recursion != null ? ` · 防递归：${override.prevent_recursion ? '是' : '否'}` : ''}
                            {override.exclude_recursion != null ? ` · 不被递归：${override.exclude_recursion ? '是' : '否'}` : ''}
                          </small>
                          {isConflict && conflictPeers.length > 0 && (
                            <p className="st-wb-conflict-peers">
                              同时启用于：{conflictPeers.map(peer => `《${peer.bookName}》`).join('、')}
                            </p>
                          )}
                          {snippet && (snippet.matchedInText || isConflict) && (
                            <p className="st-wb-snippet" title={`${snippet.prefix}${snippet.before}${snippet.match}${snippet.after}${snippet.suffix}`}>
                              {snippet.prefix}{snippet.before}
                              {snippet.match && <mark className="st-wb-snippet-hit">{snippet.match}</mark>}
                              {snippet.after}{snippet.suffix}
                            </p>
                          )}
                          {record.text != null && <details className="st-wb-inline-text"><summary>看条目内容</summary><pre>{record.text}</pre></details>}
                        </div>
                      </li>;
                    })}
                  </ul>
                  : <p className="st-note">当前搜索或筛选条件下没有匹配的条目。</p>)
                : <p className="st-note">这份世界书没有条目。</p>)}
            </div>}
          </section>;
        })}
      </div> : <p className="st-note">还没有挂载世界书；可点击上方「加入世界书」，或在下方选择带内嵌世界书的角色卡。</p>}
    </section>

    <details
      className="st-block st-secondary-group"
      open={secondaryOpen}
      onToggle={event => setSecondaryOpen(event.currentTarget.open)}
    >
      <summary>基础接续与角色设置（低频） <small>{chatSummary} · {charSummary} · {memorySummary}</small></summary>
      <div className="st-secondary-body">
        <details className="st-block">
          <summary>从哪里接 {selection.chat ? <small>第 {selection.chat.start_line || '?'}–{selection.chat.end_line || '?'} 行 · 隐藏 {hiddenCount} 条</small> : <small>还没选</small>}</summary>
          <SourceSelect catalog={state.catalog} kinds={['chat']} label="聊天记录" value={selection.chat} onChange={source => { update({ chat: source ? { ...source, start_line: '', end_line: '', include_hidden: false } : null }); load(source); }} />
          {selection.chat && <>
            {chatEntry?.status === 'loading' && <p className="st-note" role="status">正在读取聊天记录…</p>}
            {chatEntry?.data && <p className="st-note">共 {chatRecords.length} 条，其中 {hiddenCount} 条是隐藏的。</p>}
            <div className="st-fields-two">
              <label className="st-field">从第几行接<input type="number" min="1" disabled={isBusyOrBlocked} value={selection.chat.start_line ?? ''} onChange={event => update({ chat: { ...selection.chat, start_line: Number(event.target.value) || '' } })} /></label>
              <label className="st-field">接到第几行<input type="number" min="1" disabled={isBusyOrBlocked} value={selection.chat.end_line ?? ''} onChange={event => update({ chat: { ...selection.chat, end_line: Number(event.target.value) || '' } })} /></label>
            </div>
            {lines.length > 0 && <button type="button" className="text-button" disabled={isBusyOrBlocked} onClick={fillRange}>用全部可见消息（{Math.min(...lines)}–{Math.max(...lines)}）</button>}
            {oversizedChat.length > 0 && <div className="st-oversize">
              <p className="st-note st-warning">所选范围有超过 {CHAT_LIMIT.toLocaleString()} 字的聊天消息：{oversizedChat.map(record =>
                `第 ${record.source_line} 行（${record.name || '未知'}，${record.character_count} 字）`).join('、')}。请缩小范围，避开这些行。</p>
              <div className="st-actions">{oversizedChat.map(record => {
                const line = record.source_line;
                return <React.Fragment key={line}>
                  {line === endLine && endLine > startLine && <button type="button" className="text-button" disabled={isBusyOrBlocked}
                    onClick={() => update({ chat: { ...selection.chat, end_line: line - 1 } })}>结束行改为 {line - 1}</button>}
                  {line === startLine && startLine < endLine && <button type="button" className="text-button" disabled={isBusyOrBlocked}
                    onClick={() => update({ chat: { ...selection.chat, start_line: line + 1 } })}>开始行改为 {line + 1}</button>}
                  {line > startLine && line < endLine && <span className="st-note">第 {line} 行在范围中间，需要拆成两段接续。</span>}
                </React.Fragment>;
              })}</div>
            </div>}
            <label className="st-check"><input type="checkbox" disabled={isBusyOrBlocked} checked={selection.chat.include_hidden === true} onChange={event => update({ chat: { ...selection.chat, include_hidden: event.target.checked } })} /><span>把隐藏的旧消息也带过去</span></label>
            {!selection.chat.include_hidden && hiddenCount > 0 && <p className="st-note">不勾选的话，这 {hiddenCount} 条只留在这里回看，不会发给模型。</p>}
          </>}
        </details>

        <details className="st-block">
          <summary>接到哪 <small>{view.title} · {branchLabel(view)}</small></summary>
          <p className="st-note">要在别的小剧场或分支里接续，用右上角的切换。</p>
          <label className="st-field">每次带多少条前文<input type="number" min="0" max="2000" disabled={isBusyOrBlocked} value={selection.context_messages ?? 12} onChange={event => update({ context_messages: Number(event.target.value) })} /></label>
          <p className="st-note">正文按原样发送，不按字数截断。</p>
        </details>

        <details className="st-block">
          <summary>谁是谁 {selection.character ? <small>{sourceLabel(state.catalog, selection.character, '角色卡')}</small> : <small>还没选角色卡</small>}</summary>
          <SourceSelect catalog={state.catalog} kinds={['character']} label="角色卡" value={selection.character} onChange={selectCharacterSource} />
          <div className="st-fields-two">
            <label className="st-field">你的名字<input disabled={isBusyOrBlocked} value={selection.mapping.user_name || ''} onChange={event => update({ mapping: { ...selection.mapping, user_name: event.target.value } })} /></label>
            <label className="st-field">角色名字<input disabled={isBusyOrBlocked} value={selection.mapping.character_name || ''} onChange={event => update({ mapping: { ...selection.mapping, character_name: event.target.value } })} /></label>
          </div>
          <label className="st-field">你的设定（persona）<textarea rows="3" disabled={isBusyOrBlocked} value={selection.mapping.persona || ''} onChange={event => update({ mapping: { ...selection.mapping, persona: event.target.value } })} /></label>
          {!selection.mapping.persona && <p className="st-note">你的设定留空时发送会留空；角色名字或你的名字留空且已选角色卡/聊天记录时，保存后会自动沿用来源名。</p>}
          <div className="st-actions">
            <button type="button" className="text-button" disabled={isBusyOrBlocked || (!selection.mapping.user_name && !selection.mapping.persona)}
              onClick={() => controller.saveUserProfile(selection.mapping)}>保存为我的资料</button>
            {state.userProfile && <button type="button" className="text-button" disabled={isBusyOrBlocked}
              onClick={() => update({ mapping: { ...selection.mapping, user_name: state.userProfile.user_name || selection.mapping.user_name,
                persona: state.userProfile.persona || selection.mapping.persona } })}>填入我的资料</button>}
          </div>
          <p className="st-note">若选定的角色卡自带内嵌世界书，会自动挂载到上方「世界书」列表，默认公开并开启非禁用条目。</p>
        </details>

        <details className="st-block">
          <summary>旧记忆 {selection.memory ? <small>{selection.memory.page_ids?.length || 0} 页</small> : <small>不用旧记忆</small>}</summary>
          <SourceSelect catalog={state.catalog} kinds={['chat']} label="含记忆扩展的聊天记录" value={selection.memory} onChange={source => { update({ memory: source ? { ...source, page_ids: [] } : null }); load(source); }} />
          {selection.memory && <>
            <button type="button" className="text-button" onClick={() => load(selection.memory)}>读取记忆页</button>
            {memoryEntry?.status === 'ready' && ((memoryEntry.data?.memory_pages || []).length
              ? <><div className="st-actions">
                <button type="button" className="text-button" disabled={isBusyOrBlocked} onClick={() => update({ memory: { ...selection.memory, page_ids: (memoryEntry.data.memory_pages || []).map(page => page.page_id) } })}>全选 {memoryEntry.data.memory_pages.length} 页</button>
                <button type="button" className="text-button" disabled={isBusyOrBlocked} onClick={() => update({ memory: { ...selection.memory, page_ids: [] } })}>全不选</button>
              </div><div className="st-memory-pages">{memoryEntry.data.memory_pages.map(page => <div className="st-memory-page" key={page.page_id}>
                <label className="st-check"><input type="checkbox" disabled={isBusyOrBlocked} checked={(selection.memory.page_ids || []).includes(page.page_id)} onChange={() => {
                  const ids = selection.memory.page_ids || [];
                  update({ memory: { ...selection.memory, page_ids: ids.includes(page.page_id) ? ids.filter(id => id !== page.page_id) : [...ids, page.page_id] } });
                }} /><span>{page.title || page.page_id}<small>{page.date || '日期未提供'} · {page.character_count || 0} 字</small></span></label>
                <button type="button" className="text-button" onClick={() => controller.readOriginal(selection.memory.source_id, selection.memory.version, null, page.page_id)}>看原页</button>
              </div>)}</div></>
              : <p className="st-note">这份聊天没有可选的旧记忆页。</p>)}
          </>}
          <p className="st-note">只读取选中页的文字和日期；不会启用嵌入或自动提取。</p>
        </details>

        <details className="st-block">
          <summary>确认 <small>{reason || '可以接续'}</small></summary>
          <label className="st-check"><input type="checkbox" checked={state.view?.speech_script === true}
            onChange={event => controller.setSpeechScript(event.target.checked)} />
            <span>让 AI 顺带写朗读稿（标好谁在说，台词用英文）</span></label>
          <p className="st-note">打开后，每次续写的回复里会多交一段人物台词朗读稿：每句标上说话人（你的名字和角色名）和语气标签（如 [amused]、[soft][sighs]），台词用英文。朗读时对白用那个人的声音，旁白仍由翻译模型现翻、用旁白声音。模型没交稿、漏标签或格式不对时，会自动退回翻译；旧消息没有稿子，也走翻译并按对白补语气。</p>
          <dl className="st-facts">
            <dt>聊天</dt><dd>{selection.chat ? `第 ${selection.chat.start_line || '?'}–${selection.chat.end_line || '?'} 行${selection.chat.include_hidden ? '（含隐藏）' : ''}` : '不接聊天'}</dd>
            <dt>角色</dt><dd>{selection.character ? sourceLabel(state.catalog, selection.character, '角色卡') : '不换角色卡'}</dd>
            <dt>世界书</dt><dd>{(selection.books || []).length} 份 · {booksTotal} 条</dd>
            <dt>旧记忆</dt><dd>{selection.memory?.page_ids?.length || 0} 页</dd>
            <dt>前文</dt><dd>{selection.context_messages ?? 12} 条</dd>
          </dl>
        </details>
      </div>
    </details>

    <div ref={previewAnchorRef} className="st-apply-preview-anchor">
      <ApplicationPreview state={state} controller={controller} blocked={blocked || busy} title="这次会带过去的内容" />
    </div>

    <div className={`st-apply-bar${diff.isDirty ? ' is-dirty' : ''}`}>
      <span className="st-apply-reason">
        {busy ? (diff.isFirstAdopt ? '正在接续…' : '正在保存…')
          : reason ? reason
            : diff.isDirty ? <span className="st-apply-diff">{diff.summaryText}</span>
              : diff.summaryText}
      </span>
      <div className="st-actions">
        {diff.isDirty && !diff.isFirstAdopt && (
          <button type="button" className="text-button" disabled={isBusyOrBlocked} onClick={resetDraft}>还原</button>
        )}
        <button type="button" className="text-button" disabled={isBusyOrBlocked || !materials.length || pendingBookLoading || pendingBookError} onClick={previewApply}>先看看会带什么</button>
        <button type="button" className="button primary" disabled={primaryButtonDisabled} onClick={apply}>
          {diff.isFirstAdopt ? '接续这些材料' : '保存改动'}
        </button>
      </div>
    </div>

    {entryEditor !== null && (() => {
      const book = (selection.books || [])[entryEditor];
      if (!book) return null;
      const entry = bookEntry(book);
      const bookLimit = Number(entry?.data?.max_record_characters) || maxRecordLimit;
      const records = (entry?.data?.records || []).filter(record => record.record_type === 'worldbook_entry');
      const filename = sourceLabel(state.catalog, book, '世界书');
      return <EntryWorkbench mode="worldbook" title="世界书条目调整" subtitle={`${filename} · ${records.length} 条`}
        records={records} selected={book.record_ids || []} overrides={book.entry_overrides || {}}
        maxRecordCharacters={bookLimit}
        blockedIds={records.filter(record => (record.character_count || 0) > bookLimit).map(record => record.record_id)}
        itemId={record => record.record_id}
        onClose={() => setEntryEditor(null)}
        onApply={({ selected, overrides }) => {
          update({ books: selection.books.map((item, at) => at === entryEditor
            ? { ...item, record_ids: selected, entry_overrides: overrides } : item) });
          setEntryEditor(null);
        }} />;
    })()}
  </div>;
}
