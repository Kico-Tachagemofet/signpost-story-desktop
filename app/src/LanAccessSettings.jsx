import React, { useCallback, useEffect, useState } from 'react';

function friendlyError(result, fallback) {
  return result?.detail || result?.error?.detail || result?.message || fallback;
}

function adapterTag(item) {
  if (String(item?.address || '').startsWith('100.')) return '（虚拟网卡 / Tailscale 组网）';
  if (item?.virtual) return '（虚拟网卡）';
  return '';
}

function QrCodeBox({ qr, label, size = 164 }) {
  if (!qr?.viewBox || !qr?.path) return null;
  return (
    <div className="lan-qr-frame">
      <svg
        className="lan-qr-svg"
        width={size}
        height={size}
        viewBox={qr.viewBox}
        role="img"
        aria-label={label}
        shapeRendering="crispEdges"
      >
        <rect width="100%" height="100%" fill="#ffffff" />
        <path d={qr.path} fill="#11171a" />
      </svg>
    </div>
  );
}

export function LanAccessSettings({ host, notify, disabled = false }) {
  const [lanState, setLanState] = useState(null);
  const [selectedAddress, setSelectedAddress] = useState('');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [tunnelConnecting, setTunnelConnecting] = useState(false);
  const [keepAwakeBusy, setKeepAwakeBusy] = useState(false);
  const [statusMessage, setStatusMessage] = useState('');
  const [errorMessage, setErrorMessage] = useState('');

  const isRemote = Boolean(host?.lan?.isRemoteClient || !host?.lan?.get || !host?.lan?.setEnabled);

  const applyState = useCallback(next => {
    setLanState(next);
    const list = Array.isArray(next?.candidates) ? next.candidates : [];
    setSelectedAddress(prev => (prev && list.some(item => item.address === prev) ? prev : (list[0]?.address || '')));
  }, []);

  const refresh = useCallback(async ({ silent = false } = {}) => {
    if (isRemote) {
      setLoading(false);
      return;
    }
    if (!silent) {
      setLoading(true);
      setErrorMessage('');
    }
    try {
      const result = await host.lan.get();
      if (result?.ok === false) {
        setErrorMessage(friendlyError(result, '暂未读取到手机访问状态。'));
      } else {
        applyState(result);
        if (result?.error?.detail) setErrorMessage(result.error.detail);
      }
    } catch (error) {
      setErrorMessage(error?.message || '暂未读取到手机访问状态。');
    } finally {
      setLoading(false);
    }
  }, [host, isRemote, applyState]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const shouldPoll = Boolean(!isRemote && (lanState?.enabled || tunnelConnecting || lanState?.tunnel?.status === 'starting'));
  useEffect(() => {
    if (!shouldPoll || typeof globalThis.setInterval !== 'function') return undefined;
    const timer = globalThis.setInterval(() => {
      void refresh({ silent: true });
    }, 4000);
    timer?.unref?.();
    return () => {
      globalThis.clearInterval?.(timer);
    };
  }, [shouldPoll, refresh]);

  if (isRemote) {
    return (
      <section className="lan-access-card" aria-label="手机访问">
        <h3>手机访问</h3>
        <p className="field-note">当前正通过手机浏览器连接电脑端手札；查看二维码、开关远程隧道、防休眠或重新生成口令请在电脑端窗口「设置 → 手机访问」中操作。</p>
      </section>
    );
  }

  const candidates = Array.isArray(lanState?.candidates) ? lanState.candidates : [];
  const activeCandidate = candidates.find(item => item.address === selectedAddress) || candidates[0] || null;
  const displayUrl = activeCandidate?.url || lanState?.primaryUrl || '';
  const activeLanQr = activeCandidate?.qr || lanState?.primaryQr || null;

  const tunnel = lanState?.tunnel || null;
  const tunnelStatus = tunnel?.status || 'stopped';
  const tunnelUrl = tunnel?.url || '';
  const isTunnelStarting = tunnelConnecting || tunnelStatus === 'starting';
  const tunnelErrorText = tunnel?.error?.detail || (typeof tunnel?.error === 'string' ? tunnel.error : '');

  const toggleEnabled = async enabled => {
    if (busy || isTunnelStarting || disabled) return;
    setBusy(true);
    setStatusMessage('');
    setErrorMessage('');
    try {
      const result = await host.lan.setEnabled({ enabled });
      if (result?.candidates !== undefined) applyState(result);
      if (result?.ok === false) {
        setErrorMessage(friendlyError(result, enabled ? '开启手机访问未成功。' : '关闭手机访问未成功。'));
      } else {
        const msg = enabled ? '已开启同 Wi-Fi 手机访问。' : '已关闭手机访问，已连接设备将无法继续访问。';
        setStatusMessage(msg);
        notify?.(msg);
      }
    } catch (error) {
      setErrorMessage(error?.message || '操作未完成，请稍后重试。');
    } finally {
      setBusy(false);
    }
  };

  const toggleTunnel = async enabled => {
    if (disabled || typeof host?.lan?.setTunnel !== 'function') return;
    if (enabled && (busy || isTunnelStarting)) return;
    setStatusMessage('');
    setErrorMessage('');

    if (!enabled) {
      setTunnelConnecting(false);
      setBusy(true);
      try {
        const result = await host.lan.setTunnel({ enabled: false });
        if (result?.candidates !== undefined) applyState(result);
        if (result?.ok === false) {
          setErrorMessage(friendlyError(result, '关闭远程隧道未成功。'));
        } else {
          const msg = '已关闭远程隧道，外网连接已立即断开。';
          setStatusMessage(msg);
          notify?.('已关闭远程隧道');
        }
      } catch (error) {
        setErrorMessage(error?.message || '关闭远程隧道未成功。');
      } finally {
        setBusy(false);
      }
      return;
    }

    setTunnelConnecting(true);
    try {
      const result = await host.lan.setTunnel({ enabled: true });
      if (result?.candidates !== undefined) applyState(result);
      if (result?.cancelled) return;
      if (result?.ok === false) {
        if (!result?.tunnel?.error?.detail) {
          setErrorMessage(friendlyError(result, '开启远程隧道未成功。'));
        }
      } else {
        const msg = '远程 HTTPS 加密隧道已就绪，出门前用手机相机扫一次即可记住登录。';
        setStatusMessage(msg);
        notify?.('远程 HTTPS 隧道已开启');
      }
    } catch (error) {
      setErrorMessage(error?.message || '开启远程隧道未成功，请稍后重试。');
    } finally {
      setTunnelConnecting(false);
    }
  };

  const toggleKeepAwake = async nextKeepAwake => {
    if (busy || keepAwakeBusy || disabled || typeof host?.lan?.setKeepAwake !== 'function') return;
    setKeepAwakeBusy(true);
    setStatusMessage('');
    setErrorMessage('');
    try {
      const result = await host.lan.setKeepAwake({ keepAwake: Boolean(nextKeepAwake) });
      if (result?.candidates !== undefined) applyState(result);
      if (result?.ok === false) {
        setErrorMessage(friendlyError(result, '更新离家防休眠设置未成功。'));
      } else {
        const msg = nextKeepAwake
          ? '已开启离家防自动睡眠（电脑不自动休眠，显示器仍可正常息屏）。'
          : '已恢复系统默认睡眠策略。';
        setStatusMessage(msg);
        notify?.(nextKeepAwake ? '离家防休眠已开启' : '离家防休眠已关闭');
      }
    } catch (error) {
      setErrorMessage(error?.message || '更新离家防休眠设置未成功。');
    } finally {
      setKeepAwakeBusy(false);
    }
  };

  const regenerate = async () => {
    if (busy || disabled) return;
    setBusy(true);
    setStatusMessage('');
    setErrorMessage('');
    try {
      const result = await host.lan.regenerate();
      if (result?.candidates !== undefined) applyState(result);
      if (result?.ok === false) {
        setErrorMessage(friendlyError(result, '重新生成口令未成功。'));
      } else {
        const msg = '已重新生成口令，旧链接与已记住设备均已作废。';
        setStatusMessage(msg);
        notify?.('已重新生成手机访问口令');
      }
    } catch (error) {
      setErrorMessage(error?.message || '重新生成口令未成功。');
    } finally {
      setBusy(false);
    }
  };

  const copyText = async (targetUrl, statusText, notifyText) => {
    if (!targetUrl) return;
    setErrorMessage('');
    try {
      let copied = false;
      if (typeof host?.clipboard?.writeText === 'function') {
        const res = await host.clipboard.writeText(targetUrl);
        copied = res?.ok !== false;
      } else if (globalThis.navigator?.clipboard?.writeText) {
        await globalThis.navigator.clipboard.writeText(targetUrl);
        copied = true;
      }
      if (copied) {
        setStatusMessage(statusText);
        notify?.(notifyText);
      } else {
        setErrorMessage('暂时未能写入剪贴板，请直接点击链接框全选复制。');
      }
    } catch {
      setErrorMessage('暂时未能写入剪贴板，请直接点击链接框全选复制。');
    }
  };

  return (
    <section className="lan-access-card" aria-label="手机访问">
      <h3>手机访问</h3>
      {loading && !lanState ? <p role="status">正在读取手机访问状态…</p> : null}

      {lanState ? (
        <>
          <div className="lan-subcard lan-tunnel-card">
            <div className="lan-subcard-head">
              <h4>出门远程访问（HTTPS 加密隧道）</h4>
              {tunnelStatus === 'running' ? (
                <span className="lan-badge is-running" role="status">远程隧道已就绪（HTTPS）</span>
              ) : isTunnelStarting ? (
                <span className="lan-badge is-starting" role="status">正在建立加密隧道…</span>
              ) : null}
            </div>

            {tunnelStatus === 'running' ? (
              <div className="lan-tunnel-active">
                {tunnelUrl ? (
                  <input
                    type="text"
                    readOnly
                    className="lan-url-field lan-tunnel-url-field"
                    aria-label="远程访问链接"
                    value={tunnelUrl}
                    onClick={event => event.currentTarget.select()}
                    onFocus={event => event.currentTarget.select()}
                  />
                ) : null}

                <div className="lan-action-row">
                  <button
                    type="button"
                    className="button primary"
                    disabled={busy || disabled || !tunnelUrl}
                    onClick={() => void copyText(tunnelUrl, '远程链接已复制', '远程访问链接已复制')}
                  >
                    复制远程链接
                  </button>
                  <button
                    type="button"
                    className="button small lan-disable-btn"
                    disabled={busy || disabled}
                    onClick={() => void toggleTunnel(false)}
                  >
                    关闭远程隧道
                  </button>
                </div>

                <div className="lan-tunnel-qr-row">
                  <QrCodeBox qr={tunnel?.qr} label="远程 HTTPS 隧道扫码二维码" size={164} />
                  <div className="lan-tunnel-notes">
                    <p className="lan-intro">出门前用手机相机扫一下打开，浏览器会自动记住登录状态；上班用 5G 或公司 Wi-Fi 直接刷新就能玩小剧场，无需装 App、不占手机 VPN。</p>
                    <p className="field-note lan-hint">每次重开隧道会换新临时域名；关闭隧道或重新生成口令会立即断开外网连接。</p>
                  </div>
                </div>
              </div>
            ) : (
              <div className="lan-tunnel-off">
                <p className="field-note">出门在外用手机 5G 或公司 Wi-Fi 继续当前小剧场；无需装组网 App、不占手机 VPN，一键建立受口令保护的临时 HTTPS 加密隧道。</p>
                {lanState.encryptionAvailable === false && (
                  <p className="field-error" role="alert">当前系统加密暂不可用，无法安全保存手机访问口令。</p>
                )}
                <div className="lan-action-row">
                  {isTunnelStarting ? (
                    <>
                      <button type="button" className="button primary" disabled>
                        正在连接加密隧道…
                      </button>
                      <button
                        type="button"
                        className="button small"
                        disabled={disabled}
                        onClick={() => void toggleTunnel(false)}
                      >
                        取消连接
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      className="button primary"
                      disabled={busy || disabled || lanState.encryptionAvailable === false || typeof host?.lan?.setTunnel !== 'function'}
                      onClick={() => void toggleTunnel(true)}
                    >
                      开启远程 HTTPS 隧道
                    </button>
                  )}
                </div>
              </div>
            )}

            {tunnelErrorText ? <p className="field-error" role="alert">{tunnelErrorText}</p> : null}
          </div>

          <div className="lan-subcard lan-keepawake-card">
            <div className="lan-keepawake-row">
              <label className="lan-keepawake-label">
                <input
                  type="checkbox"
                  checked={Boolean(lanState.keepAwake)}
                  disabled={busy || keepAwakeBusy || disabled || typeof host?.lan?.setKeepAwake !== 'function'}
                  onChange={event => void toggleKeepAwake(event.target.checked)}
                />
                <span>保持电脑不自动睡眠（离家远程不断网，显示器仍可正常息屏）</span>
              </label>
              {lanState.keepAwakeActive ? (
                <span className="lan-badge is-awake" role="status">防休眠生效中</span>
              ) : null}
            </div>
            {lanState.keepAwake && !lanState.keepAwakeActive ? (
              <p className="field-note lan-hint">开启远程隧道或同 Wi-Fi 访问后将自动保持唤醒，关闭监听后自动恢复。</p>
            ) : null}
          </div>

          <div className="lan-subcard lan-wifi-card">
            <div className="lan-subcard-head">
              <h4>同 Wi-Fi 局域网访问</h4>
              {lanState.enabled && lanState.listening ? (
                <span className="lan-badge is-local" role="status">局域网监听中</span>
              ) : null}
            </div>

            {!lanState.enabled ? (
              <div className="lan-access-off">
                <p className="field-note">在家连同一个 Wi-Fi 时，用专属口令链接或扫码打开即可继续手札（打开一次就会记住，之后不用再带口令）。</p>
                {lanState.encryptionAvailable === false && (
                  <p className="field-error" role="alert">当前系统加密暂不可用，无法安全保存手机访问口令。</p>
                )}
                <div className="lan-action-row">
                  <button
                    type="button"
                    className="button"
                    disabled={busy || isTunnelStarting || disabled || lanState.encryptionAvailable === false}
                    onClick={() => void toggleEnabled(true)}
                  >
                    开启手机访问
                  </button>
                </div>
              </div>
            ) : (
              <div className="lan-access-on">
                <p className="lan-intro">手机连同一个 Wi-Fi，用这个链接打开（打开一次就会记住，之后不用再带口令）：</p>
                {displayUrl ? (
                  <input
                    type="text"
                    readOnly
                    className="lan-url-field"
                    aria-label="手机访问链接"
                    value={displayUrl}
                    onClick={event => event.currentTarget.select()}
                    onFocus={event => event.currentTarget.select()}
                  />
                ) : (
                  <div className="notice" role="status">
                    <p>当前未检测到可用的局域网 IPv4 地址，请确认电脑已连接 Wi-Fi 或有线局域网。</p>
                    <button type="button" className="button small" disabled={busy || disabled} onClick={() => void refresh({ silent: true })}>刷新地址</button>
                  </div>
                )}

                <div className="lan-action-row">
                  <button
                    type="button"
                    className="button"
                    disabled={busy || disabled || !displayUrl}
                    onClick={() => void copyText(displayUrl, '链接已复制', '手机访问链接已复制')}
                  >
                    复制链接
                  </button>
                  <button type="button" className="button" disabled={busy || disabled} onClick={() => void regenerate()}>
                    重新生成口令
                  </button>
                  <button type="button" className="text-button lan-refresh-btn" disabled={busy || disabled} onClick={() => void refresh({ silent: true })}>
                    刷新地址
                  </button>
                  <button type="button" className="button small lan-disable-btn" disabled={busy || isTunnelStarting || disabled} onClick={() => void toggleEnabled(false)}>
                    关闭手机访问
                  </button>
                </div>

                <p className="field-note lan-hint">「重新生成口令」用在链接发错了人的时候：旧链接全部作废，手机要用新链接重新打开一次。</p>

                {activeLanQr && (
                  <details className="lan-qr-fold">
                    <summary>展开同 Wi-Fi 扫码二维码</summary>
                    <div className="lan-qr-fold-body">
                      <QrCodeBox qr={activeLanQr} label="同 Wi-Fi 手机访问二维码" size={164} />
                      <p className="field-note lan-hint">手机连同一家庭 Wi-Fi 时相机扫码即可打开并记住登录状态。</p>
                    </div>
                  </details>
                )}

                {candidates.length > 1 && (
                  <details className="lan-candidates">
                    <summary>切换局域网网卡地址（当前共 {candidates.length} 个）</summary>
                    <ul>
                      {candidates.map(item => (
                        <li key={item.address}>
                          <button
                            type="button"
                            className={`text-button${activeCandidate?.address === item.address ? ' is-selected' : ''}`}
                            onClick={() => { setSelectedAddress(item.address); setStatusMessage(''); }}
                          >
                            <span>{item.address}:{lanState.port}</span>
                            <small>{item.name}{adapterTag(item)}</small>
                          </button>
                        </li>
                      ))}
                    </ul>
                  </details>
                )}
              </div>
            )}
          </div>
        </>
      ) : null}

      {statusMessage && <p className="notice" role="status">{statusMessage}</p>}
      {errorMessage && <p className="field-error" role="alert">{errorMessage}</p>}
    </section>
  );
}
