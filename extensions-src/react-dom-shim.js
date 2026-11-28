const ReactDOM = globalThis.__storyExtensionRuntime?.ReactDOM;
if (!ReactDOM) throw new Error('拓展界面尚未连接宿主 ReactDOM runtime。');
export default ReactDOM;
export const { createPortal } = ReactDOM;
