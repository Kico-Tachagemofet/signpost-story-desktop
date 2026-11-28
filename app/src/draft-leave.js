// A close attempt waits for one explicit decision; opening a panel never saves.
export function createDraftLeaveGate(onPending = () => {}) {
  let pending = null;
  return {
    request(dirty, busy = false) {
      if (busy) return Promise.resolve(false);
      if (!dirty) return Promise.resolve(true);
      if (!pending) {
        let resolve;
        const promise = new Promise(done => { resolve = done; });
        pending = { promise, resolve }; onPending(true);
      }
      return pending.promise;
    },
    decide(discard) {
      const original = pending; pending = null;
      onPending(false); original?.resolve(discard === true);
    },
    dispose() { const original = pending; pending = null; original?.resolve(false); },
  };
}
