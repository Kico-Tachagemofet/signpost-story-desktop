import React, { useEffect, useRef, useState } from 'react';

const WARD_GATE_SESSION_KEY = 'signpost.wardGateDismissed';

function readInitialGateVisibility() {
  if (typeof window === 'undefined' || typeof sessionStorage === 'undefined') return false;
  try {
    return sessionStorage.getItem(WARD_GATE_SESSION_KEY) !== '1';
  } catch {
    return false;
  }
}

function markGateDismissed() {
  if (typeof sessionStorage === 'undefined') return;
  try {
    sessionStorage.setItem(WARD_GATE_SESSION_KEY, '1');
  } catch { /* Ignore sandboxed storage restrictions. */ }
}

export function LaunchWardGate({ endpoint = null, manualOpen = false, onCloseManual = null }) {
  const [autoOpen, setAutoOpen] = useState(readInitialGateVisibility);
  const [closing, setClosing] = useState(false);
  const [interacting, setInteracting] = useState(false);
  const closeTimerRef = useRef(0);
  const enterBtnRef = useRef(null);

  const isOpen = Boolean(autoOpen || manualOpen);
  const status = endpoint?.status || 'starting';
  const versionText = endpoint?.health?.engine_version ? `v${endpoint.health.engine_version}` : 'v0.2.0';
  const engineStatusLabel = status === 'ready'
    ? '本地引擎已就绪'
    : status === 'failed'
      ? '本地引擎待检查'
      : status === 'mismatch'
        ? '本地引擎版本待对齐'
        : status === 'down'
          ? '本地引擎正在重连…'
          : '正在连接本地引擎…';

  const dismissGate = () => {
    if (closing) return;
    markGateDismissed();
    const reduceMotion = typeof window !== 'undefined'
      && typeof window.matchMedia === 'function'
      && Boolean(window.matchMedia('(prefers-reduced-motion: reduce)')?.matches);
    if (reduceMotion) {
      setAutoOpen(false);
      setClosing(false);
      onCloseManual?.();
      return;
    }
    setClosing(true);
    clearTimeout(closeTimerRef.current);
    closeTimerRef.current = setTimeout(() => {
      setAutoOpen(false);
      setClosing(false);
      onCloseManual?.();
    }, 180);
  };

  useEffect(() => () => clearTimeout(closeTimerRef.current), []);

  useEffect(() => {
    if (!isOpen) return undefined;
    const onKeyDown = event => {
      if (event.defaultPrevented) return;
      if (event.key === 'Enter' || event.key === 'Escape') {
        event.preventDefault();
        dismissGate();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [isOpen, closing]);

  useEffect(() => {
    if (!autoOpen || manualOpen || closing || interacting || status !== 'ready') return undefined;
    const timer = setTimeout(() => {
      dismissGate();
    }, 1800);
    return () => clearTimeout(timer);
  }, [autoOpen, manualOpen, closing, interacting, status]);

  useEffect(() => {
    if (manualOpen) {
      setClosing(false);
      requestAnimationFrame(() => enterBtnRef.current?.focus?.());
    }
  }, [manualOpen]);

  if (!isOpen) return null;

  return (
    <div
      className={`ward-gate-overlay splash-stage${closing ? ' is-closing' : ''}`}
      data-screen="splash"
      role="dialog"
      aria-modal="true"
      aria-label="路标台启动扉页"
      onPointerEnter={() => setInteracting(true)}
      onPointerLeave={() => setInteracting(false)}
      onFocusCapture={() => setInteracting(true)}
      onBlurCapture={event => {
        if (!event.currentTarget.contains(event.relatedTarget)) setInteracting(false);
      }}
    >
      <div className="splash-sanctum-area">
        <svg className="splash-sanctum-frame" viewBox="0 0 1440 784" preserveAspectRatio="none" fill="none" aria-hidden="true">
          <line x1="24" y1="36" x2="24" y2="764" stroke="#2d2720" strokeWidth="1" vectorEffect="non-scaling-stroke" />
          <line x1="1416" y1="36" x2="1416" y2="764" stroke="#2d2720" strokeWidth="1" vectorEffect="non-scaling-stroke" />
          <path d="M20 36 H28 M20 218 H26 M20 396 H30 M20 574 H26 M20 764 H28" stroke="#594f42" strokeWidth="1" vectorEffect="non-scaling-stroke" />
          <path d="M1412 36 H1420 M1414 218 H1420 M1410 396 H1420 M1414 574 H1420 M1412 764 H1420" stroke="#594f42" strokeWidth="1" vectorEffect="non-scaling-stroke" />
          <line x1="81.6" y1="776" x2="81.6" y2="784" stroke="#b5a892" strokeWidth="1.2" vectorEffect="non-scaling-stroke" />
          <line x1="720" y1="776" x2="720" y2="784" stroke="#ebe2d0" strokeWidth="1.2" vectorEffect="non-scaling-stroke" />
          <line x1="1358.4" y1="776" x2="1358.4" y2="784" stroke="#b5a892" strokeWidth="1.2" vectorEffect="non-scaling-stroke" />
        </svg>

        <img
          id="ward-master-svg"
          className="splash-ward-svg"
          src="./ward-plate.svg"
          width="1600"
          height="900"
          alt=""
          draggable={false}
        />
      </div>

      <div className="splash-plinth-shell">
        <div className="splash-plinth-decor" aria-hidden="true">
          <div className="sp-slab-base" />
          <div className="sp-slab-left" />
          <div className="sp-slab-center" />
          <div className="sp-slab-right" />
          <div className="sp-hatch-flank-l" />
          <div className="sp-hatch-flank-r" />
          <div className="sp-hatch-skirt" />
          <div className="sp-double-baseline" />

          <span className="sp-bone-rivet sp-rivet-l" />
          <span className="sp-bone-rivet sp-rivet-c" />
          <span className="sp-bone-rivet sp-rivet-r" />

          <svg className="sp-double-ring-bolt sp-bolt-l" viewBox="0 0 22 14" fill="none">
            <rect x="7" y="1" width="8" height="12" fill="#231f19" stroke="#ebe2d0" strokeWidth="1.2" />
            <circle cx="3.5" cy="7" r="2.6" fill="#13110e" stroke="#b5a892" strokeWidth="1.1" />
            <circle cx="18.5" cy="7" r="2.6" fill="#13110e" stroke="#ebe2d0" strokeWidth="1.1" />
          </svg>
          <svg className="sp-double-ring-bolt sp-bolt-r" viewBox="0 0 22 14" fill="none">
            <rect x="7" y="1" width="8" height="12" fill="#231f19" stroke="#ebe2d0" strokeWidth="1.2" />
            <circle cx="3.5" cy="7" r="2.6" fill="#13110e" stroke="#ebe2d0" strokeWidth="1.1" />
            <circle cx="18.5" cy="7" r="2.6" fill="#13110e" stroke="#b5a892" strokeWidth="1.1" />
          </svg>
        </div>

        <footer className="splash-plinth-content" aria-label="启动门户与入卷石座">
          <div className="sp-zone-left">
            <div className="sp-brand-row">
              <h1 className="sp-title">路标台</h1>
              <span className="sp-version">SIGNPOST STORY DESKTOP · {versionText}</span>
            </div>
            <p className="sp-subtitle">A JOURNAL OF THE UNFOLDING · 新开一段旅程，或回到留下的书签。</p>
          </div>

          <div className="sp-zone-center" role="status" aria-live="polite">
            <div className="sp-verify-scale">
              <span className="sp-v-item">
                <span className={`sp-v-diamond${status === 'ready' ? ' is-ready' : ''}`} aria-hidden="true" />
                <span>{engineStatusLabel}</span>
              </span>
              <span className="sp-v-rail" aria-hidden="true" />
              <span className="sp-v-item">
                <span className="sp-v-diamond" aria-hidden="true" />
                <span>手札与小剧场书库已挂载</span>
              </span>
            </div>
            <div className="sp-hash-witness">LOCAL WORKSPACE · OFFLINE FIRST</div>
          </div>

          <div className="sp-zone-right">
            <button
              ref={enterBtnRef}
              type="button"
              className="splash-enter-bolt"
              id="btn-enter-library"
              onClick={dismissGate}
            >
              <svg className="shrine-ears" viewBox="0 0 266 62" preserveAspectRatio="none" fill="none" aria-hidden="true">
                <path d="M5 1 V5 H1 M261 1 V5 H265 M5 61 V57 H1 M261 61 V57 H265" stroke="#ebe2d0" strokeWidth="1.2" vectorEffect="non-scaling-stroke" />
              </svg>
              <span className="bolt-bracket">［</span>
              <span>&nbsp;进入手札库</span>
              <svg className="svg-caret-r" viewBox="0 0 7 8" fill="none" aria-hidden="true">
                <polygon points="1,0.8 6.5,4 1,7.2" fill="#ebe2d0" />
              </svg>
              <span className="bolt-bracket">&nbsp;］</span>
            </button>
          </div>
        </footer>
      </div>
    </div>
  );
}

export default LaunchWardGate;
