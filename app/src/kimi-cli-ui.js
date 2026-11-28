import { catalogBindingMatches } from './model-connection.js';

export const catalogUnsettled = state => Boolean(state.ticket && !['settled', 'local_cancelled', 'not_found'].includes(state.phase));
const slots = new WeakMap();
const unavailableHost = {};
const issue = value => ({ code: value?.code || value?.error?.code || (typeof value?.error === 'string' ? value.error : null),
  detail: value?.detail || value?.error?.detail || value?.message || '原目录结果尚未确认，请查询原编号。' });

// In-memory public tickets survive closing/reopening Settings. Construction,
// subscription, query, cancellation and draft edits never start a new CLI read.
export function kimiCatalogSlot(host, identity) {
  if (!host || !['object', 'function'].includes(typeof host)) host = unavailableHost;
  let byIdentity = slots.get(host);
  if (!byIdentity) { byIdentity = new Map(); slots.set(host, byIdentity); }
  if (byIdentity.has(identity)) return byIdentity.get(identity);
  const listeners = new Set(); let postPromise = null, queryPromise = null, cancelPromise = null;
  let snapshot = { ticket: null, phase: 'idle', result: null, error: null, postActive: false, querying: false, cancelling: false, cancellation: null, history: [] };
  const patch = values => { snapshot = { ...snapshot, ...values }; listeners.forEach(listener => listener()); };
  const accept = (value, ticket) => {
    if (value?.ok === false) throw issue(value);
    if (value?.request_id !== ticket.request_id || !['available', 'unsupported', 'failed'].includes(value.status) || !catalogBindingMatches(ticket.input, value.binding)) throw { code: 'CATALOG_BINDING_MISMATCH', detail: '目录回执不对应原连接，保留原编号查询。' };
    const result = { ...value, models: (Array.isArray(value.models) ? value.models : []).filter(row => typeof row?.id === 'string' && row.id && typeof row.label === 'string') };
    patch({ ticket, phase: 'settled', result, error: null }); return result;
  };
  const api = {
    subscribe(callback) { listeners.add(callback); return () => listeners.delete(callback); },
    getSnapshot: () => snapshot,
    start(input) {
      if (postPromise) return postPromise;
      if (queryPromise || cancelPromise) return Promise.resolve(null);
      if (catalogUnsettled(snapshot) || snapshot.phase === 'not_found') return Promise.resolve(null);
      if (!host.models?.catalog) { patch({ error: { detail: '当前桌面接口尚未提供目录读取。' } }); return Promise.resolve(null); }
      const ticket = { request_id: 'kimi-catalog-' + crypto.randomUUID(), input };
      patch({ ticket, phase: 'running', result: null, error: null, postActive: true, cancellation: null });
      postPromise = Promise.resolve().then(async () => {
        try { return accept(await host.models.catalog({ request_id: ticket.request_id, ...input }), ticket); }
        catch (error) {
          if (snapshot.cancellation?.local_only === true && snapshot.cancellation?.model_calls === 0) patch({ phase: 'local_cancelled', error: null });
          else patch({ phase: 'unknown', error: issue(error) });
          return null;
        } finally { postPromise = null; patch({ postActive: false }); }
      });
      return postPromise;
    },
    query() {
      if (queryPromise) return queryPromise;
      const ticket = snapshot.ticket;
      if (!ticket || !host.models?.catalogStatus) return Promise.resolve(null);
      patch({ querying: true });
      queryPromise = Promise.resolve().then(async () => {
        try { return accept(await host.models.catalogStatus({ request_id: ticket.request_id }), ticket); }
        catch (error) {
          const problem = issue(error);
          if (['settled', 'local_cancelled'].includes(snapshot.phase)) return null;
          if (problem.code === 'CATALOG_IN_PROGRESS') patch({ phase: snapshot.phase === 'cancel_requested' ? 'cancel_requested' : 'running', error: null });
          else patch({ phase: problem.code === 'CATALOG_NOT_FOUND' ? 'not_found' : 'unknown', error: problem });
          return null;
        } finally { queryPromise = null; patch({ querying: false }); }
      });
      return queryPromise;
    },
    cancel() {
      if (cancelPromise) return cancelPromise;
      const ticket = snapshot.ticket;
      if (!ticket || !host.models?.cancelCatalog) return Promise.resolve(null);
      patch({ cancelling: true });
      cancelPromise = Promise.resolve().then(async () => {
        try {
          const result = await host.models.cancelCatalog({ request_id: ticket.request_id });
          if (result?.ok === false || result?.request_id !== ticket.request_id) throw issue(result);
          patch({ cancellation: result });
          if (result.result) return accept(result.result, ticket);
          if (snapshot.phase !== 'settled') patch({ phase: result.local_only === true && result.model_calls === 0 ? 'local_cancelled' : 'cancel_requested' });
          return result;
        } catch (error) { patch({ error: issue(error) }); return null; }
        finally { cancelPromise = null; patch({ cancelling: false }); }
      });
      return cancelPromise;
    },
    forget() {
      if (postPromise || queryPromise || cancelPromise || !['settled', 'local_cancelled', 'not_found'].includes(snapshot.phase)) return false;
      const history = [...snapshot.history, ...(snapshot.ticket ? [{ request_id: snapshot.ticket.request_id, phase: snapshot.phase }] : [])].slice(-6);
      patch({ ticket: null, phase: 'idle', result: null, error: null, cancellation: null, history }); return true;
    },
  };
  byIdentity.set(identity, api); return api;
}
