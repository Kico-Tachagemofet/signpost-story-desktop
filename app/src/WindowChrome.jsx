import React, { useEffect, useLayoutEffect, useState } from 'react';

const useIsoLayoutEffect = typeof window !== 'undefined' && typeof useLayoutEffect === 'function'
  ? useLayoutEffect
  : useEffect;

export function WindowChrome() {
  const winApi = typeof window !== 'undefined' ? window.host?.window : null;
  const enabled = Boolean(winApi);
  const [maximized, setMaximized] = useState(false);

  useIsoLayoutEffect(() => {
    if (!enabled || typeof document === 'undefined' || !document.documentElement?.dataset) return undefined;
    document.documentElement.dataset.frameless = '1';
    return () => {
      delete document.documentElement.dataset.frameless;
    };
  }, [enabled]);

  useEffect(() => {
    if (!enabled) return undefined;
    let active = true;
    let rafId = 0;

    const syncState = () => {
      Promise.resolve(winApi.state?.()).then(res => {
        if (active && res && typeof res.maximized === 'boolean') {
          setMaximized(res.maximized);
        }
      }).catch(() => {});
    };

    const onResize = () => {
      if (typeof cancelAnimationFrame === 'function' && rafId) cancelAnimationFrame(rafId);
      if (typeof requestAnimationFrame === 'function') {
        rafId = requestAnimationFrame(() => {
          rafId = 0;
          syncState();
        });
      } else {
        syncState();
      }
    };

    syncState();
    window.addEventListener?.('resize', onResize);
    return () => {
      active = false;
      if (typeof cancelAnimationFrame === 'function' && rafId) cancelAnimationFrame(rafId);
      window.removeEventListener?.('resize', onResize);
    };
  }, [enabled, winApi]);

  if (!enabled) return null;

  const handleMinimize = () => {
    void Promise.resolve(winApi.minimize?.()).catch(() => {});
  };

  const handleToggleMaximize = () => {
    void Promise.resolve(winApi.toggleMaximize?.()).then(res => {
      if (res && typeof res.maximized === 'boolean') {
        setMaximized(res.maximized);
      }
    }).catch(() => {});
  };

  const handleClose = () => {
    void Promise.resolve(winApi.close?.()).catch(() => {});
  };

  return (
    <>
      <div className="frameless-drag-bar" aria-hidden="true" />
      <div className="frameless-window-clasp" role="group" aria-label="窗口控制">
        <button
          type="button"
          className="frameless-clasp-btn"
          onClick={handleMinimize}
          aria-label="最小化窗口"
          title="最小化"
        >
          <svg viewBox="0 0 10 10" fill="none" aria-hidden="true">
            <line x1="1" y1="5.5" x2="9" y2="5.5" stroke="currentColor" strokeWidth="1.2" shapeRendering="crispEdges" />
          </svg>
        </button>
        <button
          type="button"
          className="frameless-clasp-btn"
          onClick={handleToggleMaximize}
          aria-label={maximized ? '向下还原窗口' : '最大化窗口'}
          title={maximized ? '向下还原' : '最大化'}
        >
          <svg viewBox="0 0 10 10" fill="none" aria-hidden="true">
            {maximized ? (
              <>
                <rect x="1.5" y="3" width="5.5" height="5.5" stroke="currentColor" strokeWidth="1.15" shapeRendering="crispEdges" />
                <path d="M3.2 3 V1.5 H8.5 V6.8 H7" stroke="currentColor" strokeWidth="1.1" shapeRendering="crispEdges" />
              </>
            ) : (
              <rect x="1.5" y="1.5" width="7" height="7" stroke="currentColor" strokeWidth="1.2" shapeRendering="crispEdges" />
            )}
          </svg>
        </button>
        <button
          type="button"
          className="frameless-clasp-btn is-close"
          onClick={handleClose}
          aria-label="关闭窗口"
          title="关闭"
        >
          <svg viewBox="0 0 10 10" fill="none" aria-hidden="true">
            <path d="M1.8 1.8 L8.2 8.2 M8.2 1.8 L1.8 8.2" stroke="currentColor" strokeWidth="1.25" />
          </svg>
        </button>
      </div>
    </>
  );
}
