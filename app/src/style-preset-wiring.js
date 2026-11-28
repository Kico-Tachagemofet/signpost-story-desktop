import { createStylePresetsApi, createPromptToolboxApi } from './style-presets.js';

// Global personal presets use the existing authenticated Host HTTP transport.
// No model calls, credentials or filesystem interfaces are added here.
export function bindStylePresetsApi(client) {
  return createStylePresetsApi(async ({ method, path, body }) => {
    const endpoint = client.getSnapshot().endpoint;
    try {
      if (!['GET', 'POST'].includes(method)) throw new Error('预设接口方法尚未支持。');
      const value = await client.request(path, method === 'GET' ? undefined : body, { endpoint });
      const current = client.getSnapshot().endpoint;
      if (current.status !== 'ready' || endpoint.port !== current.port || endpoint.token !== current.token) {
        const error = new Error('宿主连接已变化，保留原操作编号后查询；不会自动重新保存。');
        error.code = 'PRESET_HOST_CHANGED'; throw error;
      }
      return value;
    } catch (problem) {
      const error = new Error(problem.detail || problem.data?.detail || problem.message || '预设操作尚未确认。');
      error.code = problem.code || problem.data?.code || 'PRESET_REQUEST_FAILED';
      error.detail = error.message;
      error.current_version = problem.current_version ?? problem.data?.current_version;
      throw error;
    }
  });
}

// This transport belongs to the Host captured when the editor was opened.
// An old receipt stays with its original editor, even if the current UI changes scope.
export function bindPromptToolboxApi(client, endpoint = client.getSnapshot().endpoint) {
  const originalEndpoint = { ...endpoint };
  const api = createPromptToolboxApi(async ({ method, path, body }) => {
    try {
      return await client.request(path, method === 'GET' ? undefined : body, { endpoint: originalEndpoint });
    } catch (problem) {
      const detail = problem.data?.error || problem.data || problem;
      const error = new Error(problem.detail || detail.detail || detail.message || problem.message || '工具箱操作尚未确认。');
      error.code = problem.code || detail.code;
      error.status = problem.status || problem.http_status || detail.http_status;
      error.current_version = problem.current_version ?? detail.current_version;
      error.result_status = problem.result_status || detail.result_status;
      throw error;
    }
  });
  return Object.assign(api, {
    isCurrentHost(snapshot) {
      const current = snapshot?.endpoint;
      return current?.status === 'ready' && originalEndpoint.port === current.port && originalEndpoint.token === current.token;
    },
  });
}

// One pending leave owns its continuation. Another close/tab action cannot
// reuse the same confirmation and accidentally execute a second navigation.
export function createModalLeaveGate() {
  let guard = null, pending = false;
  return {
    register(value) { guard = typeof value === 'function' ? value : null; },
    async leave(action) {
      if (pending) return false;
      pending = true;
      try {
        if (guard && await guard() !== true) return false;
        action?.(); return true;
      } finally { pending = false; }
    },
  };
}
