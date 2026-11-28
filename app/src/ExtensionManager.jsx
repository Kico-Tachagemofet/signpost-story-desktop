import React, { useEffect, useState } from 'react';
import { checked, operationError } from './operation-result.js';

const storageLabel = mode => ({ legacy_json: '旧版 JSON 存档（可升级）', sqlite: 'SQLite 数据库（已就绪）', empty: '全新空白库' })[mode] || mode;

function extensionStatusBadge(item) {
  if (item.restart_required) {
    const nextAction = !item.target?.installed ? '待移除' : item.target.enabled ? '待启用' : '待停用';
    return { label: `重启后生效 · ${nextAction}`, className: 'is-restart' };
  }
  if (item.current?.available) return { label: '运行中', className: 'is-running' };
  if (item.current?.active) return { label: '需要检查', className: 'is-warn' };
  return { label: '已停用', className: 'is-idle' };
}

export function ExtensionManager({ host, onChange }) {
  const [catalog, setCatalog] = useState(null), [preview, setPreview] = useState(null), [busy, setBusy] = useState(false), [error, setError] = useState(''), [notice, setNotice] = useState('');
  const [maintenance, setMaintenance] = useState({}), [confirmMigration, setConfirmMigration] = useState(null);

  const refresh = async () => {
    if (!host?.extensions?.catalog) return null;
    const value = checked(await host.extensions.catalog());
    setCatalog(value); onChange?.(value); return value;
  };

  useEffect(() => {
    if (!host?.extensions?.catalog) return undefined;
    let live = true;
    host.extensions.catalog().then(checked).then(value => { if (live) { setCatalog(value); onChange?.(value); } }).catch(failure => { if (live) setError(operationError(failure)); });
    return () => { live = false; };
  }, [host]);

  const perform = async (action, message = '设置已保存，关闭并重新打开应用后生效。') => {
    if (busy) return;
    setBusy(true); setError(''); setNotice('');
    try { const value = checked(await action()); if (!value?.cancelled) { await refresh(); setNotice(message); } }
    catch (failure) { setError(operationError(failure)); }
    finally { setBusy(false); }
  };

  const choose = async () => {
    if (busy || !host?.extensions?.previewInstall) return;
    setBusy(true); setError('');
    try { const value = checked(await host.extensions.previewInstall()); if (!value.cancelled) setPreview(value); }
    catch (failure) { setError(operationError(failure)); }
    finally { setBusy(false); }
  };

  const maintain = (item, action) => perform(async () => {
    const value = checked(await host.extensions.maintain({ extension_id: item.id, action,
      ...(action === 'migrate' ? { confirm: true } : {}) }));
    setMaintenance(old => ({ ...old, [item.id]: value }));
    setConfirmMigration(null);
    return value;
  }, action === 'migrate' ? '旧档升级完成，请关闭并重开应用以启用。' : '存储诊断已刷新。');

  if (!host?.extensions?.catalog) {
    return <section className="extension-manager" aria-label="拓展管理">
      <p className="field-note">当前运行环境暂未开启拓展管理接口。</p>
    </section>;
  }

  return <section className="extension-manager" aria-label="拓展管理">
    <header className="extension-head">
      <div>
        <h3 className="settings-section-title">拓展管理</h3>
        <p className="field-note">安装或启停本地拓展包（ZIP）。安装、启停与移除会在下次启动应用时生效，已有游戏与角色资料会自动保留。</p>
      </div>
      <div className="extension-head-actions">
        <button type="button" className="button primary" disabled={busy} onClick={choose}>{busy ? '处理中…' : '安装拓展包 (ZIP)…'}</button>
        <button type="button" className="button" disabled={busy} onClick={() => perform(refresh, '拓展列表已刷新。')}>刷新状态</button>
      </div>
    </header>

    {error && <p className="notice error-message" role="alert">{error}</p>}
    {notice && <p className="notice" role="status">{notice}</p>}
    {catalog?.restart_required && <p className="notice" role="status">有拓展变更将在下次重启应用后生效。</p>}

    {preview && (
      <section className="extension-preview-card" aria-label="安装预览">
        <div className="extension-card-top">
          <div>
            <h4>准备安装：{preview.manifest.name}</h4>
            <span className="extension-version-pill">v{preview.manifest.version}</span>
          </div>
        </div>
        <p className="field-note">
          功能入口：{preview.manifest.views.map(view => view.label).join('、') || '后台拓展服务'} · 共 {preview.file_count} 个文件（{(preview.bytes / 1048576).toFixed(1)} MB）。安装后需重开应用生效。
        </p>
        <div className="row wrap">
          <button type="button" className="button" disabled={busy} onClick={() => setPreview(null)}>取消</button>
          <button type="button" className="button primary" disabled={busy} onClick={() => perform(async () => {
            const value = await host.extensions.install({ preview_id: preview.preview_id, confirm: true });
            checked(value); setPreview(null); return value;
          })}>确认安装（重启后启用）</button>
        </div>
      </section>
    )}

    {!catalog && !error && <p className="field-note" role="status">正在读取已安装的拓展…</p>}
    {catalog && !catalog.extensions.length && <p className="field-note">暂未安装任何额外拓展。故事手札、小剧场与占卜侧栏均可直接使用。</p>}
    {catalog?.errors?.filter(item => !item.id).map((item, index) => <p className="notice error-message" role="alert" key={index}>{item.detail}</p>)}

    <div className="extension-card-list">
      {catalog?.extensions.map(item => {
        const storage = maintenance[item.id];
        const canMaintain = Boolean(item.current?.maintenance?.available);
        const actions = item.current?.maintenance?.actions || [];
        const badge = extensionStatusBadge(item);
        const version = item.current?.version || item.target?.version || '';
        const viewLabels = (item.current?.views || []).map(v => v.label).filter(Boolean);

        return <article className="extension-card" key={item.id}>
          <div className="extension-card-top">
            <div className="extension-card-title">
              <h4>{item.name}</h4>
              {version && <span className="extension-version-pill">v{version}</span>}
              <span className={'extension-badge ' + badge.className}>{badge.label}</span>
            </div>
            {item.target?.installed && (
              <div className="extension-card-actions">
                <button type="button" className="button small" disabled={busy}
                  onClick={() => perform(() => host.extensions.setEnabled({ extension_id: item.id, enabled: !item.target.enabled }))}>
                  {item.target.enabled ? '停用' : '启用'}
                </button>
                <button type="button" className="text-button" disabled={busy}
                  onClick={() => perform(() => host.extensions.remove({ extension_id: item.id }))}>
                  移除拓展
                </button>
              </div>
            )}
          </div>

          {viewLabels.length > 0 && <p className="extension-card-meta">提供页面：{viewLabels.join('、')}</p>}
          {item.current?.error && <p className="notice error-message" role="alert">{item.current.error.detail}</p>}

          {(canMaintain && actions.includes('status') || item.data_roots?.length > 0) && (
            <details className="extension-advanced" open={Boolean(storage?.migration_required)}>
              <summary>高级存储诊断与旧档升级{storage?.migration_required ? '（有可升级旧档）' : ''}</summary>
              <div className="extension-advanced-body">
                {item.data_roots?.length > 0 && (
                  <p className="extension-adv-line">本地数据目录：{item.data_roots.map(name => `data/${name}`).join('、')}（移除拓展时仍会保留）</p>
                )}
                {canMaintain && actions.includes('status') && (
                  <div className="extension-maintenance" aria-label={`${item.name}存储维护`}>
                    <button type="button" className="button small" disabled={busy} onClick={() => maintain(item, 'status')}>检查存储与旧档状态</button>
                    {storage && <>
                      <dl className="extension-storage-dl">
                        <dt>当前存储</dt><dd>{storageLabel(storage.storage_mode)}</dd>
                        {storage.backup_path && <><dt>原件备份</dt><dd>{storage.backup_path}</dd></>}
                        {storage.verification?.round_trip_equal === true && <><dt>完整对象全等核对</dt><dd>通过</dd></>}
                        {storage.verification?.legacy_unchanged === true && <><dt>原 JSON</dt><dd>保持原样</dd></>}
                        {storage.verification?.ok === true && <><dt>数据库完整性</dt><dd>通过</dd></>}
                      </dl>
                      {storage.detail && <p className="extension-adv-line">{storage.detail}</p>}
                      {(storage.restart_required || storage.storage_mode === 'sqlite' && !item.current.available) && (
                        <p className="notice" role="status">数据库已就绪，重开应用后即可正常使用。</p>
                      )}
                      {storage.migration_required && actions.includes('migrate') && (confirmMigration === item.id
                        ? <div className="extension-migration-confirm" role="group" aria-label="确认存储迁移">
                          <p>将自动备份旧版 JSON 存档并升级至 SQLite，完成后需重新启动应用。</p>
                          <div className="row wrap">
                            <button type="button" className="button small" disabled={busy} onClick={() => setConfirmMigration(null)}>暂不升级</button>
                            <button type="button" className="button primary small" disabled={busy} onClick={() => maintain(item, 'migrate')}>确认升级旧档</button>
                          </div>
                        </div>
                        : <button type="button" className="button primary small" disabled={busy} onClick={() => setConfirmMigration(item.id)}>升级旧存档…</button>)}
                    </>}
                  </div>
                )}
              </div>
            </details>
          )}
        </article>;
      })}
    </div>
  </section>;
}
