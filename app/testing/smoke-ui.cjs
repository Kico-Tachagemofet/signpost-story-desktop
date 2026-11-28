const path = require('node:path');
const { spawn } = require('node:child_process');

const appDir = path.resolve(__dirname, '..');
const repoDir = path.resolve(appDir, '..');
const options = { scenario: 'beats', delayMs: '12000', port: '9229', dataDir: path.join(appDir, '.testdata-ui'), build: true };
const argv = process.argv.slice(2);
for (let index = 0; index < argv.length; index += 1) {
  const flag = argv[index];
  if (flag === '--skip-build') options.build = false;
  else if (['--scenario', '--delay-ms', '--debug-port', '--data-dir'].includes(flag)) {
    const value = argv[++index];
    if (!value) throw new Error(`${flag} requires a value`);
    if (flag === '--scenario') options.scenario = value;
    if (flag === '--delay-ms') options.delayMs = value;
    if (flag === '--debug-port') options.port = value;
    if (flag === '--data-dir') options.dataDir = path.resolve(repoDir, value);
  } else throw new Error(`Unknown option: ${flag}`);
}
if (!['beats', 'slow', 'error'].includes(options.scenario)) throw new Error('Scenario must be beats, slow or error');
if (!/^\d+$/.test(options.delayMs) || Number(options.delayMs) < 0) throw new Error('Delay must be zero or greater');
if (!/^\d+$/.test(options.port) || Number(options.port) < 1024 || Number(options.port) > 65535) throw new Error('Debug port must be 1024 to 65535');
const environment = { ...process.env,
  DND_APP_TESTING: '1', DND_HOST_ENTRY: 'app/testing/fixture_host.py', DND_APP_DATA_DIR: options.dataDir,
  DND_APP_DEBUG_PORT: options.port,
  DND_FIXTURE_SCENARIO: options.scenario, DND_FIXTURE_DELAY_MS: options.delayMs,
};
delete environment.ELECTRON_RUN_AS_NODE;

function launch(command, args, cwd = appDir) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { cwd, env: environment, windowsHide: true, stdio: 'inherit' });
    child.once('error', reject);
    child.once('exit', (code, signal) => code === 0 ? resolve() : reject(new Error(`Process exited ${code ?? signal}`)));
  });
}

(async () => {
  if (options.build) await launch(process.execPath, [path.join(appDir, 'node_modules', 'vite', 'bin', 'vite.js'), 'build']);
  process.stdout.write(`UI_FIXTURE ${JSON.stringify({ scenario: options.scenario, delay_ms: Number(options.delayMs), data_dir: options.dataDir, debug_port: Number(options.port) })}\n`);
  await launch(require('electron'), [appDir]);
})().catch(error => { process.stderr.write(`${error.message}\n`); process.exitCode = 1; });
