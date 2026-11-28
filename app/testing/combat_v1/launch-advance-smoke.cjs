// T-057 K3-B4 isolated Electron launcher.
// Prepares one runtime game in app/.testdata-t057-k3b4, then starts the real
// app with the fixture host (fixed dice + fake round narrator, no model).
const path = require('node:path');
const { spawn } = require('node:child_process');

const appDir = path.resolve(__dirname, '../..');
const repoDir = path.resolve(appDir, '..');
const dataDir = path.join(appDir, '.testdata-t057-k3b4');
const options = { build: true, port: 9231, scenario: 'fail_once' };
const argv = process.argv.slice(2);
for (let index = 0; index < argv.length; index += 1) {
  const flag = argv[index];
  if (flag === '--skip-build') options.build = false;
  else if (['--debug-port', '--scenario'].includes(flag)) {
    const value = argv[++index];
    if (!value) throw new Error(`${flag} requires a value`);
    if (flag === '--debug-port') options.port = value;
    if (flag === '--scenario') options.scenario = value;
  } else throw new Error(`Unknown option: ${flag}`);
}
if (!/^\d+$/.test(options.port) || Number(options.port) < 1024) throw new Error('Expected a local debug port');
if (!['fail_once', 'always_ok'].includes(options.scenario)) throw new Error('Scenario must be fail_once or always_ok');

const python = process.env.DND_PYTHON || 'python';
const environment = { ...process.env,
  DND_APP_TESTING: '1',
  DND_HOST_ENTRY: 'app/testing/combat_v1/runtime_fixture_host.py',
  DND_APP_DATA_DIR: dataDir,
  DND_APP_DEBUG_PORT: options.port,
  DND_FIXTURE_RUNTIME_SCENARIO: options.scenario,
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
  if (options.build) await launch(process.execPath, [path.join(appDir, 'node_modules', 'vite', 'bin', 'vite.js'), 'build']);
  await launch(python, ['-X', 'utf8', path.join(__dirname, 'prepare-advance.py'), '--data-dir', dataDir, '--reset']);
  process.stdout.write(`UI_ADVANCE_FIXTURE ${JSON.stringify({ scenario: options.scenario, data_dir: dataDir, debug_port: Number(options.port) })}\n`);
  await launch(require('electron'), [appDir]);
})().catch(error => { process.stderr.write(`${error.message}\n`); process.exitCode = 1; });
