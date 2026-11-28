'use strict';

const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const { zipSync, strToU8 } = require('fflate');
const { atomicWrite, confinedGameDir, confinedRead } = require('./storage.cjs');

function diagnosticFiles({ dataDir, logger, endpoint, settings, appVersion }) {
  const files = {};
  const redact = (value) => logger.redact(typeof value === 'string' ? value : JSON.stringify(value, null, 2));
  const add = (name, value) => { files[name] = strToU8(redact(value)); };
  const logsRoot = path.resolve(dataDir, 'logs');
  if (fs.existsSync(logsRoot)) {
    const realRoot = fs.realpathSync(logsRoot);
    function visit(directory, relative = '') {
      for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
        if (entry.isSymbolicLink()) continue;
        const filename = path.join(directory, entry.name);
        const real = fs.realpathSync(filename);
        if (!real.startsWith(realRoot + path.sep)) continue;
        const name = path.posix.join(relative, entry.name);
        if (entry.isDirectory()) visit(filename, name);
        else if (entry.isFile() && fs.statSync(filename).size <= 16 * 1024 * 1024) add(path.posix.join('logs', name), fs.readFileSync(filename, 'utf8'));
      }
    }
    visit(logsRoot);
  }
  add('health.json', endpoint.health || {});
  add('system.json', { app_version: appVersion, engine_version: endpoint.health?.engine_version || null,
    platform: process.platform, arch: process.arch, release: os.release(), electron: process.versions.electron || null,
    node: process.versions.node, status: endpoint.status, exported_at: new Date().toISOString() });
  add('settings.json', {
    providers: (settings.providers || []).map((provider) => ({ id: provider.id, kind: provider.kind,
      base_url: provider.base_url || null, key_ref: provider.key_ref ? { name: provider.key_ref.name } : null })),
    roles: settings.roles || {}, rules: settings.rules || {},
  });
  const gameId = endpoint.health?.current_game?.game_id;
  if (gameId) {
    try {
      const gameDir = confinedGameDir(dataDir, gameId);
      add(`game/${gameId}/game.json`, confinedRead(gameDir, 'game.json'));
      add(`game/${gameId}/events-tail.jsonl`, confinedRead(gameDir, 'events.jsonl').trimEnd().split(/\r?\n/).slice(-500).join('\n') + '\n');
    } catch { add('game/read-error.txt', '当前局资料暂时无法读取'); }
  }
  return files;
}

function writeDiagnostics(filename, options) {
  atomicWrite(filename, Buffer.from(zipSync(diagnosticFiles(options), { level: 6 })));
  return { ok: true, path: filename };
}

module.exports = { diagnosticFiles, writeDiagnostics };
