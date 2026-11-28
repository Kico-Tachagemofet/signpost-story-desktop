'use strict';
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');

const DELAYS = Object.freeze([20, 50, 100, 200]);
const sleepCell = new Int32Array(new SharedArrayBuffer(4));
function bounded(operation) {
  for (let attempt = 0; ; attempt += 1) {
    try { return operation(); }
    catch (error) {
      if (process.platform !== 'win32' || !['EPERM', 'EACCES', 'EBUSY'].includes(error.code) || attempt === DELAYS.length) throw error;
      Atomics.wait(sleepCell, 0, 0, DELAYS[attempt]);
    }
  }
}

function atomicWrite(filename, contents) {
  const bytes = Buffer.from(contents); // freeze once, before any retry
  fs.mkdirSync(path.dirname(filename), { recursive: true });
  const temporary = `${filename}.${process.pid}-${crypto.randomBytes(4).toString('hex')}.tmp`;
  let handle, committed = false, primary;
  try {
    handle = fs.openSync(temporary, 'wx', 0o600);
    fs.writeFileSync(handle, bytes);
    fs.fsyncSync(handle);
    fs.closeSync(handle); handle = null;
    bounded(() => fs.renameSync(temporary, filename));
    committed = true;
    return { committed: true };
  } catch (error) { primary = error; throw error; }
  finally {
    if (handle !== undefined && handle !== null) {
      try { fs.closeSync(handle); } catch (error) { if (!primary && !committed) throw error; }
    }
    // Cleanup is a derived action. Preserve the primary outcome/error.
    try { fs.unlinkSync(temporary); } catch { /* stale temporary can be removed later */ }
  }
}

function removeFile(filename) {
  try { bounded(() => fs.unlinkSync(filename)); }
  catch (error) { if (error.code !== 'ENOENT') throw error; }
}

module.exports = { atomicWrite, removeFile };
