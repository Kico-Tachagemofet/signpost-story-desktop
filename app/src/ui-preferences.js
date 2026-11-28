import { useSyncExternalStore } from 'react';

const key = 'tidemark/ui-preferences/party-hotbar/1';
export const normalizeSkinPolarity = value => (value === 'nocturne' ? 'nocturne' : 'vellum');
const defaults = {
  version: 1,
  skinPolarity: 'vellum',
  hidden: { hotbar: false, party: false },
  pinnedStatus: {},
  hiddenStatus: {},
  actors: {},
};

function syncDocumentSkinPolarity(polarity) {
  const normalized = normalizeSkinPolarity(polarity);
  if (typeof document !== 'undefined' && document?.documentElement?.dataset) {
    document.documentElement.dataset.skinPolarity = normalized;
  }
  return normalized;
}

export function loadUiPreferences() {
  let loaded;
  try {
    loaded = { ...defaults, ...JSON.parse(globalThis.localStorage?.getItem(key) || 'null') };
  } catch {
    loaded = { ...defaults };
  }
  if (!loaded || loaded.version !== 1) loaded = { ...defaults };
  loaded.skinPolarity = normalizeSkinPolarity(loaded.skinPolarity);
  return loaded;
}

let snapshot = loadUiPreferences();
syncDocumentSkinPolarity(snapshot.skinPolarity);

const listeners = new Set();
const subscribe = fn => { listeners.add(fn); return () => listeners.delete(fn); };
export function useUIPreferences() { return useSyncExternalStore(subscribe, () => snapshot); }
export function updateUIPreferences(change) {
  const next = typeof change === 'function' ? change(snapshot) : { ...snapshot, ...change };
  snapshot = { ...defaults, ...next, skinPolarity: normalizeSkinPolarity(next?.skinPolarity) };
  syncDocumentSkinPolarity(snapshot.skinPolarity);
  try { globalThis.localStorage?.setItem(key, JSON.stringify(snapshot)); } catch { /* UI remains usable in memory. */ }
  listeners.forEach(fn => fn());
  return snapshot;
}
export const saveUiPreferences = updateUIPreferences;
export function setSkinPolarity(polarity) {
  return updateUIPreferences(prefs => ({ ...prefs, skinPolarity: normalizeSkinPolarity(polarity) }));
}
export function toggleSkinPolarity() {
  return updateUIPreferences(prefs => ({
    ...prefs,
    skinPolarity: prefs?.skinPolarity === 'nocturne' ? 'vellum' : 'nocturne',
  }));
}
export const actorPreferenceKey = (scope, actorId) => JSON.stringify([scope?.game_id, scope?.branch_id, actorId]);
export function actorLayout(prefs, scope, actorId) { return prefs.actors?.[actorPreferenceKey(scope, actorId)] || null; }
export function updateActorLayout(scope, actorId, change) {
  if (!actorId) return;
  updateUIPreferences(prefs => {
    const id = actorPreferenceKey(scope, actorId), old = prefs.actors?.[id] || { editing: false, sections: {} };
    return { ...prefs, actors: { ...prefs.actors, [id]: typeof change === 'function' ? change(old) : { ...old, ...change } } };
  });
}
export function setUIHidden(panel, hidden) {
  updateUIPreferences(prefs => ({ ...prefs, hidden: { ...prefs.hidden, [panel]: hidden } }));
}
