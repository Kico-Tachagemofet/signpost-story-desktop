// Launch a new, isolated Electron game using production narrator scheduling.
// The old advance smoke remains unchanged and its data/evidence are untouched.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { spawn } = require('node:child_process');

const appDir = path.resolve(__dirname, '../..');
const repoDir = path.resolve(appDir, '..');
const options = { build: true, port: 9233, runId: `c5-narrator-${Date.now()}` };
const argv = process.argv.slice(2);
for (let i = 0; i < argv.length; i += 1) {
  const flag = argv[i];
  if (flag === '--skip-build') options.build = false;
  else if (flag === '--debug-port') options.port = Number(argv[++i]);
  else if (flag === '--run-id') options.runId = argv[++i];
  else throw new Error(`Unknown option: ${flag}`);
}
if (!Number.isInteger(options.port) || options.port < 1024 || options.port > 65535) throw new Error('Invalid local debug port');
if (!/^c5-narrator-[a-zA-Z0-9_-]+$/.test(options.runId)) throw new Error('run-id must start c5-narrator- and use letters, digits, underscores or hyphens');
const dataDir = path.join(appDir, `.testdata-${options.runId}`);
const evidenceDir = path.join(appDir, 'evidence', 't057-c5-narrator', options.runId);
if (fs.existsSync(dataDir) || fs.existsSync(evidenceDir)) throw new Error('Use a fresh run-id; existing data/evidence will not be replaced');
fs.mkdirSync(evidenceDir, { recursive: true });
const environment = { ...process.env,
  DND_APP_TESTING: '1', DND_APP_DATA_DIR: dataDir,
  DND_HOST_ENTRY: 'app/testing/combat_v1/c5-narrator-host.py',
  DND_APP_DEBUG_PORT: String(options.port), DND_C5_NARRATOR_SCENARIO: 'fail_once',
};
delete environment.ELECTRON_RUN_AS_NODE;
const launch = (command, args, cwd = appDir) => new Promise((resolve, reject) => {
  const child = spawn(command, args, { cwd, env: environment, windowsHide: true, stdio: 'inherit' });
  child.once('error', reject);
  child.once('exit', code => code === 0 ? resolve() : reject(new Error(`Process exited ${code}`)));
});

(async () => {
  if (options.build) await launch(process.execPath, [path.join(appDir, 'node_modules/vite/bin/vite.js'), 'build']);
  await launch(process.env.DND_PYTHON || 'python', ['-X', 'utf8', path.join(__dirname, 'prepare-advance.py'),
    '--data-dir', dataDir, '--report', path.join(evidenceDir, 'prepare-report.json')]);
  const manifest = { run_id: options.runId, data_dir: dataDir, evidence_dir: evidenceDir, cdp_port: options.port,
    host_entry: environment.DND_HOST_ENTRY, narrator: 'production NarratorService', adapter: 'FakeAdapter', external_model_calls: 0,
    formal_hub_sha256: crypto.createHash('sha256').update(fs.readFileSync(path.join(repoDir, 'dnd_hub.json'))).digest('hex'),
    driver: `node app/testing/combat_v1/c5-narrator-drive.cjs --run-id ${options.runId}` };
  fs.writeFileSync(path.join(evidenceDir, 'run.json'), JSON.stringify(manifest, null, 2) + '\n');
  process.stdout.write(`C5_NARRATOR_UI ${JSON.stringify(manifest)}\n`);
  await launch(require('electron'), [appDir]);
})().catch(error => { process.stderr.write(`${error.stack || error.message}\n`); process.exitCode = 1; });
