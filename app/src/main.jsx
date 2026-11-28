import React, { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { createPortal } from 'react-dom';
import { GameClient } from './client.js';
import { createBrowserHost, ensureRandomUUID } from './lan-host.js';
import { deriveSession, directorBadge, eventSummary, parseSettlementEvent, sources, stopReasons, stripDndSys, suggestionSources, voidedIds, previewText, pendingEncounter, encounterProposalReference } from './events.js';
import { BeatProse, BranchChoices, DirectorBadge, EncounterDialog, SettlementStrip, SuggestionHeading, TimelineContent } from './beat-presentation.jsx';
import { SpeechCopy } from './SpeechCopy.jsx';
import { AudioController } from './audio-controller.js';
import { SpeechPlaybackContext, BeatAudio, SpeechNowPlaying } from './SpeechPlayer.jsx';
import { coast, symbols } from './assets.js';
import { Sidebar } from './Sidebar.jsx';
import { ExtensionSurface } from './ExtensionSurface.jsx';
import { ExtensionManager } from './ExtensionManager.jsx';
import { Settings, NarratorStatus, NarrativeStyleSettings } from './Settings.jsx';
import { MemoryPanel } from './MemoryPanel.jsx';
import { MemoryController } from './memory-controller.js';
import { MemoryManagementController } from './memory-management-controller.js';
import { MemoryManagementPanel } from './MemoryManagementPanel.jsx';
import { CombatPanel } from './Combat.jsx';
import { RuntimeCombatController, RuntimeCombatPanel, RuntimeReadGate } from './combat_v1/RuntimeCombat.jsx';
import { RuntimeBeginController } from './combat_v1/begin-controller.js';
import { RuntimeBegin } from './combat_v1/RuntimeBegin.jsx';
import { CompanionIntentController } from './combat_v1/companion-controller.js';
import { CompanionIntent } from './combat_v1/CompanionIntent.jsx';
import { hasPendingRuntimeReading } from './combat_v1/combat-presentation.js';
import { PlayController } from './play-controller.js';
import { PlayPanel, currentPlayEncounters } from './PlayPanel.jsx';
import { JourneyController } from './journey-controller.js';
import { JourneyPanel } from './JourneyPanel.jsx';
import { WorldController } from './world-controller.js';
import { WorldActionPanel, WorldActionProgress } from './WorldActionPanel.jsx';
import { WorldAbilityDock, WorldAbilityDrawer } from './WorldAbilityDock.jsx';
import { WorldActionReceipt, publicActionReceipts } from './WorldActionReceipt.jsx';
import { JourneyInputCard, journeyInputItems } from './JourneyInputCard.jsx';
import { abilitySelection, worldAbilityGroups } from './world-ability-model.js';
import { PartyRail, PartyDetail, InventoryPanel, QuickInventoryPopover } from './PartyPanels.jsx';
import { actorLayout, updateUIPreferences, useUIPreferences } from './ui-preferences.js';
import { worldActors } from './party-world.js';
import { ModelOutcomeNotice } from './ModelOutcomeNotice.jsx';
import { OpeningScene } from './OpeningScene.jsx';
import { openingInputGate } from './scene-opening.js';
import { createModalLeaveGate } from './style-preset-wiring.js';
import { DirectorPanel } from './DirectorPanel.jsx';
import { DirectorChatWindow } from './DirectorChatWindow.jsx';
import { BeatTraceModal } from './BeatTracePanel.jsx';
import { CharacterLibrary } from './CharacterLibrary.jsx';
import { ModuleImportWizard } from './ModuleImportWizard.jsx';
import { SillyTavernController } from './sillytavern-controller.js';
import { SillyTavernPanel } from './sillytavern/SillyTavernPanel.jsx';
import { LaunchWardGate } from './LaunchWardGate.jsx';
import { WindowChrome } from './WindowChrome.jsx';
import { WorldOracleBar } from './WorldOracleBar.jsx';
import { originalModelRequest } from './model-outcome.js';
import { askContext, decisionAskContext, constraintText, historicalMaterial } from './sidebar.js';
import './prototype.css';
import './styles.css';
import './journal-layout.css';
import './party-hotbar.css';
import './ui-theme.css';
import './model-setup.css';
import './director-chat.css';
import './workspace-layout.css';
import './beat-trace.css';
import './character.css';
import './extension-core.css';
import './world-oracle.css';
import './journal-workbench.css';

if (typeof React !== 'undefined') globalThis.__storyExtensionRuntime = Object.freeze({ React,
  ReactDOM: Object.freeze({ createPortal: typeof createPortal === 'function' ? createPortal : null }),
  ReactDOMClient: Object.freeze({ createRoot: typeof createRoot === 'function' ? createRoot : null }) });

const useCallbackSafe = typeof useCallback === 'function' ? useCallback : fn => fn;
const useUIPrefsSafe = typeof useUIPreferences === 'function' ? useUIPreferences : () => ({});
const worldActorsSafe = typeof worldActors === 'function' ? worldActors : () => [];
const actorLayoutSafe = typeof actorLayout === 'function' ? actorLayout : () => null;
const journeyItemsSafe = typeof journeyInputItems === 'function' ? journeyInputItems : () => [];
const encounterRefSafe = typeof encounterProposalReference === 'function' ? encounterProposalReference : () => null;
const ExtensionManagerPage = typeof ExtensionManager === 'function' ? ExtensionManager : () => null;
const ExtensionSurfacePage = typeof ExtensionSurface === 'function' ? ExtensionSurface : () => null;

if (typeof ensureRandomUUID === 'function') ensureRandomUUID();
const host = window?.host || (typeof createBrowserHost === 'function' ? createBrowserHost() : undefined);
const client = new GameClient(host);
const sillyTavernController = typeof SillyTavernController === 'function' && host?.sillytavern ? new SillyTavernController(host.sillytavern) : null;
const SillyTavernPage = typeof SillyTavernPanel === 'function' ? SillyTavernPanel : () => null;
const WardGateOverlay = typeof LaunchWardGate === 'function' ? LaunchWardGate : () => null;
const WindowChromeBar = typeof WindowChrome === 'function' ? WindowChrome : () => null;
const audioController = typeof AudioController === 'function' ? new AudioController(client) : null;
const PlaybackProvider = typeof SpeechPlaybackContext !== 'undefined' ? SpeechPlaybackContext.Provider : ({ children }) => children;
const BeatPlayer = typeof BeatAudio === 'function' ? BeatAudio : () => null;
const AudioStatus = typeof SpeechNowPlaying === 'function' ? SpeechNowPlaying : () => null;
const OpeningGuide = typeof OpeningScene === 'function' ? OpeningScene : () => null;
const runtimeFallbackSnapshot = { status: 'unavailable', view: null, error: null, actionError: null,
  pending: false, previewPending: false, preview: null, retry: null, playerId: null, observerId: null };
const runtimeFallback = {
  subscribe: () => () => {},
  getSnapshot: () => runtimeFallbackSnapshot,
};
// Existing renderer tests strip imports and inject component stubs. Keeping the
// optional references behind `typeof` lets those tests exercise App unchanged.
const runtimeCombat = typeof RuntimeCombatController === 'function' ? new RuntimeCombatController(client) : null;
const runtimeStore = runtimeCombat || runtimeFallback;
const RuntimePanel = typeof RuntimeCombatPanel === 'function' ? RuntimeCombatPanel : () => null;
const RuntimeReading = typeof RuntimeReadGate === 'function' ? RuntimeReadGate : () => null;
const runtimeBegin = typeof RuntimeBeginController === 'function' ? new RuntimeBeginController(client, host) : null;
const RuntimeBeginPage = typeof RuntimeBegin === 'function' ? RuntimeBegin : () => null;
const companionController = typeof CompanionIntentController === 'function' && runtimeCombat ? new CompanionIntentController(client, host, runtimeCombat) : null;
const companionEmpty = { companion: null, busy: false, ticket: null, error: '', lookup: null };
const companionStore = companionController || { subscribe: () => () => {}, getSnapshot: () => companionEmpty };
const CompanionPage = typeof CompanionIntent === 'function' ? CompanionIntent : () => null;
const playController = typeof PlayController === 'function' ? new PlayController(client, host) : null;
const OrdinaryPlay = typeof PlayPanel === 'function' ? PlayPanel : () => null;
const journeyController = typeof JourneyController === 'function' ? new JourneyController(client, host) : null;
const JourneyPage = typeof JourneyPanel === 'function' ? JourneyPanel : () => null;
const journeyStore = journeyController || runtimeFallback;
if (playController && journeyController) { playController.peer = journeyController; journeyController.peer = playController; }
const worldController = typeof WorldController === 'function' ? new WorldController(client, host) : null;
const WorldPage = typeof WorldActionPanel === 'function' ? WorldActionPanel : () => null;
const WorldProgress = typeof WorldActionProgress === 'function' ? WorldActionProgress : () => null;
const AbilityDock = typeof WorldAbilityDock === 'function' ? WorldAbilityDock : () => null;
const AbilityDrawer = typeof WorldAbilityDrawer === 'function' ? WorldAbilityDrawer : () => null;
const ActionReceipt = typeof WorldActionReceipt === 'function' ? WorldActionReceipt : () => null;
const actionReceiptItems = typeof publicActionReceipts === 'function' ? publicActionReceipts : () => [];
worldController?.bindPeers([playController, journeyController].filter(Boolean));
const SpeechCopyPanel = typeof SpeechCopy === 'function' ? SpeechCopy : () => null;
const memoryController = typeof MemoryController === 'function' ? new MemoryController(client, host) : null;
const MemoryPage = typeof MemoryPanel === 'function' ? MemoryPanel : () => null;
const memoryManagementController = typeof MemoryManagementController === 'function' ? new MemoryManagementController(client, host) : null;
const MemoryManagementPage = typeof MemoryManagementPanel === 'function' ? MemoryManagementPanel : () => null;
const ModelResultNotice = typeof ModelOutcomeNotice === 'function' ? ModelOutcomeNotice : () => null;
const DirectorChat = typeof DirectorChatWindow === 'function' ? DirectorChatWindow : () => null;
const BeatTrace = typeof BeatTraceModal === 'function' ? BeatTraceModal : () => null;
const DirectorWork = typeof DirectorPanel === 'function' ? DirectorPanel : () => null;
const liveDirectorBadge = typeof directorBadge === 'function' ? directorBadge : () => null;
const DirectorStatus = typeof DirectorBadge === 'function' ? DirectorBadge : () => null;
const StyleSettings = typeof NarrativeStyleSettings === 'function' ? NarrativeStyleSettings : () => null;
const CharacterPage = typeof CharacterLibrary === 'function' ? CharacterLibrary : () => null;
const ModuleImportPage = typeof ModuleImportWizard === 'function' ? ModuleImportWizard : () => null;
const locationNames = { drowned_sailors: '溺亡水手滩', dragons_rest: '巨龙憩所', cursed_shipwreck: '诅咒沉船', seagrow_caves: '海藻洞窟', clifftop: '崖顶观测所' };
const locationName = (moduleId, ...locations) => {
  const location = locations.find(row => row?.location_id || row?.location_name);
  const id = location?.location_id;
  const name = location?.location_name || (id && locations.find(row => row?.location_id === id && row?.location_name)?.location_name);
  return (moduleId === 'stormwreck' ? locationNames[id] : null) || name || id || '场景尚未记录';
};
const moduleName = (id, name) => name || (id === 'stormwreck' ? '风暴礁岛之龙' : id) || '冒险手札';
const moduleDisplayName = row => row?.name_zh || row?.name || row?.module_name || row?.title;
const moduleForGame = state => {
  const game = state.game;
  const campaign = state.slice?.campaign || game?.state_slice?.campaign;
  const saved = state.games?.find(row => row.game_id === game?.game_id);
  const id = campaign?.module_id || game?.module_id || game?.state_slice?.plot?.module_id || saved?.module_id;
  const listed = id && state.modules?.find(row => row?.id === id);
  return { id, name: moduleName(id, game?.module_name || campaign?.module_name || saved?.module_name || moduleDisplayName(listed)) };
};
const getError = error => typeof error === 'string' ? error : error?.detail || error?.message || '操作暂未完成。';
const sameEncounterProposal = (left, right) => Boolean(left && right && left.proposal_id === right.proposal_id && left.event_id === right.event_id);
const directorInputGate = state => {
  const pending = state.directorPending;
  if (!pending || state.call) return null;
  if (pending.blocking) {
    return ['director_running', 'waiting_probe'].includes(pending.phase) ? 'waiting' : 'review';
  }
  if (pending.phase === 'probe_running' && pending.inputSaved) return 'waiting';
  return null;
};

function Icon({ name, className = '' }) {
  return <svg className={className} aria-hidden="true"><use href={`#i-${name}`} /></svg>;
}

function EmptyPage({ title, children, icon = 'spark' }) {
  return <section className="empty-page"><Icon name={icon} className="empty-illustration" /><h2>{title}</h2><div className="empty-copy">{children}</div></section>;
}

function Modal({ title, subtitle, onClose, children, wide = false, dismissible = true, className = '', beforeClose = null }) {
  const ref = useRef(null);
  const closing = useRef(false);
  const requestClose = async () => {
    if (!dismissible || closing.current) return;
    closing.current = true;
    try { if (!beforeClose || await beforeClose() === true) onClose(); }
    finally { closing.current = false; }
  };
  useEffect(() => {
    const active = document.activeElement;
    ref.current.showModal();
    const dialog = ref.current;
    return () => {
      dialog.close();
      if (active?.isConnected && !active.disabled && active.getClientRects().length) active.focus?.();
      else document.querySelector('[data-return-focus]')?.focus();
    };
  }, []);
  const renderPortal = typeof createPortal === 'function' ? createPortal : node => node;
  return renderPortal(<dialog ref={ref} className={[wide ? 'wide-dialog' : '', className].filter(Boolean).join(' ')} aria-label={title} onCancel={event => { event.preventDefault(); void requestClose(); }}>
    <div className="dialog-head"><div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div>{dismissible && <button className="dialog-close" onClick={() => void requestClose()} aria-label={`关闭${title}`} autoFocus>×</button>}</div>
    {children}
  </dialog>, document.body);
}

function SuspendedModal() { return null; }

function EngineNotice({ state, compact = false }) {
  const endpoint = state.endpoint;
  const disconnected = state.game && !state.readOnly && !state.connected && !state.loading && !state.openFailure;
  if (endpoint.status === 'ready' && !disconnected) return null;
  const titles = {
    starting: '引擎启动中', down: `引擎已断开，正在重启${endpoint.restart_attempt ? `（第 ${endpoint.restart_attempt} 次）` : ''}`,
    failed: '引擎没有起来', mismatch: '引擎版本不匹配',
  };
  const title = disconnected && endpoint.status === 'ready' ? '引擎连接已断开，正在重新连接' : titles[endpoint.status] || '引擎正在连接';
  return <section className={`engine-notice ${endpoint.status} ${compact ? 'compact' : ''}`} role="status" aria-live="polite">
    <span className="status-dot" /><div><strong>{title}</strong>{endpoint.detail && <p>{getError(endpoint.detail)}</p>}</div>
    {['failed', 'mismatch'].includes(endpoint.status) && <div className="row wrap"><button className="button small" onClick={() => host?.engine.retry()}>重试</button><button className="text-button" onClick={() => host?.app.exportDiagnostics()}>查看诊断</button></div>}
  </section>;
}

function Library({ state, onOpen, onOpenCharacters, notify, onOpenSettings, shellBridge = null, onOpenWardGate = null }) {
  const ready = state.endpoint.status === 'ready';
  const [fixture, setFixture] = useState(''), [clock, setClock] = useState('');
  const [selectedModuleId, setSelectedModuleId] = useState('');
  const [importOpen, setImportOpen] = useState(false);
  const rawModules = state.modules?.length ? state.modules : (state.createOptions?.modules || []);
  const availableModules = rawModules.filter(row => row?.id && row.valid !== false && !row.play_mode);
  const defaultModule = availableModules.find(row => row.id === selectedModuleId)
    || availableModules[0]
    || rawModules[0];
  const activeModuleId = defaultModule?.id || selectedModuleId || client.createModuleId?.();
  useEffect(() => { if (ready) void client.loadCreateOptions?.(activeModuleId); }, [ready, state.endpoint.port, state.endpoint.token, activeModuleId]);
  const options = !state.createOptionsModuleId || state.createOptionsModuleId === activeModuleId ? state.createOptions : null;
  const fixtures = options?.author_fixtures || [], clocks = options?.clock_declarations || [];
  const sampleReady = fixtures.some(row => row.fixture_id === fixture) && clocks.some(row => row.id === clock);
  const selectedFixture = fixtures.find(row => row.fixture_id === fixture), selectedClock = clocks.find(row => row.id === clock);
  const savedGames = state.games || [];
  const savedCountLabel = String(savedGames.length).padStart(2, '0');
  const witnessModuleTitle = state.game
    ? moduleForGame(state).name
    : moduleName(activeModuleId || state.createOptionsModuleId, moduleDisplayName(defaultModule));
  const engineLine = shellBridge?.endpointLabel
    || (ready ? `引擎就绪 · ${state.endpoint.health?.engine_version || '0.2.0'}` : '正在连接引擎');
  const triggerWardGate = onOpenWardGate || shellBridge?.onOpenWardGate || null;

  return <div className="lib-portal-shell" data-screen="library" data-skeleton="A">
    <div className="lib-decor" aria-hidden="true">
      <div className="lib-corridor-base" />
      <div className="lib-corridor-step-l1" />
      <div className="lib-corridor-step-l2" />
      <div className="lib-corridor-hatch" />

      <svg className="lib-corridor-instrument" viewBox="0 0 252 532" fill="none">
        <line x1="22" y1="24" x2="82" y2="24" stroke="var(--rule-strong)" strokeWidth="1.4" />
        <line x1="22" y1="186" x2="82" y2="186" stroke="var(--rule-strong)" strokeWidth="1.4" />
        <path d="M22 24 V34 M82 24 V34 M22 176 V186 M82 176 V186" stroke="var(--rule-strong)" strokeWidth="1.1" />
        <line x1="28" y1="34" x2="28" y2="160" stroke="var(--rule-mid)" strokeWidth="1" />
        <line x1="35" y1="34" x2="35" y2="152" stroke="var(--rule-hair)" strokeWidth="0.9" />
        <line x1="42" y1="34" x2="42" y2="160" stroke="var(--rule-mid)" strokeWidth="1" />
        <rect x="49" y="34" width="4.5" height="126" fill="var(--axis-ink)" />
        <rect x="57" y="34" width="2.5" height="126" fill="var(--rule-mid)" />
        <line x1="65" y1="34" x2="65" y2="152" stroke="var(--rule-hair)" strokeWidth="0.9" />
        <line x1="72" y1="34" x2="72" y2="160" stroke="var(--rule-mid)" strokeWidth="1" />
        <rect x="24" y="164" width="56" height="17" fill="var(--relief-cartouche-bg)" stroke="var(--rule-mid)" strokeWidth="1" />
        <text x="52" y="176" textAnchor="middle" fontFamily="Sylfaen, Palatino Linotype, Georgia, serif" fontSize="9.5" fill="var(--relief-cartouche-ink)" letterSpacing="0.8">Τ · CCC</text>

        <path d="M104 24 H116 M104 24 V36 M212 24 H200 M212 24 V36 M104 186 H116 M104 186 V174 M212 186 H200 M212 186 V174" stroke="var(--rule-mid)" strokeWidth="1.1" />
        <rect x="122" y="28" width="72" height="16" fill="var(--relief-cartouche-bg)" stroke="var(--rule-mid)" strokeWidth="0.95" />
        <text x="158" y="39.5" textAnchor="middle" fontFamily="Sylfaen, Palatino Linotype, Georgia, serif" fontSize="9" fill="var(--relief-cartouche-ink)" letterSpacing="0.8">Π · LXXX</text>
        <circle cx="158" cy="116" r="42" fill="var(--paper-sea)" stroke="var(--rule-hair)" strokeWidth="0.9" />
        <path d="M195 132 A40 40 0 1 1 195 100" stroke="var(--axis-ink)" strokeWidth="1.8" />
        <circle cx="158" cy="116" r="28" stroke="var(--rule-mid)" strokeWidth="1" strokeDasharray="4 3" />
        <circle cx="158" cy="116" r="15" fill="var(--step-deep)" stroke="var(--axis-ink)" strokeWidth="1" />
        <polygon points="158,106 160,114 168,116 160,118 158,126 156,118 148,116 156,114" fill="var(--axis-ink)" />
        <line x1="158" y1="116" x2="188" y2="136" stroke="var(--axis-ink)" strokeWidth="1.2" />
        <path d="M158 70 V76 M158 156 V162 M112 116 H118 M198 116 H204" stroke="var(--axis-ink)" strokeWidth="1.1" />

        <rect x="22" y="204" width="194" height="26" fill="var(--relief-cartouche-bg)" stroke="var(--axis-ink)" strokeWidth="1.2" />
        <rect x="25" y="207" width="188" height="20" stroke="var(--stele-rule-strong)" strokeWidth="0.8" />
        <polygon points="62,212.5 63.1,215.9 66.5,217 63.1,218.1 62,221.5 60.9,218.1 57.5,217 60.9,215.9" fill="var(--relief-cartouche-ink)" />
        <text x="119" y="221" textAnchor="middle" fontFamily="Sylfaen, Palatino Linotype, Georgia, serif" fontSize="11" fontWeight="bold" fill="var(--relief-cartouche-ink)" letterSpacing="1.6">͵ΑΤΠΓ · 1383</text>
        <polygon points="176,212.5 177.1,215.9 180.5,217 177.1,218.1 176,221.5 174.9,218.1 171.5,217 174.9,215.9" fill="var(--relief-cartouche-ink)" />

        <line x1="36" y1="264" x2="36" y2="508" stroke="var(--axis-ink)" strokeWidth="1.5" />
        <line x1="41" y1="264" x2="41" y2="508" stroke="var(--rule-mid)" strokeWidth="0.9" />
        <path d="M30 280 H46 M32 308 H44 M30 336 H48 M32 364 H44 M30 392 H48 M32 420 H44 M30 448 H48 M32 476 H44 M30 504 H46" stroke="var(--axis-ink)" strokeWidth="1" />
        <circle cx="96" cy="424" r="22" fill="var(--paper-sea)" stroke="var(--axis-ink)" strokeWidth="1.2" />
        <path d="M114 432 A20 20 0 1 1 114 416" stroke="var(--rule-mid)" strokeWidth="1" />
        <circle cx="96" cy="424" r="3.5" fill="var(--axis-ink)" />
        <line x1="41" y1="424" x2="74" y2="424" stroke="var(--axis-ink)" strokeWidth="1" strokeDasharray="3 2" />
        <rect x="46" y="453" width="100" height="15" fill="var(--paper-sea)" stroke="var(--rule-mid)" strokeWidth="0.9" />
        <text x="96" y="464" textAnchor="middle" fontFamily="Sylfaen, Palatino Linotype, Georgia, serif" fontSize="9" fill="var(--ink-sub)" letterSpacing="1.2">Γ · III</text>
      </svg>

      <div className="lib-stele-hatch" />
      <div className="lib-stele-notch" />
      <div className="lib-stele-bg" />
      <svg className="lib-stele-shrine-svg" viewBox="0 0 252 300" fill="none">
        <path d="M5 19 V5 H19 M8 15 V8 H15" stroke="var(--stele-rule)" strokeWidth="1" />
        <path d="M233 5 H247 V19 M237 8 H244 V15" stroke="var(--stele-rule)" strokeWidth="1" />
        <path d="M5 281 V295 H19 M8 285 V292 H15" stroke="var(--stele-rule)" strokeWidth="1" />
      </svg>
      <div className="lib-corridor-foot-bg" />

      <div className="lib-header-step-outer" />
      <div className="lib-header-step-mid" />
      <div className="lib-header-step-deep" />
      <div className="lib-header-hatch-tr" />
      <div className="lib-header-hatch-bl" />

      <svg className="lib-ward-relief-svg" viewBox="0 0 512 216" fill="none">
        <line x1="12" y1="108" x2="162" y2="108" stroke="var(--axis-ink)" strokeWidth="1.6" />
        <line x1="350" y1="108" x2="496" y2="108" stroke="var(--axis-ink)" strokeWidth="1.6" />
        <line x1="18" y1="103" x2="162" y2="103" stroke="var(--rule-mid)" strokeWidth="0.8" />
        <line x1="350" y1="103" x2="490" y2="103" stroke="var(--rule-mid)" strokeWidth="0.8" />
        <path d="M182 32 A96 96 0 0 0 182 184" stroke="var(--axis-ink)" strokeWidth="1.7" />
        <path d="M177 28 A102 102 0 0 0 177 188" stroke="var(--rule-mid)" strokeWidth="0.85" />
        <path d="M189 44 A82 82 0 0 0 189 172" stroke="var(--rule-mid)" strokeWidth="1" strokeDasharray="4 3" />
        <rect x="178.5" y="28.5" width="6" height="6" fill="var(--relief-plate-bg)" stroke="var(--axis-ink)" strokeWidth="1.1" />
        <rect x="178.5" y="181.5" width="6" height="6" fill="var(--relief-plate-bg)" stroke="var(--axis-ink)" strokeWidth="1.1" />
        <path d="M330 32 A96 96 0 0 1 330 184" stroke="var(--axis-ink)" strokeWidth="1.7" />
        <path d="M335 28 A102 102 0 0 1 335 188" stroke="var(--rule-mid)" strokeWidth="0.85" />
        <path d="M323 44 A82 82 0 0 1 323 172" stroke="var(--rule-mid)" strokeWidth="1" strokeDasharray="4 3" />
        <rect x="327.5" y="28.5" width="6" height="6" fill="var(--relief-plate-bg)" stroke="var(--axis-ink)" strokeWidth="1.1" />
        <rect x="327.5" y="181.5" width="6" height="6" fill="var(--relief-plate-bg)" stroke="var(--axis-ink)" strokeWidth="1.1" />
        <path d="M150 58 L156 62 M141 82 L149 84 M138 108 L148 108 M141 134 L149 132 M150 158 L156 154" stroke="var(--axis-ink)" strokeWidth="1.2" />
        <path d="M362 58 L356 62 M371 82 L363 84 M374 108 L364 108 M371 134 L363 132 M362 158 L356 154" stroke="var(--axis-ink)" strokeWidth="1.2" />
        <g stroke="var(--rule-mid)" strokeWidth="1">
          <line x1="24" y1="32" x2="128" y2="32" />
          <line x1="34" y1="45" x2="124" y2="45" />
          <line x1="44" y1="58" x2="120" y2="58" />
          <line x1="54" y1="71" x2="116" y2="71" />
          <line x1="64" y1="84" x2="112" y2="84" />
          <line x1="74" y1="96" x2="108" y2="96" />
          <line x1="74" y1="120" x2="108" y2="120" />
          <line x1="64" y1="132" x2="112" y2="132" />
          <line x1="54" y1="145" x2="116" y2="145" />
          <line x1="44" y1="158" x2="120" y2="158" />
          <line x1="34" y1="171" x2="124" y2="171" />
          <line x1="24" y1="184" x2="128" y2="184" />
          <line x1="384" y1="32" x2="488" y2="32" />
          <line x1="388" y1="45" x2="478" y2="45" />
          <line x1="392" y1="58" x2="468" y2="58" />
          <line x1="396" y1="71" x2="458" y2="71" />
          <line x1="400" y1="84" x2="448" y2="84" />
          <line x1="404" y1="96" x2="438" y2="96" />
          <line x1="404" y1="120" x2="438" y2="120" />
          <line x1="400" y1="132" x2="448" y2="132" />
          <line x1="396" y1="145" x2="458" y2="145" />
          <line x1="392" y1="158" x2="468" y2="158" />
          <line x1="388" y1="171" x2="478" y2="171" />
          <line x1="384" y1="184" x2="488" y2="184" />
        </g>
        <g fontFamily="Sylfaen, Palatino Linotype, Georgia, serif" fontSize="8.5" fill="var(--ink-sub)">
          <text x="20" y="35" textAnchor="end">XII</text>
          <text x="39" y="61" textAnchor="end">X</text>
          <text x="58" y="87" textAnchor="end">VIII</text>
          <text x="69" y="99" textAnchor="end">I</text>
          <text x="69" y="123" textAnchor="end">I</text>
          <text x="58" y="135" textAnchor="end">VIII</text>
          <text x="39" y="161" textAnchor="end">X</text>
          <text x="20" y="187" textAnchor="end">XII</text>
          <text x="492" y="35" textAnchor="start">XII</text>
          <text x="473" y="61" textAnchor="start">X</text>
          <text x="454" y="87" textAnchor="start">VIII</text>
          <text x="443" y="99" textAnchor="start">I</text>
          <text x="443" y="123" textAnchor="start">I</text>
          <text x="454" y="135" textAnchor="start">VIII</text>
          <text x="473" y="161" textAnchor="start">X</text>
          <text x="492" y="187" textAnchor="start">XII</text>
        </g>
        <rect x="172" y="24" width="168" height="168" fill="var(--relief-plate-bg)" stroke="var(--axis-ink)" strokeWidth="1.5" />
        <rect x="177" y="29" width="158" height="158" fill="var(--relief-plate-core)" stroke="var(--rule-mid)" strokeWidth="0.85" />
        <path d="M172 34 V24 H182 M330 24 H340 V34 M172 182 V192 H182 M330 192 H340 V182" stroke="var(--axis-ink)" strokeWidth="1.6" />
        <line x1="256" y1="18" x2="256" y2="198" stroke="var(--rule-mid)" strokeWidth="0.8" strokeDasharray="2.5 2.5" />
        <circle cx="256" cy="24" r="3.5" fill="var(--relief-plate-bg)" stroke="var(--axis-ink)" strokeWidth="1.1" />
        <circle cx="256" cy="192" r="3.5" fill="var(--relief-plate-bg)" stroke="var(--axis-ink)" strokeWidth="1.1" />
        <rect x="186" y="38" width="52" height="10" fill="var(--relief-yao-fill)" />
        <line x1="190" y1="43" x2="234" y2="43" stroke="var(--relief-yao-inner)" strokeWidth="1" />
        <rect x="274" y="38" width="52" height="10" fill="var(--relief-yao-fill)" />
        <line x1="278" y1="43" x2="322" y2="43" stroke="var(--relief-yao-inner)" strokeWidth="1" />
        <rect x="242" y="40" width="28" height="6" fill="none" stroke="var(--rule-mid)" strokeWidth="0.9" />
        <rect x="186" y="58" width="140" height="10" fill="var(--relief-yao-fill)" />
        <line x1="192" y1="63" x2="320" y2="63" stroke="var(--relief-yao-inner)" strokeWidth="1" />
        <rect x="186" y="83" width="38" height="10" fill="var(--relief-yao-fill)" />
        <line x1="190" y1="88" x2="220" y2="88" stroke="var(--relief-yao-inner)" strokeWidth="1" />
        <rect x="288" y="83" width="38" height="10" fill="var(--relief-yao-fill)" />
        <line x1="292" y1="88" x2="322" y2="88" stroke="var(--relief-yao-inner)" strokeWidth="1" />
        <rect x="227" y="75" width="58" height="26" fill="var(--relief-cartouche-bg)" stroke="var(--axis-ink)" strokeWidth="1.3" />
        <path d="M227 75 H224 M227 75 V72 M285 75 H288 M285 75 V72 M227 101 H224 M227 101 V104 M285 101 H288 M285 101 V104" stroke="var(--axis-ink)" strokeWidth="1" />
        <polygon points="235,88 238.2,84.8 241.4,88 238.2,91.2" fill="var(--cinnabar-pin)" />
        <text x="261" y="92" textAnchor="middle" fontFamily="Sylfaen, Palatino Linotype, Georgia, serif" fontSize="11.5" fontWeight="bold" fill="var(--relief-cartouche-ink)" letterSpacing="0.8">͵ΑΤΠΓ</text>
        <rect x="186" y="114" width="140" height="10" fill="var(--relief-yao-fill)" />
        <line x1="192" y1="119" x2="320" y2="119" stroke="var(--relief-yao-inner)" strokeWidth="1" />
        <rect x="186" y="136" width="140" height="10" fill="var(--relief-yao-fill)" />
        <line x1="192" y1="141" x2="320" y2="141" stroke="var(--relief-yao-inner)" strokeWidth="1" />
        <rect x="186" y="158" width="140" height="10" fill="var(--relief-yao-fill)" />
        <line x1="192" y1="163" x2="320" y2="163" stroke="var(--relief-yao-inner)" strokeWidth="1" />
        <line x1="186" y1="178" x2="326" y2="178" stroke="var(--rule-mid)" strokeWidth="0.9" />
      </svg>

      <div className="lib-tier2-bg" />
      <div className="lib-tier2-comb" />
      <div className="lib-tier3-bg" />
      <div className="lib-tier3-pocket" />
      <div className="lib-tier3-hatch" />
      <div className="lib-folio1-highlight" />
      <div className="lib-right-rail-bg" />
      <div className="lib-right-rail-ticks" />
      <div className="lib-right-rail-foot" />

      <div className="lib-meridian-axis" />
      <div className="lib-horizon-axis" />
      <div className="lib-sub-meridian" />

      <span className="rivet lib-rivet-h1" />
      <span className="rivet lib-rivet-h2" />
      <span className="rivet lib-rivet-s1" />
      <span className="rivet rivet-pin lib-rivet-pin" />
      <span className="rivet lib-rivet-t2l" />
      <span className="rivet lib-rivet-t2r" />
      <span className="rivet lib-rivet-t3l" />
      <span className="rivet lib-rivet-t3r" />
      <span className="rivet lib-rivet-foot" />

      <span className="caliper-clamp lib-clamp-l" />
      <span className="caliper-clamp lib-clamp-r" />

      <div className="cross-tier-num tier-1">Ⅰ</div>
      <div className="cross-tier-bridge tier-1" />
      <div className="cross-tier-num tier-2">Ⅱ</div>
      <div className="cross-tier-bridge tier-2" />
      <div className="cross-tier-num tier-3">Ⅲ</div>
      <div className="cross-tier-bridge tier-3" />
    </div>

    <header className="lib-stele-slab" aria-label="路标台手札库主碑">
      <div className="stele-masthead">
        <span className="stele-brand">路标台</span>
        <button
          type="button"
          className="stele-ward-badge"
          onClick={() => triggerWardGate?.()}
          aria-label="展开路标台启动扉页"
          title="查看路标台扉页"
        >͵ΑΤΠΓ</button>
      </div>

      <nav className="stele-nav" aria-label="手札库全局导航">
        <button type="button" className="stele-nav-item is-active" aria-current="page">
          <span className="nav-idx">00</span>
          <span className="stele-pin-diamond" aria-hidden="true" />
          <span>手札库</span>
        </button>
        <button type="button" className="stele-nav-item" onClick={() => shellBridge?.onGoJournal?.()}>
          <span className="nav-idx">01</span><span>当前手札</span>
        </button>
        <button type="button" className={`stele-nav-item${shellBridge?.activeModal === 'reference' ? ' is-active' : ''}`} onClick={() => shellBridge?.onOpenReference?.()}>
          <span className="nav-idx">02</span><span>查阅</span>
        </button>
        <button type="button" className={`stele-nav-item${shellBridge?.activeModal === 'tools' ? ' is-active' : ''}`} onClick={() => shellBridge?.onOpenPendingTools?.()}>
          <span className="nav-idx">03</span>
          <span>待处理{shellBridge?.hasPendingTools && <span className="stele-pin-dot" aria-hidden="true" />}</span>
        </button>
        <button type="button" className={`stele-nav-item${shellBridge?.activeModal === 'creation' ? ' is-active' : ''}`} onClick={() => shellBridge?.onOpenCreation?.()}>
          <span className="nav-idx">04</span><span>创作</span>
        </button>
        <button type="button" className="stele-nav-item" onClick={() => shellBridge?.onGoSillyTavern?.()}>
          <span className="nav-idx">05</span><span>小剧场</span>
        </button>
      </nav>

      <div className="stele-portal-meta">
        <div className="stele-portal-line1">手札库 · {savedGames.length} 册在案</div>
        <div className="stele-portal-line2">从模组或旧书签进入</div>
      </div>
    </header>

    <footer className="lib-engine-footer" aria-label="引擎状态栏">
      <div className="lib-engine-status" role="status">
        <span className="lib-engine-dot" aria-hidden="true" />
        <span>{engineLine}</span>
      </div>
      <div className="lib-engine-actions">
        <span className="lib-engine-port">{state.endpoint?.port ? `LOCAL :${state.endpoint.port}` : 'LOCAL'}</span>
        <button type="button" className="lib-engine-help" onClick={() => shellBridge?.onOpenInfo?.()}>帮助与日志</button>
      </div>
    </footer>

    <aside className="lib-edge-tools" aria-label="全局右侧工具轨">
      <div className="lib-edge-top-group">
        <button type="button" className={`lib-edge-tool-v${shellBridge?.companionOpen ? ' is-active' : ''}`} aria-label="打开同伴的回应" onClick={() => shellBridge?.onOpenCompanion?.()}>同伴的回应</button>
        <button type="button" className="lib-edge-tool-v" aria-label="打开设置" onClick={() => onOpenSettings?.()}>设置</button>
        <button type="button" className="lib-edge-polarity" aria-label="切换日夜极性色温" onClick={() => shellBridge?.onTogglePolarity?.()}>
          <span className="polarity-glyph" aria-hidden="true" />
          <span>日/夜</span>
        </button>
      </div>
      <div className="lib-edge-colophon-v" aria-hidden="true">͵ΑΤΠΓ</div>
    </aside>

    <section className="lib-portal-head" aria-label="门户卷首">
      <div>
        <div className="lib-eyebrow-top eyebrow">A JOURNAL OF THE UNFOLDING</div>
        <h1 className="lib-h1">从这一页开始</h1>
        <p className="lib-lead subtitle">新开一段旅程，或回到留下的书签。故事与检定会留在这一局的手札里。</p>
      </div>
      <EngineNotice state={state} compact />
      <div className="lib-location-witness location-strip">
        <span>当前选定模组 ｜</span>
        <strong>{witnessModuleTitle}</strong>
        <span className="weather">· 一页空白，等你落笔。</span>
      </div>
    </section>

    <div className="lib-left-wing" role="region" aria-label="新开旅程与角色整备">
      <section className="tier-sec-1 new-game-panel" aria-label="开启新的冒险">
        <div>
          <div className="tier-eyebrow eyebrow"><span className="gk">͵Α</span> · A NEW JOURNEY</div>
          <h2 className="tier-h2">开启新的冒险</h2>
          <p className="tier-desc">从模组的起点进入。故事与检定会留在这一局的手札里。</p>

          <div className="module-caliper-bar">
            <label className="caliper-select-field field">
              <span className="caliper-k">冒险模组 ｜</span>
              <span className="caliper-pin" aria-hidden="true" />
              <select className="caliper-select" aria-label="冒险模组" value={activeModuleId} disabled={!ready} onChange={event => { setSelectedModuleId(event.target.value); setFixture(''); setClock(''); }}>
                {availableModules.length > 0
                  ? availableModules.map(row => <option key={row.id} value={row.id}>{moduleName(row.id, moduleDisplayName(row))}</option>)
                  : <option value={activeModuleId}>{moduleName(activeModuleId, moduleDisplayName(defaultModule))}</option>}
              </select>
              <span className="caliper-caret" aria-hidden="true">▾</span>
            </label>
            <button type="button" className="button linear-bolt-btn lib-import-btn" onClick={() => setImportOpen(true)} disabled={!ready || state.loading || state.sidebarImporting}>导入新模组（PDF / 文本）</button>
          </div>

          {state.createOptionsStatus === 'error' && <p className="notice lib-inline-notice" role="alert">临时规则样本暂未读到。
            <button type="button" className="button small" disabled={!ready} onClick={() => void client.loadCreateOptions(activeModuleId)}>重新查看样本</button></p>}
          {fixtures.length > 0 && <details className="sample-disclosure notice" aria-label="临时规则样本新手札">
            <summary>▸ 创建临时规则样本</summary>
            <div className="sample-disclosure-body">
              <p>另开一份新手札，使用样本声明的起点与实物检查规则。</p>
              <label className="field">样本 <select aria-label="临时规则样本" value={selectedFixture ? fixture : ''} onChange={event => setFixture(event.target.value)}>
                <option value="">选择样本</option>{fixtures.map(row => <option key={row.fixture_id} value={row.fixture_id}>{row.label}</option>)}
              </select></label>
              {selectedFixture?.detail && <p className="muted">{selectedFixture.detail}</p>}
              <label className="field">起始时间声明 <select aria-label="样本起始时间声明" value={selectedClock ? clock : ''} onChange={event => setClock(event.target.value)}>
                <option value="">选择起始时间声明</option>{clocks.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
              </select></label>
              {selectedClock?.detail && <p className="muted">{selectedClock.detail}</p>}
              <button type="button" className="button linear-bolt-btn" disabled={!ready || !sampleReady || state.loading || state.submitting || Boolean(state.call) || state.sidebarImporting}
                onClick={() => client.createGame({ module_id: activeModuleId, authorFixtureId: fixture, clockDeclarationId: clock })}>创建这份临时样本</button>
            </div>
          </details>}
        </div>

        <div className="tier1-action-bar">
          <div className="tier1-datum-line" aria-hidden="true">
            <span className="tier1-datum-witness">ACT I · MODULE READY</span>
            <span className="tier1-datum-rule" />
          </div>
          <button type="button" className="button primary seal-primary" onClick={() => client.createGame({ module_id: activeModuleId })} disabled={!ready || state.loading || state.submitting || Boolean(state.call) || state.sidebarImporting}>{state.loading ? '正在打开…' : '新游戏'}</button>
        </div>
      </section>


      <section className="tier-sec-3 new-game-panel character-entry" aria-label="角色与队伍">
        <div>
          <div className="tier-eyebrow eyebrow"><span className="gk">Π·LXXX</span> · CHARACTERS &amp; PARTY</div>
          <h2 className="tier-h2">角色与队伍</h2>
          <p className="tier-desc">建自定义角色、接入既有角色、编排多人/多同伴队伍；这里只做角色库与编队，不写游戏存档。</p>
        </div>
        <button type="button" className="button stone-bolt" onClick={() => onOpenCharacters?.()} disabled={!ready}>打开角色库</button>
      </section>
    </div>

    <section className="lib-right-wing" aria-label="继续一段旅程">
      <header className="ledger-topbar library-heading">
        <div className="ledger-title-group">
          <h2 className="ledger-h2">继续一段旅程</h2>
          <span className="ledger-count">SAVED FOLIOS · {savedCountLabel} 册在案</span>
        </div>
        <button type="button" className="text-button linear-bolt-btn lib-refresh-btn" disabled={state.loading} onClick={() => client.loadGames()}>刷新列表</button>
      </header>

      {savedGames.length === 0 ? (
        <div className="library-empty folio-zero-empty">
          <svg className="folio-zero-astrolabe" width="44" height="44" viewBox="0 0 44 44" fill="none" aria-hidden="true">
            <path d="M36 28 A16 16 0 1 1 36 16" stroke="var(--axis-ink)" strokeWidth="1.5" />
            <circle cx="22" cy="22" r="9" stroke="var(--rule-mid)" strokeWidth="1" strokeDasharray="3 2.5" />
            <polygon points="22,16 23.4,20.6 28,22 23.4,23.4 22,28 20.6,23.4 16,22 20.6,20.6" fill="var(--axis-ink)" />
          </svg>
          <p>还没有保存的手札。</p>
          <span className="folio-zero-sub">从左侧择定模组落墨开卷，每一拍记录将自动存留于此。</span>
        </div>
      ) : (
        <div className="game-list folio-ledger-list">
          {savedGames.map((game, idx) => {
            const canContinue = ready && !game.read_only && !game.error;
            return (
              <article
                className={`game-row folio-row${idx === 0 ? ' is-latest' : ''}${game.read_only ? ' is-archived' : ''}`}
                key={game.game_id}
              >
                <span className="folio-axis-tooth" aria-hidden="true" />
                <div className="folio-idx">#{String(idx + 1).padStart(2, '0')}</div>
                <div className="folio-main">
                  <div className="folio-title-line">
                    {idx === 0 && <span className="caliper-pin" aria-hidden="true" />}
                    <h3 className="folio-title">{moduleName(game.module_id, game.module_name || moduleDisplayName(state.modules?.find(row => row?.id === game.module_id)))}</h3>
                  </div>
                  <p className="game-id folio-id">{game.game_id}</p>
                  <p className="folio-meta">
                    {game.updated_at ? `上次记录 ${new Date(game.updated_at).toLocaleString('zh-CN')}` : '尚无记录时间'}
                    {game.last_seq != null ? ` · ${game.last_seq} 条记录` : ''}
                  </p>
                  {game.read_only && <p className="field-note folio-status-note">由更新的版本保存，只能回看</p>}
                  {game.locked && <p className="field-note folio-status-note">另一处正在使用这一局</p>}
                  {game.error && <p className="field-error">{game.error}</p>}
                </div>
                <div className="game-actions folio-actions">
                  {canContinue && (
                    <button
                      type="button"
                      className="button small stone-bolt-sm"
                      disabled={state.loading || state.submitting || Boolean(state.call) || state.sidebarImporting}
                      onClick={() => onOpen(game.game_id)}
                    >继续</button>
                  )}
                  {canContinue && <span className="folio-sep" aria-hidden="true">·</span>}
                  <button
                    type="button"
                    className="text-button folio-readonly-btn"
                    disabled={state.loading || state.sidebarImporting}
                    onClick={() => onOpen(game.game_id, true)}
                  >只读回看</button>
                </div>
              </article>
            );
          })}
        </div>
      )}

      <footer className="ledger-colophon" aria-label="账册尾记">
        <div className="colophon-left">
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
            <path d="M13.5 10.5 A6 6 0 1 1 13.5 5.5" stroke="var(--axis-ink)" strokeWidth="1.3" />
            <circle cx="8" cy="8" r="1.8" fill="var(--axis-ink)" />
          </svg>
          <span>A JOURNAL OF THE UNFOLDING</span>
        </div>
        <span className="colophon-right"><span className="gk">͵ΑΤΠΓ</span></span>
      </footer>
    </section>

    {importOpen && <Modal title="导入新模组" subtitle="将 PDF、Markdown 或 TXT 模组文档解析并安装到模组库。" onClose={() => setImportOpen(false)} wide>
      <ModuleImportPage state={state} client={client} host={host} notify={notify}
        onOpenSettings={onOpenSettings ? () => { setImportOpen(false); onOpenSettings(); } : undefined}
        onClose={() => setImportOpen(false)}
        onInstalled={moduleId => { if (moduleId) setSelectedModuleId(moduleId); }}
        onStarted={() => setImportOpen(false)} />
    </Modal>}
  </div>;
}

function Hero({ state, projection, combatActive = false, badge, onOpenDirector }) {
  const journey = useSyncExternalStore(journeyStore.subscribe, journeyStore.getSnapshot);
  const currentJourney = journey.scope?.game_id === state.game?.game_id && journey.scope?.branch_id === state.game?.branch_id ? journey.view : null;
  const sceneEvent = projection.effective.findLast(event => event.type === 'scene.entered');
  const presence = state.slice?.presence || state.game?.state_slice?.presence;
  const module = moduleForGame(state);
  const sceneId = currentJourney?.position?.scene_id || sceneEvent?.scene_id || state.game?.scene?.scene_id;
  const clock = combatActive ? state.game?.state_slice?.clock || currentJourney?.clock : currentJourney?.clock || state.game?.state_slice?.clock;
  return <header className="reading-heading" aria-label="当前章节与地点">
    <div><span className="reading-book">{module.name}</span><h1>{locationName(module.id, currentJourney?.position, sceneEvent?.payload, state.game?.scene, presence)}</h1></div>
    <div className="reading-status"><p>{clock?.label || (clock?.tracked ? `第 ${clock.day} 日 · ${clock.minute} 分` : '时间尚未记录')}<span> · {projection.narrations.length} 拍{state.readOnly ? ' · 只读回看' : ''}</span></p>
      {badge && <button type="button" className="director-reading-button" title={badge.hint} onClick={onOpenDirector}>导演 <DirectorStatus badge={badge} /></button>}
    </div>
    {sceneId && <span className="sr-only">场景 {sceneId}</span>}
  </header>;
}

function Materials({ materials = {}, state }) {
  const ids = materials.constraint_ids || [];
  const references = [
    ...(materials.brief_id ? [{ kind: '简报', id: materials.brief_id }] : []),
    ...(materials.symbol_import_ids || []).map(id => ({ kind: '符号带入记录', id })),
    ...(materials.direction_id ? [{ kind: '导演指导', id: materials.direction_id, revision: materials.direction_revision }] : []),
  ];
  return <div className="materials"><strong>用了哪些材料</strong>{ids.map(id => {
    const material = historicalMaterial(id, state);
    const text = constraintText(material);
    return <div className="material-reference" key={id}><span>本场材料{material?.kind === 'past_constraint' ? ' · 已成为往事' : ''}</span><p className="material-sentence">{text || (state.constraintsStatus === 'loading' ? '正在读取这一拍的材料…' : '这条材料暂未读到。')}</p><small className="material-id">{id}</small>{!material && !state.readOnly && <button className="text-button" onClick={() => client.refreshConstraints()}>刷新材料</button>}</div>;
  })}{references.length === 0 && ids.length === 0 ? <p>本拍没有附加简报、本场材料、符号带入记录或导演指导。</p> : references.map(reference => {
    const original = state.events.find(event => event.event_id === reference.id || event.payload?.brief_id === reference.id
      || event.payload?.direction?.direction_id === reference.id);
    return <div className="material-reference" key={`${reference.kind}-${reference.id}`}><span>{reference.kind} · <code>{reference.id}</code>{reference.revision != null ? ` · 指导 r${reference.revision}` : ''}</span>{original ? <details><summary>展开原记录</summary><pre>{JSON.stringify(original.payload, null, 2)}</pre></details> : <span className="muted">记录未在当前分支中</span>}</div>;
  })}</div>;
}

function LiveMaterials({ state, canWrite }) {
  const [clearing, setClearing] = useState(null);
  const [error, setError] = useState('');
  const clear = async id => {
    const epoch = client.epoch;
    setClearing(id); setError('');
    try { await client.expireConstraint(id); }
    catch (failure) { if (client.current(epoch)) setError(failure.message); }
    finally { setClearing(null); }
  };
  useEffect(() => { setError(''); setClearing(null); }, [state.game?.game_id, state.game?.branch_id]);
  if (state.readOnly) return null;
  return <>{state.constraints.map(material => <section className="material-band" key={material.constraint_id} aria-label="本场材料"><Icon name="spark" /><strong>本场材料</strong><p>{constraintText(material)}</p><button className="clear" disabled={!canWrite || clearing !== null} onClick={() => clear(material.constraint_id)}>{clearing === material.constraint_id ? '正在清走…' : '清走'}</button></section>)}{(error || state.constraintsError) && <p className="material-sync-error" role="alert">{error || '本场材料暂未同步。'}<button className="text-button" onClick={() => client.refreshConstraints()}>重新读取</button></p>}</>;
}

function BeatMenu({ event, number, onOpenTrace }) {
  const [open, setOpen] = useState(false), [position, setPosition] = useState({ left: 0, top: 0 });
  const toggle = useRef(null), menu = useRef(null);
  const close = (restore = true) => { setOpen(false); if (restore) toggle.current?.focus({ preventScroll: true }); };
  useEffect(() => {
    if (!open) return;
    menu.current?.querySelector('button')?.focus();
    const outside = pointer => { if (!menu.current?.contains(pointer.target) && !toggle.current?.contains(pointer.target)) close(false); };
    const escape = key => { if (key.key === 'Escape') { key.preventDefault(); key.stopPropagation(); close(); } };
    const scroll = scrollEvent => { if (!menu.current?.contains(scrollEvent.target)) close(false); };
    document.addEventListener('pointerdown', outside); document.addEventListener('keydown', escape, true); window.addEventListener('resize', scroll); document.addEventListener('scroll', scroll, true);
    return () => { document.removeEventListener('pointerdown', outside); document.removeEventListener('keydown', escape, true); window.removeEventListener('resize', scroll); document.removeEventListener('scroll', scroll, true); };
  }, [open]);
  const choose = section => { close(); onOpenTrace?.(event, number, section); };
  return <><button type="button" className="beat-more" ref={toggle} aria-label={`第 ${number} 拍更多操作`} aria-haspopup="menu" aria-expanded={open} onClick={() => {
    if (open) { close(); return; }
    const rect = toggle.current.getBoundingClientRect(); setPosition({ left: Math.max(12, Math.min(window.innerWidth - 238, rect.right - 224)), top: Math.max(12, Math.min(window.innerHeight - 160, rect.bottom + 6)) }); setOpen(true);
  }}><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="12" r="1.8" /><circle cx="12" cy="12" r="1.8" /><circle cx="19" cy="12" r="1.8" /></svg></button>
    {open && createPortal(<div ref={menu} role="menu" className="beat-more-menu" aria-label={`第 ${number} 拍来源`} style={position} onKeyDown={key => {
      const buttons = [...menu.current.querySelectorAll('button')], index = buttons.indexOf(document.activeElement);
      if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(key.key)) { key.preventDefault(); buttons[key.key === 'Home' ? 0 : key.key === 'End' ? buttons.length - 1 : (index + (key.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length]?.focus(); }
    }}><button type="button" role="menuitem" onClick={() => choose('prompt')}>实际提示词</button><button type="button" role="menuitem" onClick={() => choose('memory')}>记忆读取</button><button type="button" role="menuitem" onClick={() => choose('director')}>本拍导演安排</button><small>只读原记录 · 不调用模型</small></div>, document.body)}
  </>;
}

function Beat({ event, number, state, last, canWrite, onAsk, onOpenTrace, readGate = null, settlements = null }) {
  const p = event.payload;
  const [pinBusy, setPinBusy] = useState(false);
  const pin = async length => { setPinBusy(true); await client.submit({ kind: 'ui', register_pin: { occasion: null, length, lock: false } }); setPinBusy(false); };
  return <article className="beat" data-event-id={event.event_id} id={`narration-${event.event_id}`}>
    <div className="beat-heading"><div className="beat-label"><span>第 {String(number).padStart(2, '0')} 拍</span><span>·</span><span>{p.register?.occasion === 'dialogue' ? '对话' : p.register?.occasion === 'combat' ? '战斗' : '探索'}</span></div><BeatMenu event={event} number={number} onOpenTrace={onOpenTrace} /></div>
    <BeatPlayer event={event} />
    <BeatProse payload={p} event={event} settlements={settlements} />
    <SpeechCopyPanel payload={p} clipboard={host?.clipboard?.writeText} />
    {readGate}
    <div className="beat-footer"><details className="beat-details"><summary>这一拍 <span className="muted">· 材料与操作</span></summary><div className="detail-body"><strong>停在这里</strong><p>{stopReasons[p.stop?.reason] || p.stop?.reason || '等你的输入'}{p.stop?.detail ? `：${p.stop.detail}` : ''}</p>{p.stop?.slot?.summary && <p>{p.stop.slot.summary}</p>}<Materials materials={p.materials} state={state} />{p.register && <p className="register-note">本拍：{p.register.occasion} / {p.register.length} · {p.register.decided_by}{p.register.mood_hint ? ` · ${p.register.mood_hint}` : ''}</p>}{p.next_register && <p className="register-note">下一拍判断：{p.next_register.occasion} / {p.next_register.length}{p.next_register.mood ? ` · ${p.next_register.mood}` : ''}</p>}
      <button className="ask-small" onClick={() => onAsk(event)} disabled={state.sidebarImporting}><Icon name="chat" />按这段打开同伴的回应</button>
      {last && <div className="beat-length" aria-label="下一拍长度"><button disabled={!canWrite || pinBusy} onClick={() => pin('long')}>下一拍长一点</button><span>／</span><button disabled={!canWrite || pinBusy} onClick={() => pin('short')}>短一点</button></div>}
      {last && canWrite && <div className="regenerate-row"><button className="text-button" onClick={() => client.regenerate(event.event_id)}>重新生成这一拍</button></div>}
    </div></details></div>
  </article>;
}

function CheckCard({ event, resolution, canWrite }) {
  const p = event.payload;
  const result = resolution?.payload;
  const confirm = choice => client.submit({ kind: 'confirm', text: null, confirms: { proposal_id: p.proposal_id, choice } });
  return <section className="special check-card" aria-label={`${p.actor} ${p.key} 检定`}>
    <span className="tag">叙述提议 · 可选择</span><span className="seal">{p.dc}</span><h3>{p.actor} · {p.key}</h3><p>难度 {p.dc}{p.context ? ` · ${p.context}` : ''}</p>
    <ol className="conditions"><li><strong>结果未定：</strong>{p.justification?.uncertain}</li><li><strong>失败后果：</strong>{p.justification?.consequence}</li><li><strong>需要一试：</strong>{p.justification?.not_direct}</li></ol>
    {!resolution ? <div className="row"><button className="button primary" disabled={!canWrite} onClick={() => confirm('roll')}>掷</button><button className="button" disabled={!canWrite} onClick={() => confirm('pass')}>直接过</button></div>
      : resolution.type === 'check.resolved' ? <div className="check-result"><SettlementStrip settlements={[
        { event_id: resolution.event_id, ...parseSettlementEvent({ ...resolution, type: 'engine.check' }) },
      ]} /></div>
        : <p className="result">{resolution.type === 'check.waived' ? '已直接通过' : `提议已结束 · ${result.reason || ''}`}</p>}
  </section>;
}

function Journal({ state, projection, canWrite, canResolveClock, combatActive = false, actors = [], onAsk, badge, onOpenDirector, onOpenTrace, readGate = null, readGateEventId = null, onOpenPending, onOpenModels }) {
  const module = moduleForGame(state);
  const openingLocation = locationName(module.id, state.game?.scene, projection.effective.findLast(row => row.type === 'scene.entered')?.payload,
    state.slice?.presence || state.game?.state_slice?.presence);
  const beatNumbers = new Map(projection.narrations.map((event, index) => [event.event_id, index + 1]));
  const receipts = actionReceiptItems(projection.effective, state.call?.id);
  const receiptsBySource = new Map(receipts.map(item => [item.source.event_id, item]));
  const inputChoices = new Map(journeyInputItems(projection.effective, state.game).map(item => [item.body.input_event_id, item]));
  const preview = previewText(state.preview);
  const styleReplay = state.styleReplay?.game_id === state.game?.game_id && state.styleReplay?.branch_id === state.game?.branch_id
    ? state.styleReplay : null;
  const proposedChecks = new Set((projection.proposals || []).map(({ event }) => event.payload?.proposal_id).filter(Boolean));
  const entries = [];
  const beatSettlements = new Map();
  let pendingSettlements = [];
  for (const event of projection.effective) {
    const settlement = parseSettlementEvent(event);
    if (settlement) {
      if (!(event.type === 'engine.check' && proposedChecks.has(event.payload?.proposal_id))) {
        pendingSettlements.push({ event_id: event.event_id, beat_id: event.beat_id, ...settlement });
      }
      continue;
    }
    if (event.type === 'narration.rendered') {
      if (pendingSettlements.length) {
        beatSettlements.set(event.event_id, pendingSettlements);
        pendingSettlements = [];
      }
      entries.push(event);
      continue;
    }
    if (receiptsBySource.has(event.event_id) || ['player.action', 'check.proposed', 'scene.entered', 'scene.left', 'register.pinned'].includes(event.type)
) {
      entries.push(event);
    }
  }
  if (pendingSettlements.length) {
    entries.push({ event_id: pendingSettlements[0].event_id, beat_id: pendingSettlements[0].beat_id, settlements: pendingSettlements });
  }
  return <>
    <Hero state={state} projection={projection} combatActive={combatActive} badge={badge} onOpenDirector={onOpenDirector} />
    {state.readOnly && <div className="notice">只读回看 · 当前只展示已保存的记录。{state.readWarnings.map((warning, index) => <p key={index}>{getError(warning)}</p>)}</div>}
    {entries.map(event => {
      if (event.settlements) return <SettlementStrip key={event.event_id} settlements={event.settlements} />;
      if (receiptsBySource.has(event.event_id)) return <ActionReceipt key={event.event_id} item={receiptsBySource.get(event.event_id)}
        state={state} client={client} onOpenDirector={onOpenDirector} canContinue={canWrite} historical={event.event_id !== receipts.at(-1)?.source.event_id} />;
      if (event.type === 'player.action') return <React.Fragment key={event.event_id}><div className="user-entry"><small>你的落笔</small>{stripDndSys(eventSummary(event), { brackets: false })}</div>
        {inputChoices.has(event.event_id) && <JourneyInputCard item={inputChoices.get(event.event_id)} state={state} client={client} canWrite={canResolveClock} actors={actors} onOpenPending={onOpenPending} />}</React.Fragment>;
      if (event.type === 'narration.rendered') return <Beat key={event.event_id} event={event} number={beatNumbers.get(event.event_id)} state={state} last={event.event_id === projection.latestNarration?.event_id} canWrite={canWrite} onAsk={onAsk} onOpenTrace={onOpenTrace} readGate={event.event_id === readGateEventId ? readGate : null} settlements={beatSettlements.get(event.event_id)} />;
      if (event.type === 'check.proposed') { const proposal = projection.proposals.find(proposal => proposal.event.event_id === event.event_id); return <CheckCard key={event.event_id} event={event} resolution={proposal?.resolution} canWrite={canWrite} />; }
      if (['scene.entered', 'scene.left', 'register.pinned'].includes(event.type)) return <div className="event-note" key={event.event_id}><Icon name={event.type === 'register.pinned' ? 'feather' : 'map'} /><span>{eventSummary(event)}</span></div>;
      return null;
    })}
    {readGate && !projection.narrations.some(event => event.event_id === readGateEventId) && readGate}
    {styleReplay && <aside className="notice" role="status" aria-label="重新生成的文风来源说明">
      <strong>重新生成的文风来源</strong><p>{styleReplay.message}</p>
      <button type="button" className="text-button" onClick={() => client.dismissStyleReplay(styleReplay.request_id)}>收起说明</button>
    </aside>}
    {preview && <section className="preview-beat" aria-label="未落账预览"><div className="beat-label">正在展开 · 未落账预览</div><p>{preview}</p></section>}
    {projection.latestAwait?.payload.reason === 'his_big_decision' && <section className="special decision"><span className="tag">停在决定之前</span><h3>等你转述同伴的决定</h3><p>{projection.latestAwait.payload.slot?.summary || projection.latestAwait.payload.detail}</p><p>在「同伴的回应」中选择对象，录入已收到的原话，并选择是否带入本场。</p><button className="text-button" disabled={state.sidebarImporting} onClick={() => onAsk(projection.latestNarration)}>打开同伴的回应</button></section>}
    <OpeningGuide state={state} client={client} host={host} empty={projection.narrations.length === 0} actors={actors}
      moduleLabel={module.name} locationLabel={openingLocation}
      onOpenSettings={() => onOpenModels?.('beat')} onOpenDirector={onOpenDirector} />
    <div className="ambient-note"><Icon name="spark" />故事停在这里，下一步由你落笔。</div>
  </>;
}

function Timeline({ state }) {
  const moduleId = moduleForGame(state).id;
  const [filter, setFilter] = useState('all');
  const removed = useMemo(() => voidedIds(state.events), [state.events]);
  const groups = useMemo(() => {
    const map = new Map();
    for (const event of state.events) {
      if (filter !== 'all' && event.source !== filter) continue;
      const key = event.scene_id || 'outside';
      if (!map.has(key)) map.set(key, []);
      map.get(key).push(event);
    }
    return [...map.entries()];
  }, [state.events, filter]);
  return <><div className="page-heading"><div><div className="eyebrow">THE THREAD OF EVENTS</div><h1>时间线</h1><p>每一次落笔与回应，都留在这里。</p></div><span className="muted">{state.events.length} 条记录</span></div><div className="timeline-filters" aria-label="筛选记录来源">{[['all', '全部'], ...Object.entries(sources)].map(([key, label]) => <button key={key} className={`filter ${filter === key ? 'active' : ''}`} aria-pressed={filter === key} onClick={() => setFilter(key)}>{label}</button>)}</div>
    {groups.length === 0 && <EmptyPage title="这一页还没有记录"><p>开始一局冒险后，再到这里回看。</p></EmptyPage>}
    {groups.map(([scene, events]) => { const entered = state.events.find(event => event.type === 'scene.entered' && event.scene_id === scene); return <details className="timeline-group" key={scene} open><summary>{scene === 'outside' ? '场景之间' : locationName(moduleId, entered?.payload) + ` · ${scene}`} <small>{events.length} 条</small></summary>{events.map(event => <article className={`timeline-item ${removed.has(event.event_id) ? 'voided-event' : ''}`} key={event.event_id}>
      <div className="time">#{event.seq}<br /><small>{event.ts ? new Date(event.ts).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' }) : ''}</small></div><span className={`source ${event.source}`}>{sources[event.source] || event.source}</span><div><TimelineContent event={removed.has(event.event_id) ? { ...event, speech_voided: true } : event} />{removed.has(event.event_id) && <span className="void-label">已作废 · 留作回看</span>}<details><summary>查看记录{event.payload?.materials ? '与本拍材料' : ''}</summary>{event.payload?.materials && <Materials materials={event.payload.materials} state={state} />}<pre>{stripDndSys(JSON.stringify(event.payload, null, 2))}</pre><small className="muted">{event.type} · {event.event_id}</small></details></div>
    </article>)}</details>; })}
  </>;
}

function Composer({ state, projection, draft, setDraft, inputRef, onOpenDirector, onOpenEncounter, inputBlocked = false, inputBlockReason = '', locked = false, theaterCombat = false, companion = companionEmpty, actorId, actors = [], onControlActor = null, onNotify = null }) {
  const [tick, setTick] = useState(Date.now());
  const [tactic, setTactic] = useState('free_text');
  const [requestTarget, setRequestTarget] = useState('');
  const communicating = locked && Boolean(companion.companion);
  useEffect(() => { if (!state.call) return; const timer = setInterval(() => setTick(Date.now()), 1000); return () => clearInterval(timer); }, [state.call?.id]);
  const down = state.endpoint.status !== 'ready' || !state.connected;
  const elapsed = state.call ? Math.max(state.call.elapsed, tick - state.call.started) : 0;
  const stuck = Boolean(state.call && elapsed >= 60000);
  const failed = projection.failure;
  const openingCall = Boolean(state.call?.id && state.opening?.call_id === state.call.id);
  const openingFailure = Boolean(state.opening?.call_id && (failed?.call_id || failed?.payload?.call_id) === state.opening.call_id);
  const stoppedCall = !failed && state.lastCallStatus?.status === 'failed'
    && state.lastCallStatus.call_id === state.lastModelRequest?.call_id
    ? { payload: { request_id: state.lastModelRequest.request_id, detail: state.lastCallStatus.error?.detail,
                   delivery: { state: 'outcome_unknown' } } } : null;
  const modelFailure = openingFailure ? null : failed || stoppedCall;
  const originalRequest = typeof originalModelRequest === 'function' ? originalModelRequest(modelFailure, state.events) : null;
  const hasError = Boolean(state.error || modelFailure);
  const encounter = pendingEncounter(state, projection);
  const directorGate = state.directorPending && !state.call
    ? (state.directorPending.blocking
        ? (['director_running', 'waiting_probe'].includes(state.directorPending.phase) ? 'waiting' : 'review')
        : (state.directorPending.phase === 'probe_running' && state.directorPending.inputSaved ? 'waiting' : null))
    : null;
  const disabled = inputBlocked || Boolean(directorGate) || locked && !communicating || companion.busy || Boolean(companion.ticket) || ['awaiting_decision', 'decision_received'].includes(companion.companion?.phase) || down || state.loading || Boolean(state.call) || state.submitting || state.readOnly || Boolean(state.recovery) || state.sidebarImporting || Boolean(encounter);
  const title = directorGate === 'waiting' ? (state.directorPending?.phase === 'waiting_probe' ? '等待探针检查 · 输入已保存' : '导演审核中 · 演员等待本次结果')
    : directorGate === 'review' ? (state.directorPending?.phase === 'continuation_pending' ? '导演已答复 · 继续这一拍'
        : state.directorPending?.phase === 'current_beat_blocked' ? '当前拍等待导演 · 打开导演聊天'
        : '导演任务待处理 · 请打开导演聊天')
    : inputBlocked ? inputBlockReason || '原开战请求待确认 · 先查询原结果' : communicating ? '战斗中 · 这里仍可对他说话' : locked ? '战斗进行中 · 用上方战斗操作' : encounter ? '眼前遭遇待确认 · 查看后回答' : down ? '引擎已断开，正在重启' : state.loading ? '正在打开这一局' : state.sidebarImporting ? '正在带入侧栏材料' : stuck ? '卡住 · 这一拍等得有些久' : state.call ? '生成中 · 正在展开这一拍' : hasError ? '出错 · 这一拍尚未完成' : '等你的输入';
  const latest = projection.latestNarration?.payload;
  const suggestionsFor = actor => latest?.action_suggestions?.[actor.actor_id]
    || latest?.action_suggestions?.[actor.name] || latest?.action_suggestions?.[actor.name?.toLocaleLowerCase()] || [];
  const submit = async event => {
    event?.preventDefault();
    if (disabled || !draft.trim()) return;
    const text = draft.trim();
    const result = communicating ? await companionController.communicate(text, tactic, requestTarget,
      companion.companion?.clarification?.source_event_id || null) : await client.submit({ text, kind: 'act', ...(!theaterCombat && actorId ? { actor_id: actorId } : {}) });
    if (result) setDraft('');
  };
  return <form className="composer" onSubmit={submit} aria-label="行动输入">
    <div className={`statusbar ${down ? 'engine-down' : state.call ? 'generating' : hasError ? 'error' : ''}`} role="status" aria-live="polite"><span className="status-dot" /><strong>{title}</strong>{state.call && !openingCall && <button type="button" className="text-button" onClick={() => { runtimeCombat?.interruptAdvance?.(); void client.cancel(); }} disabled={down}>取消</button>}{openingCall && <span className="field-note">取消与恢复使用上方原开场入口</span>}{!down && state.lastAction && state.error?.scope === 'input' && !state.call && <button type="button" className="text-button" onClick={() => client.retrySubmission()} disabled={state.submitting}>重试提交</button>}<span className="status-note">{locked ? '战斗资源与回执都在上方' : state.call ? `${Math.floor(Math.max(0, elapsed) / 1000)} 秒` : '停在需要你决定的地方'}</span></div>
    {!state.call && (state.error || failed && !openingFailure) && <p className="composer-error" role="alert">{state.error?.message || failed.payload.detail}</p>}
    {!locked && !state.call && modelFailure && <ModelResultNotice scope={state.game} requestId={originalRequest}
      delivery={modelFailure.payload?.delivery} disabled={down || state.submitting || state.readOnly}
      onQuery={id => client.lookupRequest(id)} onRecover={id => client.recoverModelRequest(id)}
      onNew={failed?.event_id ? () => client.regenerate(failed.event_id, { confirmUnknown: true }) : null} />}
    {state.narratorPending && <p className="narrator-pending">叙述服务待接 · 输入已留下，等你继续落笔。</p>}
    {state.directorPending?.phase === 'waiting_next_input' && <p className="narrator-pending" role="status">导演请求已保存 · 待下轮输入复核；你现在可以继续落笔。</p>}
    {state.directorPending?.phase === 'probe_running' && !state.directorPending?.inputSaved && <p className="field-note">探针正在检查上一拍正式正文；下一句仍可输入。</p>}
    {directorGate && <button type="button" className="text-button" onClick={onOpenDirector}>打开导演聊天</button>}
    {encounter && <button type="button" className="button small" onClick={onOpenEncounter}>查看并回答眼前遭遇</button>}
    <BranchChoices state={state} projection={projection} client={client} setDraft={setDraft} disabled={disabled} />
    {communicating && <div className="row wrap"><label>这句话的意思 <select aria-label="战术请求类型" disabled={disabled} value={tactic} onChange={event => setTactic(event.target.value)}><option value="free_text">自由沟通</option><option value="preserve_life">请他留活口</option><option value="withdraw">准备撤离</option></select></label>
      {tactic === 'preserve_life' && <label>明确指向 <select aria-label="请求的对象" value={requestTarget} disabled={disabled} onChange={event => setRequestTarget(event.target.value)}><option value="">还需要说明对象</option>{(companion.companion.known_targets || []).map(row => <option key={row.entity_id} value={row.entity_id}>{row.name}</option>)}</select></label>}
      <span className="muted">他会回应原请求；这里的文字不会直接替他执行动作。</span></div>}
    <div className="input-frame"><textarea ref={inputRef} aria-label="写下你的行动或对白" placeholder={locked ? communicating ? '写下你的对白……' : '战斗进行中，使用上方战斗操作' : encounter ? '先回答弹窗' : theaterCombat ? '写下这一回合的行动……' : '写下你的行动或对白……'} value={draft} disabled={disabled} onChange={event => setDraft(event.target.value)} onKeyDown={event => { if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !event.nativeEvent?.isComposing && !event.isComposing) { event.preventDefault(); submit(); } }} /><button type="submit" className="send" disabled={disabled || !draft.trim()} aria-label="送出行动"><Icon name="send" /></button></div>
    <div className="composer-tools"><span className="hint">Ctrl + Enter 送出</span></div>
    {typeof WorldOracleBar === 'function' && state.game && !state.readOnly && <WorldOracleBar client={client} gameKey={`${state.game.game_id}:${state.game.branch_id}:${client.epoch}`} disabled={down || state.loading || state.readOnly} notify={onNotify} />}
    {actors.some(actor => suggestionsFor(actor).length) && <details className="suggestion-wrap"><summary>此刻的行动建议</summary><div className="suggestion-grid">{actors.filter(actor => suggestionsFor(actor).length).map(actor => {
      const controllable = actor.can_control === true;
      return <section key={actor.actor_id}><SuggestionHeading person={actor.name}>{controllable ? actor.name : `${actor.name} · 同伴动向（点击示意配合）`}</SuggestionHeading>{suggestionsFor(actor).map((suggestion, index) => <button type="button" className="suggestion" key={index} disabled={disabled} onClick={() => {
        if (controllable) {
          if (actor.actor_id && actor.actor_id !== actorId) onControlActor?.(actor.actor_id);
          setDraft(old => !old.trim() || old.trim() === suggestion.text.trim() ? suggestion.text : `${old.trim()}；${suggestion.text}`);
        } else {
          setDraft(old => old.trim() ? `${old.trim()}（并示意 ${actor.name}：${suggestion.text}）` : `我向 ${actor.name} 示意配合——让他${suggestion.text}，同时我`);
        }
        inputRef.current?.focus();
      }}><span>{suggestion.text}</span><span className={`suggestion-source ${suggestion.source?.kind}`} title={suggestion.source?.ref || ''}>{suggestionSources[suggestion.source?.kind] || suggestion.source?.kind}</span></button>)}</section>;
    })}</div></details>}
  </form>;
}

function Info({ state, onClose, notify }) {
  const [info, setInfo] = useState(null);
  useEffect(() => { let active = true; host?.app.info().then(value => { if (active) setInfo(value); }); client.refreshHealth().catch(() => {}); return () => { active = false; }; }, []);
  const appVersion = info?.appVersion || info?.version || info?.app_version;
  const engineVersion = state.endpoint.health?.engine_version || info?.engineVersion;
  const versionMismatch = Boolean(appVersion && engineVersion && appVersion !== engineVersion);
  const diagnostic = async () => { try { const result = await host.app.exportDiagnostics(); if (!result?.cancelled) notify(result?.ok === false ? '诊断暂未导出' : '诊断已导出'); } catch { notify('诊断暂未导出'); } };
  return <Modal title="帮助与日志" subtitle="路标台 · 本机桌面应用" onClose={onClose}><dl className="info-list"><dt>应用版本</dt><dd>{appVersion || '正在读取'}</dd><dt>引擎版本</dt><dd className={versionMismatch ? 'version-warning' : ''}>{engineVersion || '尚未就绪'}</dd><dt>接口契约</dt><dd>{state.endpoint.health?.api_contract || '—'}</dd><dt>事件契约</dt><dd>{state.endpoint.health?.event_contract || '—'}</dd><dt>叙述契约</dt><dd>{state.endpoint.health?.narrator_contract || '—'}</dd><NarratorStatus state={state} /><dt>当前局</dt><dd>{state.game?.game_id || '尚未打开'}</dd><dt>分支与记录</dt><dd>{state.game?.branch_id || '—'} · #{state.cursor}</dd></dl><div className="dialog-actions wrap"><button className="button" onClick={() => host.app.openLogs()}>打开日志</button><button className="button" onClick={diagnostic}>导出诊断</button><button className="button primary" onClick={onClose}>回到手札</button></div></Modal>;
}

function Recovery({ recovery, state }) {
  const latest = [...recovery.snapshots].sort((a, b) => (b.seq || 0) - (a.seq || 0))[0];
  return <section className="special recovery-panel" role="alert"><span className="tag">需要恢复</span><h3>这一局的记录需要对账</h3><p>{recovery.message}</p>{latest && <p>最近快照：{latest.snapshot_id} · {latest.label || ''}</p>}<div className="row wrap">{latest && <button className="button primary" disabled={state.loading || state.sidebarImporting} onClick={() => client.restore(latest.snapshot_id)}>从最近快照开分支</button>}<button className="button" onClick={() => client.openReadOnly(recovery.gameId)} disabled={state.loading || state.sidebarImporting}>只读回看</button></div></section>;
}

function ReferencePanel({ state, page, onSelect, onClose, onEncounter, actionsBlocked, onInventory, onParty }) {
  return <Modal title="查阅" subtitle="按需查看，关闭后继续阅读原来的位置。" onClose={onClose} wide>
    <nav className="panel-tabs" aria-label="查阅内容">{[['exploration', '地图与探索'], ['inventory', '完整背包'], ['party', '角色'], ['quests', '任务'], ['timeline', '时间线']].map(([key, label]) => <button type="button" key={key} aria-pressed={page === key} disabled={['inventory', 'party'].includes(key) && (!state.game || !worldController)} onClick={() => key === 'inventory' ? onInventory() : key === 'party' ? onParty() : onSelect(key)}>{label}</button>)}</nav>
    <div className="auxiliary-content">
      {!state.game ? <p>先打开一份手札，再查阅这一局的记录。</p> : page === 'timeline' ? <Timeline state={state} /> : <>
        {['inventory', 'party'].includes(page) ? <div className="row wrap"><button type="button" className="button" onClick={onInventory}>打开完整背包</button><button type="button" className="button" onClick={onParty}>查看角色</button></div>
          : playController && <OrdinaryPlay controller={playController} page={page} onEncounter={onEncounter} actionsBlocked={actionsBlocked} />}
        {page === 'exploration' && journeyController && <JourneyPage controller={journeyController} />}
      </>}
    </div>
    <div className="dialog-actions"><button type="button" className="button primary" onClick={onClose}>关闭查阅，回到手札</button></div>
  </Modal>;
}

function ToolsPanel({ state, task, onSelect, onClose, combatActive, pendingTools, actionsBlocked = false }) {
  const editable = Boolean(state.game && !state.readOnly && !state.recovery && !state.openFailure);
  return <Modal title="待处理" subtitle="按原请求编号查询或继续，已有规则结果不会重新结算。" onClose={onClose} wide>
    {!editable && <p className="notice">{state.readOnly ? '这份手札当前只读，可在查阅中回看记录。' : '先打开一份可继续的手札，再使用行动工具。'}</p>}
    {!task ? <div className="task-directory" aria-label="选择工具任务">
      {pendingTools.map(row => <button type="button" key={row.task} onClick={() => onSelect(row.task)}><strong>{row.label}</strong><span>查回原请求，按已有结果继续。</span></button>)}
      {!pendingTools.length && <p>当前没有待处理请求。技能与物品从底部快捷栏打开，完整背包与角色也可从查阅进入。</p>}
      {combatActive && <p className="field-note">当前战斗的合法操作、阅读确认与反应窗口保留在手札的战斗视图中。</p>}
      {actionsBlocked && <p className="field-note">原开战请求仍待确认，请先查询原结果；查询入口保留。</p>}
    </div> : <>
      <div className="auxiliary-heading"><button type="button" className="text-button" onClick={() => onSelect('')}>← 返回待处理目录</button><span>{pendingTools.find(row => row.task === task)?.label || '原请求'}</span></div>
      {!editable ? null : task === 'journey' && journeyController ? <JourneyPage controller={journeyController} />
        : task === 'world-request' && worldController ? <WorldPage controller={worldController} task="pending"
          onReselect={() => { onClose(); requestAnimationFrame(() => document.querySelector('[aria-label="战斗动作"]')?.scrollIntoView({ block: 'center' })); }} />
        : task === 'play-request' && playController ? <OrdinaryPlay controller={playController} />
        : task === 'combat-request' && runtimeBegin ? <RuntimeBeginPage controller={runtimeBegin} recoveryOnly /> : <p>原请求已处理，返回目录可选择下一件事。</p>}
    </>}
    <p className="field-note">旅行、等待、休息和场景行动直接写入正文；能力与物品可以在核对目标后确认使用。</p>
    <div className="dialog-actions"><button type="button" className="button" onClick={onClose}>关闭待处理，回到手札</button></div>
  </Modal>;
}

function CreationPanel({ state, page, onSelect, onClose, onOpenModels, onOpenDirector, onOpenMemory, onManageMemory, canWrite, notify }) {
  const leaveGate = useMemo(() => createModalLeaveGate(), []);
  const [styleDirty, setStyleDirty] = useState(false);
  const promptRequests = useMemo(() => (state.events || []).filter(event => event.type === 'model.call_recorded' && event.payload?.model_attempt_id)
    .map(event => ({ attempt_id: event.payload.model_attempt_id, purpose: event.payload.purpose, call_id: event.call_id || event.payload.call_id,
      event_id: event.event_id, seq: event.seq, created_at: event.created_at })), [state.events]);
  const registerCloseGuard = useCallbackSafe(guard => leaveGate.register(guard), [leaveGate]);
  const leave = useCallbackSafe(action => leaveGate.leave(action).catch(() => { notify?.('关闭状态尚未确认，编辑器与草稿保持打开。'); return false; }), [leaveGate, notify]);
  const beforeClose = useCallbackSafe(() => leave(() => {}), [leave]);
  return <Modal title="创作" subtitle="文风、记忆和导演资料。" onClose={onClose} beforeClose={beforeClose} wide className={page === 'style' ? 'style-preset-dialog' : ''}>
    <nav className="panel-tabs" aria-label="创作内容">{[['style', '提示词工具箱'], ['materials', '资料与记忆'], ['director', '导演资料']].map(([key, label]) => <button type="button" key={key} aria-pressed={page === key} onClick={() => { if (key !== page) void leave(() => { setStyleDirty(false); onSelect(key); }); }}>{label}</button>)}</nav>
    <div className="auxiliary-content">
      {page === 'style' && <StyleSettings client={client} state={state} requestOptions={promptRequests} notify={notify} disabled={state.endpoint.status !== 'ready' || state.sidebarImporting || state.readOnly}
        onDirtyChange={setStyleDirty} registerCloseGuard={registerCloseGuard} />}
      {page === 'materials' && <>
        <h3>资料与记忆</h3><p>查看本局记忆、核对历史原件，或管理人物知道什么。</p>
        <div className="row wrap"><button type="button" className="button" onClick={onOpenMemory}>本局记忆与修复</button>{memoryManagementController && <button type="button" className="button" onClick={onManageMemory}>历史资料、事实与人物知情</button>}</div>
        <p className="field-note">作者查阅原件与人物知情分别保存；查看资料不会自动把内容写进故事。</p>
        <h3>本场已带入的材料</h3><LiveMaterials state={state} canWrite={canWrite} />
        {!state.constraints.length && <p className="muted">当前没有额外带入的本场材料。</p>}
      </>}
      {page === 'director' && <DirectorWork state={state} client={client} embedded onOpenSettings={() => onOpenModels('director-settings')} onOpenDiscussion={() => void leave(onOpenDirector)} />}
    </div>
    <div className="dialog-actions">{styleDirty && <span className="field-note">有提示词草稿或待确认操作</span>}<button type="button" className="button" onClick={() => void leave(onClose)}>关闭创作，回到手札</button></div>
  </Modal>;
}

function JournalMeridianShell({ shellBridge, onOpenSettings, state }) {
  if (!shellBridge) return null;
  const activeModal = shellBridge.activeModal;
  const polarityLabel = shellBridge.skinPolarity === 'nocturne' ? '夜' : '昼';
  return <>
    <aside className="journal-meridian-stele" aria-label="子午碑廊导航">
      <div className="jm-obsidian-head">
        <div className="jm-brand-row">
          <button type="button" className="jm-brand-btn" disabled={shellBridge.sidebarImporting} onClick={shellBridge.onGoLibrary} title="返回手札库">
            <span className="jm-brand-zh">路标台</span>
            <span className="jm-brand-sigil">͵ΑΤΠΓ</span>
          </button>
          <button type="button" className="jm-back-link" disabled={shellBridge.sidebarImporting} onClick={shellBridge.onGoLibrary}>◂ 回手札库</button>
        </div>
        <nav className="jm-nav-list" aria-label="工作台五部总目">
          <button type="button" className={`jm-nav-item ${!activeModal ? 'is-active' : ''}`} onClick={shellBridge.onGoJournal}>
            <span><em className="jm-idx">01</em><i className="jm-pin">◆</i>当前手札</span>
            <small>{state?.readOnly ? '只读' : '在卷'}</small>
          </button>
          <button type="button" className={`jm-nav-item ${activeModal === 'reference' ? 'is-active' : ''}`} onClick={shellBridge.onOpenReference}>
            <span><em className="jm-idx">02</em>查阅</span>
            <small>地图/任务</small>
          </button>
          <button type="button" className={`jm-nav-item ${activeModal === 'tools' ? 'is-active' : ''}`} onClick={shellBridge.onOpenPendingTools}>
            <span><em className="jm-idx">03</em>待处理</span>
            <small>{shellBridge.hasPendingTools ? '● 待办' : '—'}</small>
          </button>
          <button type="button" className={`jm-nav-item ${activeModal === 'creation' ? 'is-active' : ''}`} onClick={shellBridge.onOpenCreation}>
            <span><em className="jm-idx">04</em>创作</span>
            <small>工具箱</small>
          </button>
          <button type="button" className="jm-nav-item" onClick={shellBridge.onGoSillyTavern}>
            <span><em className="jm-idx">05</em>小剧场</span>
            <small>双桌</small>
          </button>
        </nav>
        <div className="jm-module-foot">
          <span>{state?.game?.title || state?.game?.module_id || '当前冒险卷宗'}</span>
          <span>#{state?.cursor ?? 0}</span>
        </div>
      </div>
      <div className="jm-meridian-lower">
        <div className="jm-astrolabe-ornament" aria-hidden="true">
          <svg className="jm-astrolabe-svg" viewBox="0 0 64 64">
            <circle cx="32" cy="32" r="27" fill="none" stroke="currentColor" strokeWidth="1.2" strokeDasharray="118 24" transform="rotate(-25 32 32)" />
            <circle cx="32" cy="32" r="19" fill="none" stroke="currentColor" strokeWidth="0.8" strokeDasharray="3 4" />
            <line x1="32" y1="3" x2="32" y2="11" stroke="currentColor" strokeWidth="1.2" />
            <line x1="32" y1="53" x2="32" y2="61" stroke="currentColor" strokeWidth="1.2" />
            <line x1="3" y1="32" x2="11" y2="32" stroke="currentColor" strokeWidth="1.2" />
            <line x1="32" y1="32" x2="47" y2="19" stroke="currentColor" strokeWidth="1.3" />
            <polygon points="32,28 36,32 32,36 28,32" fill="currentColor" />
          </svg>
          <div className="jm-astrolabe-codes">
            <span>T · CCC · 300</span>
            <span>B · LXXX · 80</span>
            <strong className="jm-cartouche">͵ΑΤΠΓ · 1383</strong>
          </div>
        </div>
        <div className="jm-engine-foot">
          <span className="jm-engine-label" title={shellBridge.engineFooterText || ''}>{shellBridge.endpointLabel || '本地引擎'}</span>
          <button type="button" className="jm-help-link" onClick={shellBridge.onOpenInfo}>帮助与日志</button>
        </div>
      </div>
    </aside>
    <div className="journal-marginalia-guide" aria-hidden="true" />
    <aside className="journal-right-spine" aria-label="手札右缘工具脊">
      <button type="button" className={`jm-spine-bolt ${shellBridge.companionOpen ? 'is-open' : ''}`} onClick={shellBridge.onOpenCompanion} aria-expanded={shellBridge.companionOpen}>
        同伴的回应
      </button>
      <div className="jm-spine-bottom">
        <button type="button" className="jm-spine-link" onClick={onOpenSettings}>设 置</button>
        <button type="button" className="jm-polarity-stamp" onClick={shellBridge.onTogglePolarity} title="切换日夜色温">{polarityLabel}</button>
      </div>
    </aside>
  </>;
}

function App() {
  const state = useSyncExternalStore(client.subscribe, client.getSnapshot);
  const runtime = useSyncExternalStore(runtimeStore.subscribe, runtimeStore.getSnapshot);
  const companion = useSyncExternalStore(companionStore.subscribe, companionStore.getSnapshot);
  const play = useSyncExternalStore((playController || runtimeFallback).subscribe, (playController || runtimeFallback).getSnapshot);
  const journey = useSyncExternalStore(journeyStore.subscribe, journeyStore.getSnapshot);
  const world = useSyncExternalStore((worldController || runtimeFallback).subscribe, (worldController || runtimeFallback).getSnapshot);
  const uiPrefs = useUIPrefsSafe();
  const actors = worldActorsSafe(world.rawView);
  const layoutEditing = actorLayoutSafe(uiPrefs, world.scope, world.controlledActorId)?.editing === true;
  const beginning = useSyncExternalStore((runtimeBegin || runtimeFallback).subscribe, (runtimeBegin || runtimeFallback).getSnapshot);
  const projection = useMemo(() => ({ effective: [], narrations: [], ...deriveSession(state.events) }), [state.events]);
  const journeyInputPending = journeyItemsSafe(projection.effective, state.game).some(item => !['committed', 'cancelled', 'context_changed'].includes(item.phase));
  const [view, setView] = useState('library');
  const [modal, setModal] = useState(null);
  const [extensionCatalog, setExtensionCatalog] = useState(null);
  const pageViews = (extensionCatalog?.extensions || []).flatMap(item => item.current.views || []).filter(item => item.slot === 'page');
  const extensionViewKey = item => 'extension/' + item.extension_id + '/' + item.id;
  const extensionView = pageViews.find(item => extensionViewKey(item) === view);
  const isExtensionPage = view.startsWith('extension/');
  const hideSideOnPage = isExtensionPage;
  const [directorChatRequest, setDirectorChatRequest] = useState(0), [directorChatExpanded, setDirectorChatExpanded] = useState(false);
  const [requestedWorkView, setRequestedWorkView] = useState('director'), [workTab, setWorkTab] = useState('operation');
  const [workbarExpanded, setWorkbarExpanded] = useState(null), [directorFloating, setDirectorFloating] = useState(false), [narrowPane, setNarrowPane] = useState('story');
  const [workWidth, setWorkWidth] = useState(Number.isFinite(uiPrefs.journalWorkWidth) ? Math.max(300, Math.min(640, uiPrefs.journalWorkWidth)) : 400);
  const [traceSelection, setTraceSelection] = useState(null), [traceSection, setTraceSection] = useState('prompt'), [traceOpen, setTraceOpen] = useState(false);
  const [sideVisible, setSideVisible] = useState(false);
  const [sideWidth, setSideWidth] = useState(window.innerWidth > 1150 ? 362 : 320);
  const [sideAsk, setSideAsk] = useState(null);
  const [referencePage, setReferencePage] = useState('exploration');
  const [toolTask, setToolTask] = useState('');
  const [abilityExpanded, setAbilityExpanded] = useState(false);
  const [quickInventory, setQuickInventory] = useState(false);
  const [inventoryFocus, setInventoryFocus] = useState(null);
  const [creationPage, setCreationPage] = useState('style');
  const [settingsPurpose, setSettingsPurpose] = useState('beat');
  const [deferredEncounter, setDeferredEncounter] = useState(null);
  const [runtimeEncounter, setRuntimeEncounter] = useState(null);
  const [draft, setDraft] = useState('');
  const [toast, setToast] = useState('');
  const scroller = useRef(null);
  const input = useRef(null);
  const follow = useRef(true);
  const followHeight = useRef(0);
  const workDock = useRef(null), workArea = useRef(null);
  const toastTimer = useRef(null);
  const sideToggle = useRef(null);
  const abilityBookmark = useRef(null);
  const abilityOpener = useRef(null);
  const lastWorldReceipt = useRef(null);
  const shownBeginResult = useRef(null);
  const [wardGateManualOpen, setWardGateManualOpen] = useState(false);
  const notify = message => { setToast(message); clearTimeout(toastTimer.current); toastTimer.current = setTimeout(() => setToast(''), 3500); };
  const closeAbilities = (restoreFocus = true) => {
    setAbilityExpanded(false); worldController?.cancelPreview();
    const bookmark = abilityBookmark.current;
    follow.current = false;
    requestAnimationFrame(() => {
      if (bookmark && scroller.current) { scroller.current.scrollTop = bookmark.top; follow.current = bookmark.follow; }
      if (restoreFocus) {
        const opener = abilityOpener.current;
        if (opener?.isConnected && !opener.disabled && opener.getClientRects().length) opener.focus();
        else document.querySelector('.ability-open')?.focus();
      }
    });
  };
  const openAbilities = groupKey => {
    if (!worldController) return;
    setQuickInventory(false);
    if (!abilityExpanded) {
      abilityBookmark.current = { top: scroller.current?.scrollTop || 0, follow: follow.current };
      abilityOpener.current = document.activeElement;
    }
    if (groupKey) {
      const current = worldController.getSnapshot(), group = worldAbilityGroups(current.view).find(row => row.key === groupKey);
      if (group && current.selection?.groupKey !== groupKey) worldController.setSelection(abilitySelection(group));
    }
    follow.current = false; setSideVisible(false); setModal(null); setView('journal'); setAbilityExpanded(true);
  };
  const openPanel = name => { setTraceOpen(false); setQuickInventory(false); if (abilityExpanded) closeAbilities(false); setSideVisible(false); if (isExtensionPage && !['settings', 'info', 'characters'].includes(name)) setView(state.game ? 'journal' : 'library'); setModal(name); };
  const openQuickInventory = () => { if (abilityExpanded) closeAbilities(false); setModal(null); setSideVisible(false); setQuickInventory(true); };
  const openModels = (purpose = 'beat') => { setSettingsPurpose(purpose); openPanel('settings'); };
  const openTools = (task = '') => { if (task === 'abilities') { openAbilities(); return; } setToolTask(task === 'pending' ? 'world-request' : task); openPanel('tools'); };
  const openTraceWindow = () => {
    if (!traceSelection && projection.narrations.length) {
      const number = projection.narrations.length;
      setTraceSelection({ event_id: projection.narrations[number - 1].event_id, number, request: 1 });
    }
    setModal(null); setTraceOpen(true);
  };
  const openWorkWindow = pane => { if (pane === 'trace') { openTraceWindow(); return; } setTraceOpen(false); if (abilityExpanded) closeAbilities(false); setQuickInventory(false); setModal(null); setSideVisible(false); setView('journal'); setWorkbarExpanded(true); setNarrowPane('work'); setWorkTab(pane); setRequestedWorkView(pane); setDirectorChatRequest(value => value + 1); };
  const openDirector = () => openWorkWindow('director');
  const openBeatTrace = (event, number, section = 'prompt') => { setTraceSelection(old => ({ event_id: event.event_id, number, request: (old?.request || 0) + 1 })); setTraceSection(section); setModal(null); setTraceOpen(true); };
  const openTraceById = (eventId, section = 'director') => {
    const current = deriveSession(client.getSnapshot().events), index = current.narrations.findIndex(event => event.event_id === eventId);
    if (index >= 0) openBeatTrace(current.narrations[index], index + 1, section);
  };
  const locateBeat = eventId => {
    follow.current = false; setNarrowPane('story');
    requestAnimationFrame(() => document.getElementById(eventId ? `narration-${eventId}` : 'runtime-reading-gate')?.scrollIntoView({ block: 'center', behavior: 'instant' }));
  };
  const dockWorkWindow = useCallbackSafe(pane => { setWorkTab(pane); if (pane !== 'operation') { setWorkbarExpanded(true); setNarrowPane('work'); } }, []);
  const floatWorkWindow = useCallbackSafe(floating => { setDirectorFloating(floating); if (floating) setWorkTab('operation'); }, []);
  const chooseWorkTab = pane => { setWorkbarExpanded(true); setNarrowPane('work'); if (pane === 'operation') setWorkTab(pane); else openWorkWindow(pane); };
  const openDirectorRecords = () => { setCreationPage('director'); openPanel('creation'); };
  const openInventory = (id = null, actorId = id ? world.controlledActorId : null) => {
    if (actorId && actors.some(actor => actor.actor_id === actorId && actor.can_view === true)) updateUIPreferences(old => ({ ...old, viewedActors: { ...old.viewedActors,
      [JSON.stringify([world.scope?.game_id, world.scope?.branch_id])]: actorId } }));
    setInventoryFocus(id); openPanel('inventory');
  };
  const closeSide = () => { setSideVisible(false); sideToggle.current?.focus(); };
  useEffect(() => {
    if (!sideVisible) return;
    const escape = event => { if (event.key === 'Escape' && !document.querySelector('dialog[open]')) { event.preventDefault(); closeSide(); } };
    document.addEventListener('keydown', escape);
    return () => document.removeEventListener('keydown', escape);
  }, [sideVisible]);
  useEffect(() => { client.start(); runtimeCombat?.start(); companionController?.start(); runtimeBegin?.start(); playController?.start(); journeyController?.start(); worldController?.start(); audioController?.start(); memoryController?.start(); memoryManagementController?.start(); return () => { memoryManagementController?.dispose(); memoryController?.dispose(); audioController?.dispose(); worldController?.dispose(); journeyController?.dispose(); playController?.dispose(); runtimeBegin?.dispose(); companionController?.dispose(); runtimeCombat?.dispose(); client.dispose(); }; }, []);
  useEffect(() => {
    if (!host?.extensions || state.endpoint.status !== 'ready') return;
    let live = true;
    host.extensions.catalog().then(value => { if (live && value?.ok !== false) setExtensionCatalog(value); }).catch(() => {});
    return () => { live = false; };
  }, [state.endpoint.status, state.endpoint.port, state.endpoint.token]);
  useEffect(() => {
    if (state.game && state.connected && !state.loading && !state.call && !state.submitting && !state.readOnly) void worldController?.refresh();
  }, [state.game?.game_id, state.game?.branch_id, state.connected, state.loading, state.cursor, state.call, state.submitting]);
  useEffect(() => { if (state.game && view === 'library' && !state.loading) setView('journal'); }, [state.game?.game_id, state.loading]);
  useEffect(() => {
    const element = scroller.current;
    if (view !== 'journal' || !element) return;
    const showLatest = () => { followHeight.current = element.clientHeight; if (follow.current) element.scrollTo({ top: element.scrollHeight, behavior: 'instant' }); };
    showLatest();
    const observer = new ResizeObserver(showLatest);
    observer.observe(element);
    return () => observer.disconnect();
  }, [state.cursor, state.preview, view]);
  const previousGame = useRef(null);
  useEffect(() => { if (state.game?.game_id !== previousGame.current) { setDraft(''); follow.current = true; previousGame.current = state.game?.game_id; } }, [state.game?.game_id]);
  useEffect(() => { setTraceSelection(null); setTraceOpen(false); setWorkTab('operation'); setWorkbarExpanded(null); setNarrowPane('story'); setDirectorChatRequest(0); setRequestedWorkView('director'); }, [state.game?.game_id, state.game?.branch_id, client.epoch]);
  const openGame = (id, readOnly = false) => { if (state.sidebarImporting) return; setView('journal'); follow.current = true; return readOnly ? client.openReadOnly(id) : client.connectGame(id); };
  const encounter = pendingEncounter(state, projection);
  const encounterReference = encounterRefSafe(encounter, projection);
  const encounterKey = encounter ? JSON.stringify([state.game?.game_id, state.game?.branch_id, encounter.event_id]) : null;
  const encounterVisible = Boolean(encounter && deferredEncounter !== encounterKey && !(modal === 'creation' && creationPage === 'style'));
  const narrativeEventId = runtime.view?.read_gate?.narrative_event_id;
  const runtimeNarrativeEvent = narrativeEventId
    ? state.events.find(event => event.event_id === narrativeEventId) : null;
  const runtimeNarrative = runtimeNarrativeEvent?.payload?.prose || null;
  const runtimeNarrativePayload = runtimeNarrativeEvent?.payload || null;
  const runtimeReading = hasPendingRuntimeReading(runtime.view);
  const runtimeActive = ['active', 'probing', 'error'].includes(runtime.status) || runtimeReading;
  const legacyAllowed = runtime.status === 'absent' || runtime.status === 'unavailable';
  const theaterCombat = Boolean(legacyAllowed && projection.combat?.active);
  const combatActive = runtimeActive || theaterCombat;
  const badge = liveDirectorBadge(state, projection);
  const showWorkbar = workbarExpanded ?? combatActive;
  const activeWorkTab = directorFloating ? 'operation' : workTab;
  const workspaceAvailable = Boolean(state.game && view === 'journal' && !state.recovery && !state.openFailure);
  const runtimeBeginUnconfirmed = Boolean(beginning.pending || beginning.attempt);
  const openingGate = typeof openingInputGate === 'function' ? openingInputGate(state) : null;
  const openingBlocked = Boolean(openingGate);
  const roomEncounters = typeof currentPlayEncounters === 'function' ? currentPlayEncounters(play.view) : [];
  const runtimeEncounterCurrent = Boolean(runtimeEncounter && ['game_id', 'branch_id', 'session_id'].every(key => play.scope?.[key] === runtimeEncounter.scope?.[key])
    && roomEncounters.some(row => row.pending_id === runtimeEncounter.pending_id && row.encounter_id === runtimeEncounter.encounter_id));
  const proposalAttempt = Boolean(beginning.attempt && sameEncounterProposal(beginning.attempt.encounter_proposal, encounterReference)
    && beginning.attempt.scope.game_id === state.game?.game_id && beginning.attempt.scope.branch_id === state.game?.branch_id);
  const runtimeBeginBlocked = openingBlocked || combatActive || Boolean(encounter) || journeyInputPending || Boolean(state.encounterConfirmation) || state.endpoint.status !== 'ready' || !state.connected || state.readOnly
    || state.loading || state.submitting || Boolean(state.call) || Boolean(state.recovery) || Boolean(state.openFailure) || state.sidebarImporting || Boolean(directorInputGate(state))
    || play.loading || play.pending || Boolean(play.attempt) || journey.pending || Boolean(journey.attempt)
    || world.pending || Boolean(world.actionPending) || world.tickets?.length > 0 || world.openings?.some(row => row.status === 'waiting_turn');
  const openRuntimeEncounter = supplied => {
    const currentPlay = playController?.getSnapshot(), currentGame = client.getSnapshot();
    const pending = typeof currentPlayEncounters === 'function' && currentPlayEncounters(currentPlay?.view).find(row => row.pending_id === supplied?.pending_id && row.encounter_id === supplied?.encounter_id);
    if (!pending || !currentPlay.scope?.session_id || currentPlay.scope.game_id !== currentGame.game?.game_id || currentPlay.scope.branch_id !== currentGame.game?.branch_id) {
      notify('当前遭遇或手札已变化，请重新查阅当前位置。'); return;
    }
    setRuntimeEncounter({ pending_id: pending.pending_id, encounter_id: pending.encounter_id, scope: { ...currentPlay.scope } });
    if (!runtimeBegin.getSnapshot().attempt) void runtimeBegin.refresh();
    openPanel('runtime-encounter');
  };
  const closeRuntimeEncounter = () => { setRuntimeEncounter(null); setModal(null); };
  useEffect(() => {
    const completed = beginning.completed, result = beginning.result;
    if (!completed || !result || completed.scope.game_id !== state.game?.game_id || completed.scope.branch_id !== state.game?.branch_id) return;
    const key = JSON.stringify([completed.scope.game_id, completed.scope.branch_id, completed.scope.session_id, completed.request_id]);
    if (shownBeginResult.current === key) return;
    shownBeginResult.current = key;
    void client.refreshClock?.();
    if (result.view && !result.archived) {
      const applied = typeof runtimeCombat?.applyView === 'function' && runtimeCombat.applyView(result.view, null, { requestScope: result.request_scope || completed.scope });
      if (!applied) runtimeCombat?.reprobe();
    }
    const matchingPanel = modal === 'runtime-encounter' && runtimeEncounter?.encounter_id === completed.encounter_id
      && ['game_id', 'branch_id', 'session_id'].every(field => runtimeEncounter?.scope?.[field] === completed.scope[field]);
    if (matchingPanel || modal === 'tools' && toolTask === 'combat-request') { setModal(null); setView('journal'); follow.current = true; }
  }, [beginning.completed, beginning.result, state.game?.game_id, state.game?.branch_id, modal, toolTask, runtimeEncounter]);
  const worldResponseAvailable = world.material?.result?.source_effective && !['executed', 'cancelled'].includes(world.choice?.result?.phase);
  const pendingTools = [
    world.actionPending || world.tickets?.length || worldResponseAvailable || world.openings?.some(row => ['waiting_turn', 'needs_reselect'].includes(row.status))
      ? { task: 'world-request', label: '原行动与回应待处理' } : null,
    journey.attempt ? { task: 'journey', label: '原旅行或等待待确认' } : null,
    play.attempt ? { task: 'play-request', label: '原探索操作待确认' } : null,
    beginning.attempt ? { task: 'combat-request', label: '原开战请求待确认' } : null,
  ].filter(Boolean);
  const worldInputBlocked = Boolean(world.pending || world.actionPending || world.tickets?.some(row => row.kind !== 'companion_request')
    || world.openings?.some(row => row.status === 'waiting_turn'));
  const canSubmit = state.endpoint.status === 'ready' && state.connected && !state.readOnly && !state.loading && !state.submitting && !state.call && !state.recovery && !state.openFailure && !state.sidebarImporting && !runtimeActive && !runtimeBeginUnconfirmed && !worldInputBlocked && !openingBlocked && !directorInputGate(state);
  const canResolveClock = canSubmit && !encounter;
  const canWrite = canResolveClock && !journeyInputPending;
  const abilityAvailable = view === 'journal' && state.game && !state.readOnly && !state.recovery && !state.openFailure && !combatActive;
  useEffect(() => { if (!abilityAvailable && abilityExpanded) { setAbilityExpanded(false); worldController?.cancelPreview(); } }, [abilityAvailable, abilityExpanded]);
  useEffect(() => { setQuickInventory(false); }, [state.game?.game_id, state.game?.branch_id, world.scope?.session_id, world.controlledActorId]);
  useEffect(() => {
    if (!state.game || state.loading || state.readOnly) return;
    const scope = JSON.stringify([state.game.game_id, state.game.branch_id]);
    const latest = actionReceiptItems(projection.effective).at(-1);
    const previous = lastWorldReceipt.current;
    lastWorldReceipt.current = { scope, id: latest?.event.event_id || null };
    if (!latest || previous?.scope !== scope || previous.id === latest.event.event_id) return;
    if (abilityExpanded) {
      setAbilityExpanded(false); setModal(null); setView('journal'); follow.current = true;
      requestAnimationFrame(() => { document.getElementById(`action-receipt-${latest.source.event_id}`)?.scrollIntoView({ block: 'center' }); input.current?.focus(); });
    }
  }, [state.events, state.loading, state.readOnly, state.game?.game_id, state.game?.branch_id, abilityExpanded, modal, toolTask]);
  const ask = narration => { if (abilityExpanded) closeAbilities(false); setModal(null); setSideVisible(true); setSideAsk({ context: askContext(client.getSnapshot(), narration) }); };
  const askDecision = decision => { if (abilityExpanded) closeAbilities(false); setModal(null); setSideVisible(true); setSideAsk({ context: decisionAskContext(client.getSnapshot(), decision) }); };
  const imported = () => { setView('journal'); follow.current = false; };
  const endpointLabel = state.endpoint.status === 'ready' ? `引擎就绪 · ${state.endpoint.health?.engine_version || ''}` : state.endpoint.status === 'starting' ? '引擎启动中' : state.endpoint.status === 'down' ? '引擎正在重启' : state.endpoint.status === 'mismatch' ? '版本需要对齐' : '引擎未就绪';
  const skinPolarity = uiPrefs?.skinPolarity === 'nocturne' ? 'nocturne' : 'vellum';
  const togglePolarity = () => {
    if (typeof updateUIPreferences === 'function') {
      updateUIPreferences(old => ({ ...old, skinPolarity: old?.skinPolarity === 'nocturne' ? 'vellum' : 'nocturne' }));
    }
  };
  useEffect(() => {
    if (typeof document !== 'undefined' && document?.documentElement?.dataset) {
      document.documentElement.dataset.skinPolarity = skinPolarity;
    }
  }, [skinPolarity]);
  const footerStatusText = `${state.readOnly ? '只读回看' : endpointLabel}${state.game ? ` · ${state.game.branch_id || 'main'} · #${state.cursor}` : ''}`;
  const stShellBridge = {
    skinPolarity,
    onTogglePolarity: togglePolarity,
    activeModal: modal,
    sidebarImporting: Boolean(state.sidebarImporting),
    hasPendingTools: pendingTools.length > 0,
    engineFooterText: footerStatusText,
    endpointLabel,
    companionOpen: Boolean(sideVisible),
    onCloseCompanion: () => setSideVisible(false),
    onOpenWardGate: () => setWardGateManualOpen(true),
    onGoLibrary: () => { if (state.sidebarImporting) return; setModal(null); setSideVisible(false); setView('library'); client.loadGames(); },
    onGoJournal: () => { setModal(null); setSideVisible(false); setView(state.game ? 'journal' : 'library'); },
    onGoSillyTavern: () => { setModal(null); setSideVisible(false); setView('sillytavern'); },
    onOpenReference: () => openPanel('reference'),
    onOpenPendingTools: () => openTools(),
    onOpenCreation: () => openPanel('creation'),
    onOpenInfo: () => openPanel('info'),
    onOpenCompanion: () => { if (abilityExpanded) closeAbilities(false); setModal(null); setSideVisible(value => !value); },
  };
  const drag = event => {
    event.currentTarget.setPointerCapture(event.pointerId);
    const origin = event.clientX;
    const width = sideWidth;
    const element = event.currentTarget;
    const move = pointer => setSideWidth(Math.max(300, Math.min(480, width - pointer.clientX + origin)));
    const stop = () => { element.removeEventListener('pointermove', move); element.removeEventListener('pointerup', stop); element.removeEventListener('pointercancel', stop); };
    element.addEventListener('pointermove', move); element.addEventListener('pointerup', stop, { once: true }); element.addEventListener('pointercancel', stop, { once: true });
  };
  const changeWorkWidth = width => Math.max(300, Math.min(640, Math.max(300, (workArea.current?.clientWidth || window.innerWidth) - 440), width));
  const dragWorkWidth = event => {
    if (event.button !== 0) return;
    event.preventDefault(); event.currentTarget.setPointerCapture?.(event.pointerId);
    const origin = event.clientX, width = workWidth, element = event.currentTarget;
    let latest = width;
    const move = pointer => { latest = changeWorkWidth(width + pointer.clientX - origin); setWorkWidth(latest); };
    const stop = () => { element.removeEventListener('pointermove', move); element.removeEventListener('pointerup', stop); element.removeEventListener('pointercancel', stop); updateUIPreferences(old => ({ ...old, journalWorkWidth: latest })); };
    element.addEventListener('pointermove', move); element.addEventListener('pointerup', stop, { once: true }); element.addEventListener('pointercancel', stop, { once: true });
  };
  const readGate = runtimeActive && (runtime.view?.phase === 'awaiting_round_read' || runtimeReading) && !state.readOnly ? <div id="runtime-reading-gate" className="journal-read-gate"><RuntimeReading controller={runtimeCombat} runtime={runtime} narrative={runtimeNarrative} narrativePayload={runtimeNarrativePayload} narrativeEvent={runtimeNarrativeEvent} /></div> : null;
  return <PlaybackProvider value={audioController}><div className={'app' + (directorChatExpanded ? ' director-chat-open' : '') + (narrowPane === 'story' ? ' workspace-story-selected' : '')} data-skin-polarity={skinPolarity} data-active-view={view} style={{ '--side-width': `${sideWidth}px` }}>
    <div dangerouslySetInnerHTML={{ __html: symbols }} />
    <header className="topbar">
      <button className="brand" disabled={state.sidebarImporting} onClick={() => { setView('library'); client.loadGames(); }} aria-label="打开冒险手札列表"><Icon name="dice" className="brand-mark" /><span><span className="brand-name">路标台</span><span className="eyebrow">A JOURNAL OF THE UNFOLDING</span></span></button>
      <nav className="nav" aria-label="主导航">
        <button type="button" data-return-focus className={view === 'journal' && !modal ? 'active' : ''} onClick={() => { setModal(null); setSideVisible(false); setView(state.game ? 'journal' : 'library'); }}>当前手札</button>
        <button type="button" className={modal === 'reference' ? 'active' : ''} onClick={() => openPanel('reference')}>查阅</button>
        <button type="button" className={modal === 'tools' ? 'active' : ''} onClick={() => openTools()}>待处理{pendingTools.length > 0 && <span className="navigation-mark" aria-label="有原请求待处理"> ·</span>}</button>
        <button type="button" className={modal === 'creation' ? 'active' : ''} onClick={() => openPanel('creation')}>创作</button>
        <button type="button" className={view === 'sillytavern' ? 'active' : ''} onClick={() => { setModal(null); setSideVisible(false); setView('sillytavern'); }}>小剧场</button>
        {pageViews.map(item => <button type="button" key={extensionViewKey(item)} className={view === extensionViewKey(item) ? 'active' : ''} onClick={() => { setModal(null); setSideVisible(false); setView(extensionViewKey(item)); }}>{item.label}</button>)}
      </nav>
      <div className="header-tools">
        {state.game && badge && <button type="button" className="labeled-tool director-top-button" title={badge.hint} onClick={openDirector}>
          <span>导演</span><DirectorStatus badge={badge} />
        </button>}
        <button type="button" ref={sideToggle} className="labeled-tool" onClick={() => { if (abilityExpanded) closeAbilities(false); setModal(null); if (hideSideOnPage) setView(state.game ? 'journal' : 'library'); setSideVisible(value => hideSideOnPage ? true : !value); }} aria-label={hideSideOnPage ? '返回当前手札，打开同伴的回应' : sideVisible ? '收起同伴的回应' : '打开同伴的回应'} aria-expanded={!hideSideOnPage && sideVisible}><Icon name="chat" /><span>同伴的回应</span></button>
        <button type="button" className="labeled-tool settings-tool" onClick={() => openModels()} aria-label="打开设置"><Icon name="settings" /><span>设置</span></button>
        <button type="button" className="labeled-tool polarity-tool" onClick={togglePolarity} aria-label={skinPolarity === 'nocturne' ? '切换为日态羊皮色温' : '切换为夜态暗曜色温'} title={skinPolarity === 'nocturne' ? '当前：夜态暗曜 · 点击切换日态羊皮' : '当前：日态羊皮 · 点击切换夜态暗曜'}><span className="polarity-glyph" aria-hidden="true" /><span>日/夜</span></button>
      </div>
    </header>
    <main className={`workspace ${sideVisible && !hideSideOnPage ? '' : 'sidebar-hidden'}`}><section className={`journal ${view === 'journal' ? 'story-mode' : ''}`} aria-label="游戏">
      {state.game && view !== 'library' && <EngineNotice state={state} compact />}
      <AudioStatus />
      <div className="story-reading-layout">
      {view === 'journal' && <JournalMeridianShell shellBridge={stShellBridge} onOpenSettings={() => openModels()} state={state} />}
      {state.game && view === 'journal' && !state.recovery && !state.openFailure && worldController && <PartyRail controller={worldController} onParty={() => openPanel('party')} />}
      <div ref={workArea} className={['story-workspace', workspaceAvailable ? 'is-playing' : '', workspaceAvailable && showWorkbar ? 'has-workbar' : ''].filter(Boolean).join(' ')} data-narrow-pane={narrowPane} style={{ '--work-width': workWidth + 'px' }}>
        {workspaceAvailable && <>
          <div className="workspace-viewbar">
            <nav className="workspace-narrow-tabs" aria-label="正文与工作视图">
              <button type="button" aria-pressed={narrowPane === 'story'} onClick={() => setNarrowPane('story')}>正文{runtimeReading ? ' · 待读' : ''}</button>
              <button type="button" aria-pressed={narrowPane === 'work' && activeWorkTab === 'operation'} onClick={() => chooseWorkTab('operation')}>当前操作{runtime.view?.pending_options?.length ? ' · 待回应' : runtimeReading ? ' · 待读' : ''}</button>
              <button type="button" aria-pressed={narrowPane === 'work' && activeWorkTab === 'director'} onClick={openDirector}>导演</button>
              <button type="button" aria-pressed={traceOpen} onClick={openTraceWindow}>本拍来源</button>
            </nav>
            <div className="workspace-wide-tools"><span>{runtimeReading ? '本轮已结算 · 先读正文' : runtime.view?.pending_options?.length ? '行动暂停 · 等你回应' : combatActive ? '战斗进行中' : '连续阅读'}</span>
              {!showWorkbar && <button type="button" className="text-button" onClick={() => { setWorkbarExpanded(true); setWorkTab('operation'); }}>展开工作栏</button>}
              <button type="button" className="text-button" onClick={openDirector}>和导演聊聊</button>
              {showWorkbar && <button type="button" className="text-button" onClick={() => { setWorkbarExpanded(false); setNarrowPane('story'); }}>收起工作栏</button>}
            </div>
          </div>
          <aside className="journal-workbar" aria-label="当前操作与资料">
            <nav className="workbar-tabs" aria-label="工作栏内容">
              <button type="button" aria-pressed={activeWorkTab === 'operation'} onClick={() => chooseWorkTab('operation')}>当前操作{runtime.view?.pending_options?.length ? <small>待回应</small> : runtimeReading ? <small>待读</small> : null}</button>
              <button type="button" aria-pressed={activeWorkTab === 'director'} onClick={openDirector}>导演</button>
              <button type="button" aria-pressed={traceOpen} onClick={openTraceWindow}>本拍来源</button>
            </nav>
            <div className="workbar-operation" hidden={activeWorkTab !== 'operation'}>
              {!state.readOnly && <>
                {(runtimeActive || projection.combat?.active) && worldController && <WorldProgress controller={worldController} runtime={runtime.view}
                  onReselect={() => document.querySelector('[aria-label="战斗动作"]')?.scrollIntoView({ block: 'center' })} />}
                {runtimeActive && <RuntimePanel controller={runtimeCombat} runtime={runtime} narrative={runtimeNarrative} narrativePayload={runtimeNarrativePayload} narrativeEvent={runtimeNarrativeEvent}
                  companion={companion} companionController={companionController} onAskCompanion={askDecision} externalReadGate onReadNarrative={() => locateBeat(narrativeEventId)} />}
                {runtime.status === 'probing' && !runtime.view && <section className="runtime-combat-loading" role="status"><span className="status-dot" /><strong>正在核对当前操作状态…</strong></section>}
                {runtime.status === 'error' && !runtime.view && <section className="runtime-combat-error" role="alert"><strong>当前操作状态暂未读到</strong><p>{runtime.error}</p><button type="button" className="button small" onClick={() => runtimeCombat?.reprobe()}>重新读取</button></section>}
                {runtime.view?.kind !== 'CommonPublicView' && <CompanionPage value={companion} controller={companionController} onAsk={askDecision} view={runtime.view} />}
                <CombatPanel client={client} state={state} allow={legacyAllowed} />
              </>}
              {!combatActive && <div className="workbar-idle"><h2>{state.readOnly ? '当前手札只读' : '回到故事里行动'}</h2><p>{state.readOnly ? '可以从任一拍的“···”查看它的原记录。' : '旅行、等待和场景行动继续在正文下方落笔；能力与物品沿原快捷栏选择。'}</p>{pendingTools.length > 0 && <button type="button" className="button small" onClick={() => openTools(pendingTools[0].task)}>处理原请求</button>}</div>}
            </div>
            <div className="workbar-dock" ref={workDock} hidden={activeWorkTab === 'operation'} aria-hidden="true" />
          </aside>
          <div className="workbar-divider" role="separator" aria-orientation="vertical" aria-label="调整操作与正文宽度，左右方向键可调整" tabIndex={showWorkbar ? 0 : -1}
            aria-valuemin={300} aria-valuemax={640} aria-valuenow={workWidth} onPointerDown={dragWorkWidth} onKeyDown={event => {
              if (['ArrowLeft', 'ArrowRight'].includes(event.key)) { event.preventDefault(); const next = changeWorkWidth(workWidth + (event.key === 'ArrowRight' ? 20 : -20)); setWorkWidth(next); updateUIPreferences(old => ({ ...old, journalWorkWidth: next })); }
            }} />
        </>}
        <section className="story-reading-column" aria-label="故事阅读与落笔">
          <div className={view === 'sillytavern' ? 'journal-scroll st-host' : extensionView ? 'journal-scroll extension-host' : 'journal-scroll'} ref={scroller} onScroll={() => { if (abilityExpanded) return; const el = scroller.current;
            follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 100; }}>
            {state.error && (!state.game || view === 'library') && <p className="notice error-message" role="alert">{state.error.message}</p>}
            {extensionView ? <div className="extension-page"><ExtensionSurfacePage descriptor={extensionView} host={host} client={client} context={{ onOpenSettings: (purpose = 'beat') => openModels(typeof purpose === 'string' && purpose ? purpose : 'beat') }} /></div> : view === 'library' ? <Library state={state} onOpen={openGame} onOpenCharacters={() => openPanel('characters')} notify={notify} onOpenSettings={(purpose = 'beat') => openModels(typeof purpose === 'string' && purpose ? purpose : 'beat')} shellBridge={stShellBridge} onOpenWardGate={() => setWardGateManualOpen(true)} /> : state.recovery ? <Recovery recovery={state.recovery} state={state} /> : state.openFailure ? <EmptyPage title="这一局暂未打开"><p>{state.error?.message}</p><div className="row wrap dialog-actions"><button className="button" onClick={() => client.connectGame(state.game.game_id)}>重新打开</button><button className="button" onClick={() => client.openReadOnly(state.game.game_id)}>只读回看</button><button className="button" onClick={() => setView('library')}>返回手札列表</button></div></EmptyPage> : view === 'sillytavern' ? <div className="st-host-page">{sillyTavernController ? <SillyTavernPage controller={sillyTavernController} shellBridge={stShellBridge} onOpenSettings={(purpose = 'beat') => openModels(typeof purpose === 'string' && purpose ? purpose : 'beat')} request={(path, body, options) => client.request(path, body, options)} requestAudio={(path, options) => client.requestAudio(path, options)} /> : <EmptyPage title="小剧场暂不可用"><p>本机桥没有连接上，请关掉应用重新打开。</p></EmptyPage>}</div> : state.game ? <Journal state={state} projection={projection} canWrite={canWrite} canResolveClock={canResolveClock} combatActive={combatActive} actors={actors} onAsk={ask} onOpenDirector={openDirector}
              badge={badge} onOpenTrace={openBeatTrace} readGate={readGate} readGateEventId={narrativeEventId} onOpenPending={() => openTools('pending')} onOpenModels={openModels} /> : <EmptyPage title="先打开一份手札"><button className="button primary" onClick={() => setView('library')}>选择冒险</button></EmptyPage>}
            {state.loading && <p className="loading-message" role="status">正在打开这一局，核对已保存的记录…</p>}
          </div>
          {view === 'journal' && state.game && !state.readOnly && !state.recovery && !state.openFailure && <>
            {pendingTools.length > 0 && modal !== 'tools' && <div className="task-return" role="status"><span>{pendingTools.map(row => row.label).join('；')}</span><button type="button" className="text-button" onClick={() => openTools(pendingTools[0].task)}>处理原请求</button></div>}
            {abilityAvailable && worldController && <>
              <AbilityDock controller={worldController} sourceKey={state.call || state.submitting ? 'input-busy' : state.cursor} blocked={!canWrite} onOpen={openAbilities} onInventory={openInventory} onQuickItems={openQuickInventory} onParty={() => openPanel('party')} onHide={() => { setQuickInventory(false); closeAbilities(false); }} />
              <QuickInventoryPopover controller={worldController} visible={quickInventory && !modal && !sideVisible && !encounterVisible}
                onClose={() => setQuickInventory(false)} onFull={() => openInventory(null, world.controlledActorId)} onUse={openAbilities} blocked={!canWrite || layoutEditing} />
              <AbilityDrawer controller={worldController} visible={abilityExpanded && !modal && !sideVisible && !encounterVisible}
                onClose={closeAbilities} blocked={!canWrite || runtimeBeginUnconfirmed || layoutEditing} blockedReason={layoutEditing ? '正在编辑快捷栏；锁定布局后再使用能力。' : encounter ? '先回答眼前的遭遇，再选择场外能力。' : '当前输入或决定仍待处理；可收起后继续原来的事项。'} />
            </>}
            <div className="story-composer"><Composer companion={companion} state={state} projection={projection} draft={draft} setDraft={setDraft} inputRef={input} onOpenDirector={openDirector} onOpenEncounter={() => setDeferredEncounter(null)} actorId={world.controlledActorId} actors={actors} onControlActor={id => worldController?.controlActor?.(id)} theaterCombat={theaterCombat} onNotify={notify}
              inputBlocked={openingBlocked || runtimeBeginUnconfirmed || runtimeReading || journeyInputPending || !combatActive && worldInputBlocked} inputBlockReason={openingGate?.detail || (runtimeReading ? '先读完战斗正文，再继续故事。' : journeyInputPending ? '先补齐原行动的游戏钟，或取消未执行的选择后继续落笔' : !combatActive && worldInputBlocked ? world.pending ? '场外行动正在提交 · 原请求会继续保留' : '原行动待处理 · 请先查询或继续原请求' : '')} locked={runtimeActive} /></div>
          </>}
        </section>
      </div></div>
    </section><div className="divider" role="separator" aria-orientation="vertical" aria-label="调整两栏宽度，左右方向键可调整" tabIndex="0" aria-valuemin="300" aria-valuemax="480" aria-valuenow={sideWidth} onPointerDown={drag} onKeyDown={event => { if (['ArrowLeft', 'ArrowRight'].includes(event.key)) { event.preventDefault(); setSideWidth(width => Math.max(300, Math.min(480, width + (event.key === 'ArrowLeft' ? 10 : -10)))); } }} />
      <Sidebar state={encounter ? { ...state, submitting: true } : state} client={client} host={host} Modal={encounterVisible ? SuspendedModal : Modal} Icon={Icon} notify={notify} askRequest={sideAsk} onImported={imported} visible={sideVisible && !hideSideOnPage} onClose={closeSide} onOpenModels={openModels} activeView={view} sillyTavernController={view === 'sillytavern' ? sillyTavernController : null} />
    </main>
    {state.game && <DirectorChat key={JSON.stringify([state.game.game_id, state.game.branch_id, client.epoch])} state={state} client={client} openRequest={directorChatRequest} requestedView={requestedWorkView}
      dockRef={workDock} dockVisible={workspaceAvailable && showWorkbar && activeWorkTab !== 'operation'} onDockRequest={dockWorkWindow} onFloatingChange={floatWorkWindow}
      onOpenTraceWindow={openTraceWindow} onLocate={locateBeat} onOpenBeatTrace={openTraceById}
      suspended={!workspaceAvailable || Boolean(modal) || sideVisible || abilityExpanded || quickInventory || encounterVisible} onExpandedChange={setDirectorChatExpanded} onOpenSettings={() => openModels('director-settings')} onOpenRecords={openDirectorRecords} />}
    {state.game && traceOpen && workspaceAvailable && !encounterVisible && <BeatTrace key={JSON.stringify([state.game.game_id, state.game.branch_id, client.epoch])} state={state} client={client}
      selection={traceSelection} section={traceSection} onSection={setTraceSection} onClose={() => setTraceOpen(false)} onLocate={locateBeat} clipboard={host?.clipboard?.writeText} />}
    <footer className="app-footer"><span>{state.readOnly ? '只读回看' : endpointLabel}{state.game ? ` · ${state.game.branch_id || 'main'} · #${state.cursor}` : ''}</span><span className="footer-ornament">— · ✧ · —</span><div><button disabled={state.sidebarImporting} onClick={() => { setView('library'); client.loadGames(); }}>新游戏 / 继续</button><span className="footer-separator">·</span><button onClick={() => openPanel('info')}>帮助与日志</button></div></footer>
    {!encounterVisible && modal === 'characters' && <Modal title="角色与队伍" subtitle="角色库、导入/导出、既有角色接入、N 人队伍编排；此页不写游戏存档。" onClose={() => setModal(null)} wide><CharacterPage state={state} client={client} host={host} Modal={Modal} onClose={() => setModal(null)} notify={notify} /></Modal>}
    {!encounterVisible && modal === 'reference' && <ReferencePanel state={state} page={referencePage} onSelect={setReferencePage} onClose={() => setModal(null)} onEncounter={runtimeBegin ? openRuntimeEncounter : undefined} actionsBlocked={runtimeBeginUnconfirmed || journeyInputPending} onInventory={() => openInventory()} onParty={() => openPanel('party')} />}
    {!encounterVisible && modal === 'inventory' && worldController && <Modal title="行囊" subtitle="全部已公开的个人物品与共享物资" onClose={() => setModal(null)} wide><InventoryPanel controller={worldController} focusItem={inventoryFocus} onUse={openAbilities} blocked={!canWrite || layoutEditing} /></Modal>}
    {!encounterVisible && modal === 'party' && worldController && <Modal title="同行者" subtitle="查看公开资料；切换操控由实际权限决定" onClose={() => setModal(null)} wide><PartyDetail controller={worldController} /></Modal>}
    {!encounterVisible && modal === 'runtime-encounter' && runtimeBegin && <Modal title="处理眼前遭遇" subtitle="只查看当前房间已知遭遇的合法模式。" onClose={closeRuntimeEncounter}>
      <RuntimeBeginPage controller={runtimeBegin} encounterIds={runtimeEncounterCurrent ? [runtimeEncounter.encounter_id] : []}
        contextAvailable={runtimeEncounterCurrent} blocked={runtimeBeginBlocked}
        blockedReason={combatActive ? '当前已有战斗或正在核对战斗状态，请回到手札继续原战斗。' : encounter ? '请先在手札中处理待确认的遭遇。' : '上一项输入或行动仍在处理中，请先核对原请求。'} />
      <div className="dialog-actions"><button type="button" className="button" onClick={closeRuntimeEncounter}>关闭，回到手札</button><button type="button" className="text-button" onClick={() => openPanel('reference')}>返回查阅</button></div>
    </Modal>}
    {!encounterVisible && modal === 'tools' && <ToolsPanel state={state} task={toolTask} onSelect={setToolTask} combatActive={combatActive || Boolean(encounter)} pendingTools={pendingTools} actionsBlocked={runtimeBeginUnconfirmed} onClose={() => setModal(null)} />}
    {!encounterVisible && modal === 'creation' && <CreationPanel state={state} page={creationPage} onSelect={setCreationPage} onClose={() => setModal(null)} onOpenModels={openModels} onOpenDirector={openDirector} onOpenMemory={() => openPanel('memory')} onManageMemory={() => openPanel('memory-management')} canWrite={canWrite} notify={notify} />}
    {!encounterVisible && modal === 'settings' && host && <Settings state={state} client={client} host={host} audioController={audioController} Modal={Modal} onClose={() => setModal(null)} notify={notify} initialPurpose={settingsPurpose} onExtensionCatalogChange={setExtensionCatalog} onTranslationSaved={() => sillyTavernController?.retryTranslation?.()} onOpenCreation={() => { setCreationPage('style'); openPanel('creation'); }} />}
    {!encounterVisible && modal === 'info' && <Info state={state} onClose={() => setModal(null)} notify={notify} />}
    {!encounterVisible && modal === 'memory' && memoryController && <MemoryPage controller={memoryController} Modal={Modal} onClose={() => setModal(null)} onManage={memoryManagementController ? () => setModal('memory-management') : undefined} />}
    {!encounterVisible && modal === 'memory-management' && memoryManagementController && <MemoryManagementPage controller={memoryManagementController} Modal={Modal} onClose={() => setModal('memory')} />}
    {encounterVisible && <EncounterDialog key={encounterKey} state={state} projection={projection} client={client} Modal={Modal} canWrite={canSubmit}
      onCheckBegin={proposalAttempt ? () => runtimeBegin.check() : undefined} beginBusy={proposalAttempt && beginning.pending} onClose={() => setDeferredEncounter(encounterKey)} />}
    {toast && <div className="toast visible" role="status">{toast}</div>}
    <WardGateOverlay endpoint={state.endpoint} manualOpen={wardGateManualOpen} onCloseManual={() => setWardGateManualOpen(false)} />
    <WindowChromeBar />
  </div></PlaybackProvider>;
}

createRoot(document.getElementById('root')).render(<App />);
