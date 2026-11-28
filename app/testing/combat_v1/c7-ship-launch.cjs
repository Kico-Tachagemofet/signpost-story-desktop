// New isolated surveyed-ship app, or reopen that exact data without resetting.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { spawn } = require('node:child_process');
const appDir = path.resolve(__dirname, '../..');
const repoDir = path.resolve(appDir, '..');
const options = { build: true, port: 9237, reopen: false, delay: false, runId: `c7-ship-${Date.now()}` };
const argv = process.argv.slice(2);
for (let index = 0; index < argv.length; index += 1) {
  const flag = argv[index];
  if (flag === '--skip-build') options.build = false;
  else if (flag === '--delay-first-commit') options.delay = true;
  else if (flag === '--reopen') { options.reopen = true; options.build = false; }
  else if (flag === '--debug-port') options.port = Number(argv[++index]);
  else if (flag === '--run-id') options.runId = argv[++index];
  else throw new Error(`Unknown option: ${flag}`);
}
if (!Number.isInteger(options.port) || options.port < 1024 || options.port > 65535) throw new Error('Invalid local debug port');
if (!/^c7-ship-[a-zA-Z0-9_-]+$/.test(options.runId)) throw new Error('Expected c7-ship- run-id');
const dataDir = path.join(appDir, `.testdata-${options.runId}`);
const evidenceDir = path.join(appDir, 'evidence/t057-c7-ship', options.runId);
const runPath = path.join(evidenceDir, 'run.json');
if (options.reopen) {
  if (!fs.existsSync(runPath) || !fs.existsSync(path.join(dataDir, 'games/g-c7-layered-ship/engine_state.json'))) throw new Error('Reopen requires this existing ship run');
  const saved = JSON.parse(fs.readFileSync(runPath, 'utf8'));
  if (path.resolve(saved.data_dir) !== dataDir || !['app/testing/combat_v1/c7-ship-host.py','app/testing/combat_v1/c7-ship-fault-host.py'].includes(saved.host_entry)) throw new Error('Run identity mismatch');
} else {
  if (fs.existsSync(dataDir) || fs.existsSync(evidenceDir)) throw new Error('Use a fresh run-id; existing data and evidence are never reset');
  fs.mkdirSync(evidenceDir, { recursive: true });
}
const environment = { ...process.env,
  DND_APP_TESTING: '1', DND_APP_DATA_DIR: dataDir,
  DND_HOST_ENTRY: options.delay ? 'app/testing/combat_v1/c7-ship-fault-host.py' : 'app/testing/combat_v1/c7-ship-host.py',
  DND_APP_DEBUG_PORT: String(options.port),
  C7_UI_DELAY_FIRST_COMMIT_MS: options.delay ? '2500' : '0',
  C7_UI_DELAY_FIRST_PREVIEW_MS: options.delay ? '2000' : '0',
  C7_UI_POST_COMMIT_VIEW_FAULT_MS: options.delay ? '5000' : '0',
};
delete environment.ELECTRON_RUN_AS_NODE;
function launch(command, args, cwd = appDir) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { cwd, env: environment, windowsHide: true, stdio: 'inherit' });
    child.once('error', reject);
    child.once('exit', code => code === 0 ? resolve() : reject(new Error(`Process exited ${code}`)));
  });
}
(async () => {
  if (options.build) await launch(process.execPath, [path.join(appDir, 'node_modules/vite/bin/vite.js'), 'build']);
  if (!options.reopen) {
    await launch(process.env.DND_PYTHON || 'python', ['-X', 'utf8', path.join(repoDir, 'app/testing/combat_v1/c7-ship-host.py'), '--prepare-app-dir', dataDir], repoDir);
    const manifest = { run_id: options.runId, data_dir: dataDir, evidence_dir: evidenceDir,
      cdp_port: options.port, host_entry: environment.DND_HOST_ENTRY,
      narrator: 'production NarratorService', adapter: 'FakeAdapter', external_model_calls: 0,
      first_commit_fixture_delay_ms: options.delay ? 2500 : 0,
      first_preview_fixture_delay_ms: options.delay ? 2000 : 0,
      post_commit_view_fixture_failure_ms: options.delay ? 5000 : 0,
      formal_hub_sha256: crypto.createHash('sha256').update(fs.readFileSync(path.join(repoDir, 'dnd_hub.json'))).digest('hex'),
      initial_state_sha256: crypto.createHash('sha256').update(fs.readFileSync(path.join(dataDir, 'games/g-c7-layered-ship/engine_state.json'))).digest('hex'),
      driver: `node app/testing/combat_v1/c7-ship-drive.cjs --run-id ${options.runId}` };
    fs.writeFileSync(runPath, JSON.stringify(manifest, null, 2) + '\n');
  }
  fs.appendFileSync(path.join(evidenceDir, 'launches.jsonl'), JSON.stringify({ at: new Date().toISOString(), reopen: options.reopen, cdp_port: options.port }) + '\n');
  process.stdout.write(`C7_SHIP_UI ${JSON.stringify({ run_id: options.runId, data_dir: dataDir, evidence_dir: evidenceDir, cdp_port: options.port, reopen: options.reopen })}\n`);
  await launch(require('electron'), [appDir]);
})().catch(error => { process.stderr.write(`${error.stack || error.message}\n`); process.exitCode = 1; });
