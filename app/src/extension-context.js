import { checked } from './operation-result.js';

const JOB = /^\/speech\/jobs\/([0-9a-f]{32})(\/cancel)?$/;
const AUDIO = /^\/speech\/audio\/[0-9a-f]{32}$/;
const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const invalid = () => Object.assign(new Error('请使用小剧场提供的朗读与原任务入口。'), { code: 'EXTENSION_SPEECH_VALIDATION' });

// Keep the existing ReadAloud signatures without exposing the game client or an
// arbitrary host route. The typed IPC performs model-setting sync before start.
export function createExtensionSpeechContext({ extensionId, host, requestAudio }) {
  const speech = async input => checked(await host.extensions.speech({ extension_id: extensionId, ...input }));
  return Object.freeze({
    request(route, body) {
      if (route === '/speech/jobs' && object(body)) return speech({ action: 'start', payload: body });
      const match = typeof route === 'string' ? JOB.exec(route) : null;
      if (match && !match[2] && body === undefined) return speech({ action: 'status', job_id: match[1] });
      if (match?.[2] && object(body) && Object.keys(body).length === 0) return speech({ action: 'cancel', job_id: match[1] });
      return Promise.reject(invalid());
    },
    async requestAudio(route, options = {}) {
      if (typeof route !== 'string' || !AUDIO.test(route) || !object(options)
        || Object.keys(options).some(key => !['signal', 'timeout'].includes(key))) throw invalid();
      const catalog = checked(await host.extensions.catalog());
      if (!catalog.extensions?.some(item => item.id === extensionId && item.current.available)) throw Object.assign(new Error('这个拓展当前未接入；请查看拓展管理。'), { code: 'EXTENSION_UNAVAILABLE' });
      return requestAudio(route, { signal: options.signal,
        ...(Number.isFinite(options.timeout) && options.timeout > 0 ? { timeout: Math.min(options.timeout, 30000) } : {}) });
    },
  });
}
