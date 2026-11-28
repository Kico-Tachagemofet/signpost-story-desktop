const ReactDOMClient = globalThis.__storyExtensionRuntime?.ReactDOMClient;
if (!ReactDOMClient) throw new Error('拓展界面尚未连接宿主 ReactDOMClient runtime。');
export default ReactDOMClient;
export const { createRoot } = ReactDOMClient;
