'use strict';

const path = require('node:path');
const { spawn } = require('node:child_process');

async function main() {
  const appDir = path.resolve(__dirname, '..');
  const { build } = await import('vite');
  await build({ root: appDir, configFile: path.join(appDir, 'vite.config.js') });
  const electron = require('electron');
  const baseEnv = { ...process.env };
  // The desktop binary may also be used by test runners as a Node executable.
  delete baseEnv.ELECTRON_RUN_AS_NODE;
  // Some Windows sessions cannot initialize Chromium's sandbox and Electron
  // exits before the app logger starts. A fallback retry keeps the normal
  // sandboxed path first, then disables only the Chromium sandbox if needed.
  const forceNoSandbox = baseEnv.DND_ELECTRON_DISABLE_SANDBOX === '1';
  let child = null;
  let retried = false;
  let stopping = false;

  const launch = env => {
    const started = Date.now();
    child = spawn(electron, [appDir], { cwd: appDir, env, stdio: 'inherit', windowsHide: true });
    child.once('error', error => {
      console.error(`应用启动失败：${error.message}`);
      process.exitCode = 1;
    });
    child.once('exit', code => {
      child = null;
      if (stopping) return;
      // Windows exposes the same breakpoint/sandbox failure as 3 or
      // 0x80000003 (2147483651) depending on the parent shell.
      const sandboxFailure = code === 3 || code === 2147483651
        || (Number.isInteger(code) && code > 255 && (code & 0xff) === 3);
      if (!retried && !forceNoSandbox && Date.now() - started < 10000 && sandboxFailure) {
        retried = true;
        console.warn('Electron 沙箱初始化失败，改用 ELECTRON_DISABLE_SANDBOX=1 重试；窗口内容仍按本地 app:// 加载。');
        launch({ ...baseEnv, ELECTRON_DISABLE_SANDBOX: '1' });
        return;
      }
      process.exitCode = code ?? 1;
    });
  };

  launch(forceNoSandbox ? { ...baseEnv, ELECTRON_DISABLE_SANDBOX: '1' } : baseEnv);
  const stop = () => { stopping = true; if (child?.exitCode === null) child.kill(); };
  process.once('SIGINT', stop);
  process.once('SIGTERM', stop);
}

main().catch((error) => { console.error(`应用启动失败：${error.message}`); process.exitCode = 1; });
