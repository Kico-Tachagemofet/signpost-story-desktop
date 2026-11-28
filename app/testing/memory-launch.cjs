'use strict';

// Launch only: production main/preload/renderer and real Host routes, isolated
// fixture models and data. Native acceptance clicks belong to the root reviewer.
const fs = require('node:fs');
const path = require('node:path');
const { spawn, spawnSync } = require('node:child_process');
const { setTimeout: delay } = require('node:timers/promises');

const appDir = path.resolve(__dirname, '..'), repoDir = path.resolve(appDir, '..');
const runId = `run-${Date.now()}`;
const options = { dataDir: path.join(appDir, '.testdata-m3d', runId), build: true };
const args = process.argv.slice(2);
for (let index = 0; index < args.length; index++) {
  if (args[index] === '--skip-build') options.build = false;
  else if (args[index] === '--launch-only') { /* explicit documentation of this launcher's mode */ }
  else if (args[index] === '--data-dir') {
    const value = args[++index]; if (!value) throw new Error('data directory required'); options.dataDir = path.resolve(repoDir, value);
  } else throw new Error('Unknown launch option: ' + args[index]);
}
const relative = path.relative(repoDir, options.dataDir);
if (!relative || relative.startsWith('..') || path.isAbsolute(relative) || !relative.split(path.sep).some(part => part === '.testdata-m3d' || part === 'm3d')) throw new Error('Use a dedicated .testdata-m3d directory inside this checkout');
const infoFile = path.join(options.dataDir, 'fixture-memory-info.json');
if (fs.existsSync(options.dataDir) && fs.readdirSync(options.dataDir).length && !fs.existsSync(infoFile)) throw new Error('Existing directory is not an M3d fixture');
fs.mkdirSync(options.dataDir, { recursive: true });
const marker = { fixture: 'm3d-memory', data_dir: options.dataDir, source_root: repoDir, started_at: new Date().toISOString() };
let child;
async function launch() {
  if (options.build) {
    const result = spawnSync(process.execPath, [path.join(appDir, 'node_modules/vite/bin/vite.js'), 'build'], { cwd: appDir, windowsHide: true, encoding: 'utf8' });
    if (result.status !== 0) throw new Error('M3d renderer build failed');
  }
  const electron = require('electron');
  const env = { ...process.env, DND_APP_TESTING: '1', DND_APP_DATA_DIR: options.dataDir,
      DND_FIXTURE_MEMORY: '1',
      DND_HOST_ENTRY: 'app/testing/memory-fixture-host.py', DND_FIXTURE_WINDOW_TITLE: '路标台 · M3d 隔离验收',
  };
  delete env.ELECTRON_RUN_AS_NODE;
  delete env.ENGINE_CMD;
  delete env.DND_APP_DEBUG_PORT;
  child = spawn(electron, [appDir], { cwd: repoDir, windowsHide: true, stdio: ['ignore', 'ignore', 'ignore'], env });
  child.on('error', () => { process.exitCode = 1; });
  const deadline = Date.now() + 60000;
  let info;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) throw new Error('Isolated Electron exited before fixture was ready');
    try { info = JSON.parse(fs.readFileSync(infoFile, 'utf8')); if (info.kind === 'm3d-memory' && info.seeded && info.narrator === 'fake' && ['fake', 'none'].includes(info.memory)) break; } catch { /* still seeding */ }
    await delay(150);
  }
  if (!info || info.kind !== 'm3d-memory' || !info.seeded || info.narrator !== 'fake' || !['fake', 'none'].includes(info.memory)) throw new Error('Fixture safety check did not complete');
  marker.electron_pid = child.pid;
  marker.fixture_info = { kind: info.kind, version: info.version, seeded: info.seeded, narrator: info.narrator, memory: info.memory,
    games: (info.games || []).map(game => ({ game_id: game.game_id, label: game.label })) };
  fs.writeFileSync(path.join(options.dataDir, 'memory-launch.json'), JSON.stringify(marker, null, 2) + '\n');
  // The marker is intentionally token-free. Close this test window normally.
  process.stdout.write('M3D_LAUNCHED ' + JSON.stringify(marker) + '\n');
  await new Promise(resolve => child.once('exit', (code, signal) => { marker.exit_code = code; marker.exit_signal = signal; resolve(); }));
  fs.writeFileSync(path.join(options.dataDir, 'memory-launch.json'), JSON.stringify(marker, null, 2) + '\n');
}
launch().catch(error => { if (child && child.exitCode === null) child.kill(); process.exitCode = 1; process.stderr.write(error.message + '\n'); });
