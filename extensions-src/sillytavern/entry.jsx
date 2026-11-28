import React, { useMemo, useRef } from 'react';
import { SillyTavernPanel } from '../../app/src/sillytavern/SillyTavernPanel.jsx';
import { SillyTavernController } from '../../app/src/sillytavern-controller.js';

export default function SillyTavernExtension({ context }) {
  const current = useRef(context); current.current = context;
  const controller = useMemo(() => new SillyTavernController({
    catalog: () => current.current.invoke('catalog'),
    chooseFile: payload => current.current.invoke('chooseFile', payload),
    stSources: () => current.current.invoke('stSources'),
    stRoot: () => current.current.invoke('stRoot'),
    operate: payload => current.current.invoke('operate', payload),
  }), []);
  return <SillyTavernPanel controller={controller} onOpenSettings={context.onOpenSettings}
    request={context.request} requestAudio={context.requestAudio} />;
}
