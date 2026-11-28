import React, { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { sillytavernJobRunning } from '../sillytavern-controller.js';
import { branchLabel, display } from './model.js';
import { Reader } from './Reader.jsx';
import { TocRail } from './TocRail.jsx';
import { WorldbookDebug } from './WorldbookDebug.jsx';
import { HomePage } from './HomePage.jsx';
import { SourcePage } from './SourcePage.jsx';
import { AdoptionPage } from './AdoptionPage.jsx';
import { ArrangementPage } from './ArrangementPage.jsx';
import { DirectorPage } from './DirectorPage.jsx';
import { MemoryPage } from './MemoryPage.jsx';
import { RequestsPage } from './RequestsPage.jsx';
import { StSourcesPage } from './StSourcesPage.jsx';
import { useTheaterSignposts, TheaterSignpostsLedger, TheaterSignpostTray } from './TheaterSignposts.jsx';
import '../sillytavern.css';

const FALLBACK_SIGNPOSTS_CTRL = Object.freeze({
  hasApi: false,
  activeTray: null,
  openTray: () => {},
  closeTray: () => {},
  counts: { omen: 0, emergence: 0, companion: 0, thread: 0, total: 0 },
  visibleItems: [],
  standbyThread: null,
  activeThreads: [],
  resolvedThreads: [],
});
const useTheaterSignpostsSafe = typeof useTheaterSignposts === 'function'
  ? useTheaterSignposts
  : () => FALLBACK_SIGNPOSTS_CTRL;
const SignpostsLedgerSafe = typeof TheaterSignpostsLedger === 'function' ? TheaterSignpostsLedger : () => null;
const SignpostTraySafe = typeof TheaterSignpostTray === 'function' ? TheaterSignpostTray : () => null;

const PRIMARY_TABS = [
  { id: 'director', label: '导演' },
  { id: 'adopt', label: '世界书' },
  { id: 'style', label: '预设与文风' },
  { id: 'memory', label: '记忆' },
  { id: 'home', label: '资料库' },
];
const PAGE_TITLES = { home: '资料库', source: '资料详情', adopt: '世界书与接续', style: '预设与文风', director: '导演', memory: '记忆', requests: '发送记录', st: '从酒馆导入' };
const COMPACT_MEDIA = '(max-width: 1180px), (pointer: coarse), (hover: none), (max-width: 1440px) and (max-height: 560px)';
const mediaMatches = query => typeof window !== 'undefined' && typeof window.matchMedia === 'function'
  && Boolean(window.matchMedia(query)?.matches);

const UI_PREF_STORAGE_KEY = 'tidemark/ui-preferences/party-hotbar/1';
function readDocumentPolarity() {
  if (typeof document !== 'undefined' && document?.documentElement?.dataset?.skinPolarity === 'nocturne') {
    return 'nocturne';
  }
  try {
    const saved = JSON.parse(globalThis.localStorage?.getItem(UI_PREF_STORAGE_KEY) || 'null');
    if (saved?.skinPolarity === 'nocturne') return 'nocturne';
  } catch { /* Ignore storage read errors in sandboxed contexts. */ }
  return 'vellum';
}

export function SillyTavernPanel({ controller, onOpenSettings = () => {}, request, requestAudio, shellBridge = null }) {
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot, controller.getSnapshot);
  const hasShellBridge = Boolean(shellBridge);
  const [isCompact, setIsCompact] = useState(() => mediaMatches(COMPACT_MEDIA));
  const [drawer, setDrawer] = useState(() => ({
    open: hasShellBridge ? false : (typeof window === 'undefined' || !window.matchMedia ? true : !mediaMatches(COMPACT_MEDIA)),
    page: 'home',
    params: null,
  }));
  const [tocOpen, setTocOpen] = useState(() => hasShellBridge ? false : (typeof window === 'undefined' || !window.matchMedia
    ? true : !mediaMatches(COMPACT_MEDIA)));
  const [mobileToolsOpen, setMobileToolsOpen] = useState(false);
  const [newKind, setNewKind] = useState(null), [newName, setNewName] = useState(''), [newMode, setNewMode] = useState('blank');
  const [debugOpen, setDebugOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [vaultQuery, setVaultQuery] = useState(''), [vaultPos, setVaultPos] = useState('');
  const [localPolarity, setLocalPolarity] = useState(readDocumentPolarity);
  const tocBtnRef = useRef(null), drawerBtnRef = useRef(null), tocRef = useRef(null), drawerRef = useRef(null);
  const prevOverlayRef = useRef({ drawer: false, toc: false });
  const signpostsCtrl = useTheaterSignpostsSafe({ view: state.view, state, controller, request });
  const companionOpen = Boolean(shellBridge?.companionOpen);
  useEffect(() => { void controller.start(); return () => controller.dispose(); }, [controller]);
  useEffect(() => {
    if (companionOpen) {
      setDrawer(previous => previous.open ? { ...previous, open: false } : previous);
    }
  }, [companionOpen]);
  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return;
    const media = window.matchMedia(COMPACT_MEDIA);
    if (!media) return;
    const onChange = () => {
      const compact = Boolean(media.matches);
      setIsCompact(compact);
      if (compact) {
        setTocOpen(false);
        setDrawer(previous => previous.open ? { ...previous, open: false } : previous);
      } else {
        setMobileToolsOpen(false);
      }
    };
    media.addEventListener?.('change', onChange);
    return () => media.removeEventListener?.('change', onChange);
  }, []);
  useEffect(() => {
    const onKey = event => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      if (debugOpen || (typeof document !== 'undefined' && document.querySelector?.('dialog[open], .st-wb-overlay'))) return;
      if (state.original) { controller.closeOriginal(); return; }
      if (signpostsCtrl.activeTray) { signpostsCtrl.closeTray(); return; }
      if (mobileToolsOpen || newKind || deleteOpen) {
        setMobileToolsOpen(false);
        setNewKind(null);
        setNewName('');
        setDeleteOpen(false);
        return;
      }
      if (drawer.open && typeof document !== 'undefined' && drawerRef.current?.contains?.(document.activeElement)) {
        setDrawer(previous => previous.open ? { ...previous, open: false } : previous);
        return;
      }
      if (tocOpen && (mediaMatches(COMPACT_MEDIA) || hasShellBridge)) { setTocOpen(false); return; }
      setDrawer(previous => previous.open ? { ...previous, open: false } : previous);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [controller, state.original, debugOpen, signpostsCtrl.activeTray, mobileToolsOpen, newKind, deleteOpen, tocOpen, drawer.open, hasShellBridge]);
  useEffect(() => {
    setDrawer(previous => previous.open && previous.page === 'source' ? { ...previous, page: 'home', params: null } : previous);
  }, [state.view?.scope?.theater_id, state.view?.scope?.branch_id]);
  useEffect(() => { setNewKind(null); setNewName(''); setNewMode('blank'); setDeleteOpen(false); setMobileToolsOpen(false); },
    [state.view?.scope?.theater_id, state.view?.scope?.branch_id]);
  useEffect(() => { setVaultQuery(state.query || ''); }, [state.query]);
  useEffect(() => {
    if (!state.importResult) return;
    setMobileToolsOpen(false);
    if (mediaMatches(COMPACT_MEDIA)) {
      setNewKind(null);
      setNewName('');
      setDeleteOpen(false);
      setTocOpen(false);
    }
    setDrawer({ open: true, page: 'home', params: null });
  }, [state.importResult]);

  const view = state.view;
  const compactTocOpen = Boolean(view && tocOpen);
  const compactOverlayOpen = isCompact && (compactTocOpen || drawer.open);
  useEffect(() => {
    const prev = prevOverlayRef.current;
    const nextDrawer = Boolean(isCompact && drawer.open);
    const nextToc = Boolean(isCompact && compactTocOpen);
    if (isCompact) {
      if (!prev.drawer && nextDrawer) {
        (drawerRef.current?.querySelector?.('.st-drawer-tab.is-active, .st-drawer-close, button') || drawerRef.current)?.focus?.();
      } else if (!prev.toc && nextToc) {
        (tocRef.current?.querySelector?.('.st-toc-collapse, input, button') || tocRef.current)?.focus?.();
      } else if (prev.drawer && !nextDrawer && !nextToc) {
        drawerBtnRef.current?.focus?.();
      } else if (prev.toc && !nextToc && !nextDrawer) {
        tocBtnRef.current?.focus?.();
      }
    }
    prevOverlayRef.current = { drawer: nextDrawer, toc: nextToc };
  }, [isCompact, drawer.open, compactTocOpen]);
  const blocked = !view || state.pending || state.loading || Boolean(state.attempt) || sillytavernJobRunning(view?.active_job);
  const creating = state.loading || state.pending || Boolean(state.attempt) || sillytavernJobRunning(view?.active_job);
  const hasActivePrompt = Boolean(newKind || deleteOpen);
  const mobileToolsExpanded = mobileToolsOpen || hasActivePrompt;
  const warningCount = view?.warnings?.length || 0;
  const effectivePolarity = shellBridge?.skinPolarity === 'nocturne'
    ? 'nocturne'
    : (shellBridge?.skinPolarity === 'vellum' ? 'vellum' : localPolarity);
  const handleTogglePolarity = () => {
    if (typeof shellBridge?.onTogglePolarity === 'function') {
      shellBridge.onTogglePolarity();
      return;
    }
    const next = effectivePolarity === 'nocturne' ? 'vellum' : 'nocturne';
    setLocalPolarity(next);
    if (typeof document !== 'undefined' && document?.documentElement?.dataset) {
      document.documentElement.dataset.skinPolarity = next;
    }
    try {
      const prev = JSON.parse(globalThis.localStorage?.getItem(UI_PREF_STORAGE_KEY) || 'null');
      const base = prev && typeof prev === 'object' ? prev : { version: 1 };
      globalThis.localStorage?.setItem(UI_PREF_STORAGE_KEY, JSON.stringify({ ...base, skinPolarity: next }));
    } catch { /* Ignore storage write errors in sandboxed contexts. */ }
  };
  const go = (page, params = null) => {
    setMobileToolsOpen(false);
    if (companionOpen) shellBridge?.onCloseCompanion?.();
    if (mediaMatches(COMPACT_MEDIA)) {
      setNewKind(null);
      setNewName('');
      setDeleteOpen(false);
      setTocOpen(false);
    }
    setDrawer({ open: true, page, params });
  };
  const close = () => setDrawer(previous => ({ ...previous, open: false }));
  const toggleToc = () => {
    const next = !tocOpen;
    if (next) {
      setMobileToolsOpen(false);
      if (mediaMatches(COMPACT_MEDIA) || hasShellBridge) {
        setNewKind(null);
        setNewName('');
        setDeleteOpen(false);
        if (mediaMatches(COMPACT_MEDIA)) {
          setDrawer(previous => previous.open ? { ...previous, open: false } : previous);
        }
      }
    }
    setTocOpen(next);
  };
  const toggleMobileTools = () => {
    if (mobileToolsExpanded) {
      setMobileToolsOpen(false);
      setNewKind(null);
      setNewName('');
      setDeleteOpen(false);
      return;
    }
    if (mediaMatches(COMPACT_MEDIA) || hasShellBridge) {
      setNewKind(null);
      setNewName('');
      setDeleteOpen(false);
      setTocOpen(false);
      if (mediaMatches(COMPACT_MEDIA)) {
        setDrawer(previous => previous.open ? { ...previous, open: false } : previous);
      }
    }
    setMobileToolsOpen(true);
  };
  const page = drawer.page;
  const activeTab = PRIMARY_TABS.some(tab => tab.id === page) ? page : 'home';
  const submitNew = async event => {
    event.preventDefault();
    const kind = newKind;
    const title = newName.trim() || (kind === 'theater' ? '新小剧场' : '新分支');
    setNewKind(null); setNewName(''); setMobileToolsOpen(false);
    if (kind === 'theater') await controller.create(title, view && newMode !== 'blank' ? { copy: newMode } : {});
    else if (kind === 'branch') await controller.write('branch', { title });
    setNewMode('blank');
  };
  const leftStoneOpen = Boolean(compactTocOpen || (hasShellBridge && !isCompact && mobileToolsExpanded));
  const surfaceClassName = [
    'st-surface',
    hasShellBridge ? 'has-shell-bridge' : '',
    drawer.open ? 'is-drawer-open' : '',
    mobileToolsOpen ? 'is-mobile-tools-open' : '',
    hasActivePrompt ? 'has-active-prompt' : '',
    compactTocOpen ? 'is-toc-open' : '',
  ].filter(Boolean).join(' ');

  return <main className={surfaceClassName} aria-label="独立小剧场"
    data-skin-polarity={effectivePolarity}
    data-companion={companionOpen ? 'open' : 'closed'}
    data-tray={signpostsCtrl.activeTray || 'none'}
    data-left-drawer={leftStoneOpen ? 'open' : 'closed'}
    data-right-drawer={drawer.open ? 'open' : 'closed'}>
    {hasShellBridge && <>
      <div className="st-a-decor" aria-hidden="true">
        <div className="a-corridor-step-light" />
        <div className="a-corridor-step-foot-l" />
        <div className="a-corridor-step-mid" />
        <div className="a-corridor-step-deep" />
        <div className="a-corridor-hatch-upper" />
        <div className="a-corridor-hatch-mid" />
        <div className="a-stele-hatch" />
        <div className="a-stele-bg" />
        <svg className="a-stele-shrine-lines" viewBox="0 0 252 312" fill="none">
          <path d="M5 20 V5 H20 M8 15 V8 H15" stroke="var(--stele-rule-bright)" strokeWidth="1" />
          <path d="M232 5 H247 V20 M237 8 H244 V15" stroke="var(--stele-rule-bright)" strokeWidth="1" />
          <path d="M5 292 V307 H20 M8 297 V304 H15" stroke="var(--stele-rule-bright)" strokeWidth="1" />
          <path d="M232 307 H247 V292 M237 304 H244 V297" stroke="var(--stele-rule-bright)" strokeWidth="1" />
        </svg>
        <svg className="a-ward-corridor-svg" viewBox="0 0 252 516" fill="none">
          <line x1="20" y1="22" x2="158" y2="22" stroke="var(--rule-mid)" strokeWidth="1" />
          <line x1="20" y1="22" x2="20" y2="30" stroke="var(--axis-ink)" strokeWidth="1.4" />
          <path d="M36 22 V17 M52 22 V18 M68 22 V17 M84 22 V18 M100 22 V17 M116 22 V18 M132 22 V17 M148 22 V18" stroke="var(--rule-mid)" strokeWidth="0.9" />
          <text x="20" y="40" fontFamily="Sylfaen, Palatino Linotype, Georgia, serif" fontSize="9.5" letterSpacing="1.6" fill="var(--ink-sub)">MERIDIAN · IV</text>
          <line x1="20" y1="48" x2="146" y2="48" stroke="var(--rule-hair)" strokeWidth="0.8" strokeDasharray="4 3" />

          <g>
            <line x1="82" y1="74" x2="234" y2="74" stroke="var(--axis-ink)" strokeWidth="1.5" />
            <line x1="82" y1="74" x2="82" y2="85" stroke="var(--axis-ink)" strokeWidth="1.2" />
            <line x1="234" y1="74" x2="234" y2="85" stroke="var(--axis-ink)" strokeWidth="1.2" />
            <line x1="82" y1="184" x2="234" y2="184" stroke="var(--axis-ink)" strokeWidth="1.5" />
            <line x1="82" y1="173" x2="82" y2="184" stroke="var(--axis-ink)" strokeWidth="1.2" />
            <line x1="234" y1="173" x2="234" y2="184" stroke="var(--axis-ink)" strokeWidth="1.2" />
            <line x1="90" y1="84" x2="90" y2="154" stroke="var(--rule-strong)" strokeWidth="1.1" />
            <line x1="98" y1="90" x2="98" y2="154" stroke="var(--rule-mid)" strokeWidth="0.9" />
            <line x1="106" y1="84" x2="106" y2="154" stroke="var(--rule-mid)" strokeWidth="0.9" />
            <line x1="115" y1="94" x2="115" y2="154" stroke="var(--rule-strong)" strokeWidth="1.1" />
            <line x1="123" y1="84" x2="123" y2="154" stroke="var(--rule-mid)" strokeWidth="0.9" />
            <line x1="131" y1="90" x2="131" y2="154" stroke="var(--rule-mid)" strokeWidth="0.9" />
            <rect x="142" y="82" width="4" height="74" fill="var(--axis-ink)" />
            <rect x="150" y="82" width="3" height="74" fill="var(--cinnabar-pin)" />
            <line x1="162" y1="84" x2="162" y2="154" stroke="var(--rule-strong)" strokeWidth="1.1" />
            <line x1="170" y1="92" x2="170" y2="154" stroke="var(--rule-mid)" strokeWidth="0.9" />
            <line x1="178" y1="84" x2="178" y2="154" stroke="var(--rule-mid)" strokeWidth="0.9" />
            <line x1="187" y1="94" x2="187" y2="154" stroke="var(--rule-strong)" strokeWidth="1.1" />
            <line x1="195" y1="84" x2="195" y2="154" stroke="var(--rule-mid)" strokeWidth="0.9" />
            <line x1="204" y1="90" x2="204" y2="154" stroke="var(--rule-mid)" strokeWidth="0.9" />
            <line x1="213" y1="84" x2="213" y2="154" stroke="var(--rule-strong)" strokeWidth="1.1" />
            <line x1="222" y1="92" x2="222" y2="154" stroke="var(--rule-mid)" strokeWidth="0.9" />
            <rect x="108" y="159" width="100" height="19" fill="var(--stele-bg)" stroke="var(--rule-mid)" strokeWidth="1" />
            <line x1="102" y1="168.5" x2="108" y2="168.5" stroke="var(--axis-ink)" strokeWidth="1" />
            <line x1="208" y1="168.5" x2="214" y2="168.5" stroke="var(--axis-ink)" strokeWidth="1" />
            <text x="158" y="172.5" textAnchor="middle" fontFamily="Sylfaen, Palatino Linotype, Georgia, serif" fontSize="10.5" letterSpacing="1.4" fill="var(--stele-ink)">Τ · CCC · 300</text>
          </g>

          <g>
            <path d="M84 218 V204 H98" stroke="var(--axis-ink)" strokeWidth="1.3" />
            <path d="M218 204 H232 V218" stroke="var(--axis-ink)" strokeWidth="1.3" />
            <path d="M84 342 V356 H98" stroke="var(--axis-ink)" strokeWidth="1.3" />
            <path d="M218 356 H232 V342" stroke="var(--axis-ink)" strokeWidth="1.3" />
            <path d="M199.5 256.4 A48 48 0 1 0 199.5 303.6" stroke="var(--rule-mid)" strokeWidth="0.9" />
            <path d="M195.8 263.8 A42 42 0 1 0 195.8 296.2" stroke="var(--axis-ink)" strokeWidth="1.9" />
            <rect x="193" y="260" width="5" height="5" fill="var(--step-deep)" stroke="var(--axis-ink)" strokeWidth="1" />
            <rect x="193" y="295" width="5" height="5" fill="var(--step-deep)" stroke="var(--axis-ink)" strokeWidth="1" />
            <path d="M185.2 272.2 A28 28 0 1 0 185.2 287.8" stroke="var(--rule-strong)" strokeWidth="1" strokeDasharray="4.2 3.2" />
            <line x1="158" y1="234" x2="158" y2="241" stroke="var(--axis-ink)" strokeWidth="1.2" />
            <line x1="158" y1="319" x2="158" y2="326" stroke="var(--axis-ink)" strokeWidth="1.2" />
            <line x1="112" y1="280" x2="119" y2="280" stroke="var(--axis-ink)" strokeWidth="1.2" />
            <line x1="125.5" y1="247.5" x2="130.5" y2="252.5" stroke="var(--rule-mid)" strokeWidth="1" />
            <line x1="125.5" y1="312.5" x2="130.5" y2="307.5" stroke="var(--rule-mid)" strokeWidth="1" />
            <line x1="139" y1="292" x2="191" y2="258" stroke="var(--axis-ink)" strokeWidth="1.35" />
            <polygon points="193,256.8 186.5,258.4 189.2,262.4" fill="var(--axis-ink)" />
            <polygon points="158,271.5 159.9,278.1 166.5,280 159.9,281.9 158,288.5 156.1,281.9 149.5,280 156.1,278.1" fill="var(--cinnabar-pin)" />
            <rect x="156.6" y="278.6" width="2.8" height="2.8" transform="rotate(45 158 280)" fill="var(--paper-pure)" />
            <polygon points="102,222 102.9,225.1 106,226 102.9,226.9 102,230 101.1,226.9 98,226 101.1,225.1" fill="var(--axis-ink)" />
            <path d="M213 226 H219 M216 223 V229" stroke="var(--rule-strong)" strokeWidth="0.95" />
            <path d="M99 334 H105 M102 331 V337" stroke="var(--rule-strong)" strokeWidth="0.95" />
            <rect x="112" y="338" width="92" height="18" fill="var(--stele-bg)" stroke="var(--rule-mid)" strokeWidth="1" />
            <text x="158" y="350.5" textAnchor="middle" fontFamily="Sylfaen, Palatino Linotype, Georgia, serif" fontSize="10" letterSpacing="1.3" fill="var(--stele-ink)">Π · LXXX · 80</text>
          </g>

          <g>
            <rect x="52" y="382" width="13" height="13" fill="var(--paper-pure)" stroke="var(--axis-ink)" strokeWidth="1.3" />
            <rect x="55.5" y="385.5" width="6" height="6" fill="var(--axis-ink)" />
            <rect x="70" y="382" width="13" height="13" fill="transparent" stroke="var(--axis-ink)" strokeWidth="1.1" />
            <text x="92" y="392.2" fontFamily="Sylfaen, Palatino Linotype, Georgia, serif" fontSize="10.5" fontWeight="bold" letterSpacing="1.2" fill="var(--ink-heavy)">Γ · III (3)</text>
            <line x1="154" y1="388.5" x2="222" y2="388.5" stroke="var(--rule-mid)" strokeWidth="1" />
            <rect x="48" y="410" width="174" height="54" fill="var(--rule-mid)" opacity="0.35" />
            <rect x="44" y="406" width="174" height="54" fill="var(--stele-bg)" stroke="var(--axis-ink)" strokeWidth="1.5" />
            <rect x="48.5" y="410.5" width="165" height="45" fill="none" stroke="var(--stele-rule-bright)" strokeWidth="0.95" />
            <path d="M44 406 H39 M44 406 V401 M218 406 H223 M218 406 V401 M44 460 H39 M44 460 V465 M218 460 H223 M218 460 V465" stroke="var(--axis-ink)" strokeWidth="1.2" />
            <polygon points="60,428 61.1,431.9 65,433 61.1,434.1 60,438 58.9,434.1 55,433 58.9,431.9" fill="var(--stele-ink)" />
            <polygon points="202,428 203.1,431.9 207,433 203.1,434.1 202,438 200.9,434.1 197,433 200.9,431.9" fill="var(--stele-ink)" />
            <text x="131" y="437.5" textAnchor="middle" fontFamily="Sylfaen, Palatino Linotype, Georgia, serif" fontSize="14.5" fontWeight="bold" letterSpacing="2.2" fill="var(--stele-ink)">͵ΑΤΠΓ · 1383</text>
            <text x="131" y="450.5" textAnchor="middle" fontFamily="Cascadia Mono, Consolas, monospace" fontSize="7.8" letterSpacing="1.6" fill="var(--stele-ink-sub)">1000 + 300 + 80 + 3</text>
            <line x1="218" y1="433" x2="252" y2="433" stroke="var(--axis-ink)" strokeWidth="1.6" />
            <path d="M243.8 429.2 A8.5 8.5 0 1 0 243.8 436.8" fill="var(--paper-pure)" stroke="var(--axis-ink)" strokeWidth="1.4" />
            <rect x="233.2" y="430.2" width="5.6" height="5.6" transform="rotate(45 236 433)" fill="var(--axis-ink)" />
            <rect x="247" y="424" width="5" height="18" fill="var(--stele-bg)" stroke="var(--axis-ink)" strokeWidth="1.2" />
            <line x1="56" y1="474" x2="206" y2="474" stroke="var(--rule-mid)" strokeWidth="0.9" />
            <line x1="88" y1="478" x2="174" y2="478" stroke="var(--rule-hair)" strokeWidth="0.8" />
          </g>
        </svg>
        <div className="a-meridian-axis" />
        <div className="a-header-step-light" />
        <div className="a-header-step-mid" />
        <div className="a-header-hatch" />
        <div className="a-header-double-rule" />
        <svg className="a-header-caliper-start" viewBox="0 0 32 24" fill="none">
          <rect x="0" y="3" width="6" height="18" fill="var(--step-deep)" stroke="var(--axis-ink)" strokeWidth="1.2" />
          <line x1="6" y1="12" x2="28" y2="12" stroke="var(--axis-ink)" strokeWidth="1.4" />
          <path d="M23.5 8.5 A7 7 0 1 0 23.5 15.5" fill="var(--paper-pure)" stroke="var(--axis-ink)" strokeWidth="1.3" />
          <rect x="15.5" y="9.5" width="5" height="5" transform="rotate(45 18 12)" fill="var(--axis-ink)" />
        </svg>
        <svg className="a-header-caliper-end" viewBox="0 0 32 24" fill="none">
          <rect x="26" y="3" width="6" height="18" fill="var(--step-deep)" stroke="var(--axis-ink)" strokeWidth="1.2" />
          <line x1="4" y1="12" x2="26" y2="12" stroke="var(--axis-ink)" strokeWidth="1.4" />
          <path d="M8.5 8.5 A7 7 0 1 1 8.5 15.5" fill="var(--paper-pure)" stroke="var(--axis-ink)" strokeWidth="1.3" />
          <rect x="11.5" y="9.5" width="5" height="5" transform="rotate(45 14 12)" fill="var(--axis-ink)" />
        </svg>
        <div className="a-marg-shoulder-light" />
        <div className="a-marg-shoulder-mid" />
        <div className="a-marg-shoulder-hatch" />
        <svg className="a-marg-astrolabe-svg" viewBox="1068 62 324 356" fill="none">
          <path d="M1298 72.6 A240 240 0 0 1 1362 369" stroke="var(--axis-ink)" strokeWidth="1.5" />
          <path d="M1303 69.2 A246 246 0 0 1 1367.5 371.5" stroke="var(--rule-mid)" strokeWidth="0.8" />
          <path d="M1292 77.5 A232 232 0 0 1 1354.8 365.4" stroke="var(--rule-mid)" strokeWidth="0.85" strokeDasharray="5 4" />
          <rect x="1294.5" y="69.5" width="6.5" height="6.5" fill="var(--step-deep)" stroke="var(--axis-ink)" strokeWidth="1.1" />
          <rect x="1358.8" y="365.8" width="6.5" height="6.5" fill="var(--step-deep)" stroke="var(--axis-ink)" strokeWidth="1.1" />
          <line x1="1318" y1="90.3" x2="1324.5" y2="84.2" stroke="var(--axis-ink)" strokeWidth="1.2" />
          <line x1="1338.5" y1="114.2" x2="1344" y2="109.8" stroke="var(--rule-mid)" strokeWidth="0.9" />
          <line x1="1355.8" y1="140" x2="1363.8" y2="135.4" stroke="var(--axis-ink)" strokeWidth="1.2" />
          <line x1="1369.7" y1="168.1" x2="1376" y2="165.4" stroke="var(--rule-mid)" strokeWidth="0.9" />
          <line x1="1379.8" y1="197.9" x2="1388.2" y2="195.6" stroke="var(--axis-ink)" strokeWidth="1.2" />
          <line x1="1385.9" y1="228.7" x2="1392" y2="227.9" stroke="var(--rule-mid)" strokeWidth="0.9" />
          <line x1="1388" y1="260" x2="1392" y2="260" stroke="var(--axis-ink)" strokeWidth="1.3" />
          <line x1="1385.9" y1="291.3" x2="1392" y2="292.1" stroke="var(--rule-mid)" strokeWidth="0.9" />
          <line x1="1379.8" y1="322.1" x2="1388.2" y2="324.4" stroke="var(--axis-ink)" strokeWidth="1.2" />
          <line x1="1370.5" y1="349.8" x2="1377" y2="352.5" stroke="var(--rule-mid)" strokeWidth="0.9" />
          <polygon points="1336,78 1337.1,81.8 1341,83 1337.1,84.2 1336,88 1334.9,84.2 1331,83 1334.9,81.8" fill="var(--axis-ink)" />
          <polygon points="1368,104 1368.9,106.9 1372,108 1368.9,109.1 1368,112 1367.1,109.1 1364,108 1367.1,106.9" fill="var(--rule-strong)" />
          <path d="M1350 82 H1356 M1353 79 V85" stroke="var(--rule-mid)" strokeWidth="0.9" />
        </svg>
        <div className="a-marginalia-guide" />
        <div className="a-right-rail-bg" />
        <div className="a-dock-step-outer" />
        <div className="a-dock-step-sub" />
        <div className="a-dock-step-inner" />
        <div className="a-dock-hatch-accent" />
        <div className="a-workbench-bolt-hatch" />
        <span className="rivet rivet-stele-axis" />
        <span className="rivet rivet-dock-axis" />
        <span className="rivet rivet-dock-seal" />
        <span className="rivet rivet-drawer-left" />
        <span className="rivet rivet-drawer-right" />
      </div>
      <aside className="st-stele-shell" aria-label="路标台主碑导航">
        <div className="stele-masthead">
          <div className="stele-brand-group">
            <button type="button" className="stele-brand" disabled={shellBridge.sidebarImporting} onClick={shellBridge.onGoLibrary}>路标台</button>
            <button type="button" className="stele-ward-micro" onClick={() => shellBridge.onOpenWardGate?.()} aria-label="查看路标台扉页">͵ΑΤΠΓ</button>
          </div>
          <button type="button" className="stele-back" disabled={shellBridge.sidebarImporting} onClick={shellBridge.onGoLibrary}>◂ 回手札库</button>
        </div>
        <nav className="stele-nav" aria-label="全局主导航">
          <button type="button" className="stele-nav-item" onClick={shellBridge.onGoJournal}><span className="nav-idx">01</span>当前手札</button>
          <button type="button" className={`stele-nav-item${shellBridge.activeModal === 'reference' ? ' is-active' : ''}`} onClick={shellBridge.onOpenReference}><span className="nav-idx">02</span>查阅</button>
          <button type="button" className={`stele-nav-item${shellBridge.activeModal === 'tools' ? ' is-active' : ''}`} onClick={shellBridge.onOpenPendingTools}><span className="nav-idx">03</span><span>待处理{shellBridge.hasPendingTools && <span className="stele-pin-dot" aria-hidden="true" />}</span></button>
          <button type="button" className={`stele-nav-item${shellBridge.activeModal === 'creation' ? ' is-active' : ''}`} onClick={shellBridge.onOpenCreation}><span className="nav-idx">04</span>创作</button>
          <button type="button" className="stele-nav-item is-active" aria-current="page"><span className="nav-idx">05</span><span className="stele-pin-diamond" aria-hidden="true" />小剧场</button>
        </nav>
      </aside>
      <footer className="st-engine-footer" aria-label="引擎状态栏">
        <div className="a-engine-status">{shellBridge.engineFooterText || '引擎状态待同步'}</div>
        <div className="a-engine-actions">
          <button type="button" disabled={shellBridge.sidebarImporting} onClick={shellBridge.onGoLibrary}>新游戏 / 继续</button>
          <span>·</span>
          <button type="button" onClick={shellBridge.onOpenInfo}>帮助与日志</button>
        </div>
      </footer>
      <div className="st-edge-tools" aria-label="全局右侧工具栓">
        <button type="button" className={`a-edge-tool-v${companionOpen ? ' is-active' : ''}`} aria-expanded={companionOpen} onClick={shellBridge.onOpenCompanion}>
          <span className="edge-companion-pin" aria-hidden="true" />同伴的回应
        </button>
        <button type="button" className="a-edge-tool-v" onClick={() => onOpenSettings()}>设置</button>
        <button type="button" className="a-edge-polarity" aria-label="切换日夜极性" title={effectivePolarity === 'nocturne' ? '当前：夜态暗曜 · 点击切换日态羊皮' : '当前：日态羊皮 · 点击切换夜态暗曜'} onClick={handleTogglePolarity}>
          <span className="polarity-glyph" aria-hidden="true" />
          <span>日/夜</span>
        </button>
      </div>
      {!isCompact && mobileToolsExpanded && <div className="st-vault-backdrop" aria-hidden="true" onClick={toggleMobileTools} />}
    </>}
    <header className="st-heading">
      <div className="st-heading-title">
        <h1>{view?.title || '小剧场'}</h1>
        <p>{view ? <>{branchLabel(view)}<span className="st-saved-meta">{` · ${view.saved_at ? `已保存于 ${view.saved_at}` : '保存状态待核对'}`}</span></> : '导入资料，选好范围，接着写。'}</p>
      </div>
      <div className="st-heading-controls">
        <div className="st-heading-manage">
          {hasShellBridge && <div className="st-vault-head">
            <span className="ld-title">卷宗 · 查找匣</span>
            <button type="button" className="ld-close" onClick={toggleMobileTools}>收起 ◂</button>
          </div>}
          <label className="st-compact-field">小剧场<select value={view?.scope?.theater_id || ''} onChange={event => { if (event.target.value) { setMobileToolsOpen(false); controller.open(event.target.value); } }}>
            <option value="">选择已保存的小剧场</option>
            {(state.catalog?.theaters || []).map(theater => <option key={theater.theater_id} value={theater.theater_id}>{theater.title || '未命名小剧场'}</option>)}
          </select></label>
          {view && <label className="st-compact-field">分支<select value={view.scope.branch_id} onChange={event => { setMobileToolsOpen(false); controller.open(view.scope.theater_id, event.target.value); }}>
            {(view.branches || []).map((branch, idx) => <option key={branch.branch_id} value={branch.branch_id}>{branch.title || `分支 ${idx + 1}`}</option>)}</select></label>}
          {view && <button type="button" className="button small danger" disabled={blocked || (view.branches || []).length <= 1}
            title={(view.branches || []).length <= 1 ? '至少保留一条分支' : '删除当前分支'}
            onClick={() => setDeleteOpen(open => !open)}>删除分支</button>}
          <div className="st-new-actions">
            <button type="button" className="button small" disabled={creating}
              onClick={() => { setNewKind(kind => kind === 'theater' ? null : 'theater'); setNewName(''); setNewMode('blank'); }}>新建小剧场</button>
            {view && <button type="button" className="button small" disabled={creating}
              onClick={() => { setNewKind(kind => kind === 'branch' ? null : 'branch'); setNewName(''); }}>另存分支</button>}
          </div>
          {newKind && <form className="st-new-form" onSubmit={submitNew}>
            <input autoFocus aria-label={newKind === 'theater' ? '新小剧场名字' : '新分支名字'} value={newName}
              onChange={event => setNewName(event.target.value)}
              placeholder={newKind === 'theater' ? '新小剧场名字' : '新分支名字'} />
            {newKind === 'theater' && view && <select aria-label="新小剧场起点" value={newMode}
              onChange={event => setNewMode(event.target.value)}>
              <option value="blank">空白（重新设置）</option>
              <option value="settings">沿用当前设置（不带正文）</option>
              <option value="full">连正文一起复制</option>
            </select>}
            <button type="submit" className="button small primary" disabled={creating}>{newKind === 'theater' ? '创建' : '另存'}</button>
            <button type="button" className="text-button" onClick={() => { setNewKind(null); setNewName(''); }}>取消</button>
          </form>}
          <button type="button" className="button small" onClick={() => { setMobileToolsOpen(false); onOpenSettings(); }}>模型连接</button>
          {hasShellBridge && <div className="st-vault-search">
            <form className="linear-input-ruler" onSubmit={event => { event.preventDefault(); controller.refresh({ offset: 0, query: vaultQuery }); setMobileToolsOpen(false); }}>
              <span className="ruler-k">正文查找 ｜</span>
              <input type="text" value={vaultQuery} onChange={event => setVaultQuery(event.target.value)} placeholder="搜几个字…" aria-label="正文查找关键词" />
              <button type="submit" className="ruler-meta" disabled={!view || state.loading}>查找 ▸</button>
            </form>
            <form className="linear-input-ruler" onSubmit={event => { event.preventDefault(); controller.refresh({ offset: Math.max(0, Number(vaultPos) - 1) }); setMobileToolsOpen(false); }}>
              <span className="ruler-k">跳至拍号 ｜</span>
              <input type="number" min="1" max={view?.message_total || 1} value={vaultPos} onChange={event => setVaultPos(event.target.value)} placeholder="#001" aria-label="跳转到指定拍号" />
              <button type="submit" className="ruler-meta" disabled={!view || state.loading || !vaultPos}>定位 ▸</button>
            </form>
            <div className="st-vault-links">
              <button type="button" className="text-button" onClick={() => go('requests')}>发送记录</button>
              {view && <button type="button" className="text-button" onClick={toggleToc}>打开章节目录 ▸</button>}
            </div>
          </div>}
        </div>
        <div className="st-heading-nav">
          {view && <button ref={tocBtnRef} type="button" className={tocOpen ? 'button primary' : 'button'} aria-expanded={tocOpen} aria-controls="st-toc" onClick={toggleToc}>目录</button>}
          <button ref={drawerBtnRef} type="button" className={drawer.open ? 'button primary' : 'button'} aria-expanded={drawer.open} aria-controls="st-drawer" onClick={() => drawer.open ? close() : go(drawer.page || 'director')}>工作台</button>
          <button type="button" className={`button st-mobile-tools-btn${mobileToolsExpanded ? ' primary' : state.query ? ' is-filtered' : ''}`}
            aria-expanded={mobileToolsExpanded} onClick={toggleMobileTools}>管理/查找{warningCount > 0 ? ` · ${warningCount}` : ''}</button>
          <button type="button" className="button st-compact-polarity-btn" aria-label="切换日夜极性" title="切换日/夜色温" onClick={handleTogglePolarity}><span className="polarity-glyph" aria-hidden="true" /></button>
        </div>
      </div>
    </header>
    {deleteOpen && view && <div className="st-delete-confirm" role="alertdialog" aria-label="删除分支">
      <p>删除分支「{branchLabel(view)}」？这条分支的正文和发送记录会一起删除，不能恢复；其他分支、来源和世界书不动。</p>
      <div className="st-actions">
        <button type="button" className="button danger" disabled={blocked}
          onClick={() => { setDeleteOpen(false); setMobileToolsOpen(false); void controller.deleteBranch(); }}>确认删除</button>
        <button type="button" className="button" onClick={() => setDeleteOpen(false)}>取消</button>
      </div>
    </div>}
    {state.error && <div className="st-error" role="alert"><p>{state.error}</p><button type="button" className="text-button" onClick={() => controller.dismissError()}>收起</button></div>}
    {state.notice && <p className="st-status" role="status">{state.notice}</p>}
    {state.catalog?.storage_backup?.ok === false && <p className="st-warning" role="status">{state.catalog.storage_backup.detail || '当日日备份未完成；游戏存档和上一份成功备份仍保留。'}</p>}
    {view?.warnings?.length > 0 && <details className="st-view-warnings"><summary>材料与连接提醒（{view.warnings.length}）</summary>{view.warnings.map((item, index) => <p key={index}>{item.detail || item.message || display(item)}</p>)}</details>}
    <div className="st-body">
      {view && tocOpen && <>
        <div className="st-toc-backdrop" aria-hidden="true" onClick={() => setTocOpen(false)} />
        <TocRail state={state} controller={controller} containerRef={tocRef} modal={isCompact && tocOpen} tabIndex={isCompact && tocOpen ? -1 : undefined} onCollapse={() => setTocOpen(false)} />
      </>}
      <Reader state={state} controller={controller} view={view} blocked={blocked} inert={compactOverlayOpen}
        onOpenDrawer={go} onOpenSettings={onOpenSettings} onImport={() => controller.importFile('chat')}
        onCreate={() => controller.create('新小剧场')}
        onCollapseMobileTools={() => setMobileToolsOpen(false)}
        request={request} requestAudio={requestAudio}
        signpostsCtrl={signpostsCtrl} />
      {view && !isCompact && <SignpostsLedgerSafe view={view} signpostsCtrl={signpostsCtrl} />}
      {view && <SignpostTraySafe signpostsCtrl={signpostsCtrl} onOpenSettings={onOpenSettings} />}
      {drawer.open && <div className="st-drawer-backdrop" aria-hidden="true" onClick={close} />}
      <aside id="st-drawer" ref={drawerRef} className="st-drawer" aria-label="右侧工作台"
        role={isCompact && drawer.open ? 'dialog' : undefined}
        aria-modal={isCompact && drawer.open ? 'true' : undefined}
        tabIndex={isCompact && drawer.open ? -1 : undefined}
        hidden={!drawer.open}>
        <header className="st-drawer-head">
          <nav className="st-drawer-tabs" role="tablist" aria-label="工作台主导航">
            {PRIMARY_TABS.map(tab => {
              const selected = activeTab === tab.id;
              const badgeCount = tab.id === 'memory' && view?.memory?.pages?.length ? ` · ${view.memory.pages.length}`
                : tab.id === 'director' && view?.director_messages?.length ? ` · ${view.director_messages.length}` : '';
              return <button type="button" role="tab" key={tab.id}
                className={`st-drawer-tab${selected ? ' is-active' : ''}`}
                aria-selected={selected}
                onClick={() => go(tab.id)}>
                {tab.label}{badgeCount}
              </button>;
            })}
          </nav>
          <div className="st-drawer-subbar">
            <span className="st-drawer-subtitle">
              {!PRIMARY_TABS.some(tab => tab.id === page) && <button type="button" className="text-button" onClick={() => go('home')}>← 返回资料库</button>}
              <strong>{PAGE_TITLES[page] || '工作台'}</strong>
            </span>
            <div className="st-drawer-secondary">
              {view && <button type="button" className={`text-button${page === 'requests' ? ' is-active' : ''}`} onClick={() => go('requests')}>发送记录</button>}
              {view && <button type="button" className="text-button" disabled={!view?.selection?.books?.length} onClick={() => setDebugOpen(true)}>触发调试</button>}
              <button type="button" className={`text-button${page === 'st' ? ' is-active' : ''}`} onClick={() => go('st')}>酒馆导入</button>
              <button type="button" className="text-button st-drawer-close" onClick={close}>收起</button>
            </div>
          </div>
        </header>
        <div className="st-drawer-scroll">
          {page === 'home' && <HomePage state={state} controller={controller} blocked={blocked} go={go} />}
          {page === 'source' && <SourcePage state={state} controller={controller} params={drawer.params} go={go} blocked={blocked} />}
          {page === 'adopt' && <AdoptionPage state={state} controller={controller} blocked={blocked} params={drawer.params} go={go} />}
          {page === 'style' && <ArrangementPage state={state} controller={controller} blocked={blocked} params={drawer.params} onOpenSettings={onOpenSettings} />}
          {page === 'st' && <StSourcesPage state={state} controller={controller} blocked={blocked} go={go} />}
          {page === 'director' && <DirectorPage state={state} controller={controller} blocked={blocked} go={go} />}
          {page === 'memory' && <MemoryPage state={state} controller={controller} blocked={blocked} />}
          {page === 'requests' && <RequestsPage state={state} controller={controller} />}
        </div>
      </aside>
    </div>
    {debugOpen && <WorldbookDebug state={state} controller={controller} onClose={() => setDebugOpen(false)} />}
    {state.original && <section className="st-original-view" aria-label="原文件">
      <div className="st-actions"><h2>原文件 · {state.original.source?.filename} · v{state.original.source?.version}</h2>
        <button type="button" className="button" autoFocus onClick={() => controller.closeOriginal()}>关闭</button></div>
      <p className="st-note">{state.original.original?.byte_count ?? '未知'} 字节；这里按纯文本显示，可以选中复制。</p>
      <pre tabIndex="0">{display(state.original.text ?? state.original.raw)}</pre>
    </section>}
  </main>;
}

export default SillyTavernPanel;
