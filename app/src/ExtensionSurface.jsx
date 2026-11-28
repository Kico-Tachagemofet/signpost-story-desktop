import React, { useEffect, useMemo, useState } from 'react';
import { operationError } from './operation-result.js';
import { createExtensionSpeechContext } from './extension-context.js';

class ExtensionBoundary extends React.Component {
  state = { error: null };
  static getDerivedStateFromError(error) { return { error }; }
  render() { return this.state.error ? <p className="notice error-message" role="alert">这一页未能显示：{operationError(this.state.error)}。可关闭后重新打开。</p> : this.props.children; }
}

export function ExtensionSurface({ descriptor, context, host, client }) {
  const [loaded, setLoaded] = useState({ component: null, error: null });
  const invoke = useMemo(() => (method, payload) => host.extensions.invoke({ extension_id: descriptor.extension_id, method, payload }), [host, descriptor.extension_id]);
  const speech = useMemo(() => createExtensionSpeechContext({ extensionId: descriptor.extension_id, host,
    requestAudio: (route, options) => client.requestAudio(route, options) }), [host, client, descriptor.extension_id]);
  const props = { ...context, invoke, ...speech };
  useEffect(() => {
    let live = true; setLoaded({ component: null, error: null });
    const links = (descriptor.css || []).map(href => { const link = document.createElement('link'); link.rel = 'stylesheet'; link.href = href; document.head.append(link); return link; });
    import(/* @vite-ignore */ descriptor.entry).then(module => {
      if (typeof module.default !== 'function') throw new Error('拓展页面缺少组件入口。');
      if (live) setLoaded({ component: module.default, error: null });
    }).catch(error => { if (live) setLoaded({ component: null, error }); });
    return () => { live = false; links.forEach(link => link.remove()); };
  }, [descriptor.entry, JSON.stringify(descriptor.css)]);
  if (loaded.error) return <p className="notice error-message" role="alert">拓展页面暂未打开：{operationError(loaded.error)}。请查看拓展管理。</p>;
  if (!loaded.component) return <p className="loading-message" role="status">正在打开拓展页面…</p>;
  const Component = loaded.component;
  return <ExtensionBoundary key={descriptor.entry}><Component context={props} /></ExtensionBoundary>;
}
