'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { spawn, spawnSync } = require('node:child_process');
const { findPython } = require('../electron/host-manager.cjs');

async function main() {
  const appDir = path.resolve(__dirname, '..');
  const repoDir = path.resolve(appDir, '..');
  const [nodeMajor, nodeMinor] = process.versions.node.split('.').map(Number);
  if (nodeMajor < 22 || nodeMajor === 22 && nodeMinor < 12) throw new Error('请安装 Node.js 22.12 或更新版本，再从仓库的 start.cmd 启动。');
  const dependencies = ['vite', 'electron', 'react', 'react-dom'];
  if (dependencies.some(name => !fs.existsSync(path.join(appDir, 'node_modules', name, 'package.json')))) {
    throw new Error('桌面依赖尚未安装。请进入 app 目录运行 npm ci，然后重新启动；启动器不会自动安装依赖。');
  }
  const childEnv = { ...process.env };
  childEnv.DND_APP_DATA_DIR = path.resolve(repoDir, childEnv.DND_APP_DATA_DIR || '.local');
  if (!childEnv.ENGINE_CMD) {
    const interpreter = findPython(repoDir, childEnv);
    const check = spawnSync(interpreter, ['-c',
      "import importlib.util,json,sys; names=['fastapi','uvicorn','httpx','jsonschema','numpy','fitz','PIL']; missing=[name for name in names if importlib.util.find_spec(name) is None]; print(json.dumps(missing)); sys.exit(1 if missing else 0)"],
    { cwd: repoDir, env: { ...childEnv, PYTHONUTF8: '1' }, encoding: 'utf8', timeout: 10000, windowsHide: true });
    if (check.error?.code === 'ENOENT') throw new Error('没有找到 Python。请安装本机 Python，或在仓库根建立 .venv；也可用 DND_PYTHON 指定解释器。');
    if (check.error || check.status !== 0) {
      let missing = [];
      try { missing = JSON.parse(check.stdout || '[]'); } catch { /* The setup instruction also covers an unavailable interpreter. */ }
      const detail = Array.isArray(missing) && missing.length ? `缺少 ${missing.join('、')}。` : 'Python 或所需依赖尚未就绪。';
      throw new Error(`${detail}请用所选 Python 在仓库根运行 -m pip install -r requirements.txt，再重新启动。`);
    }
    childEnv.DND_PYTHON = interpreter;
  }
  delete childEnv.ELECTRON_RUN_AS_NODE;
  const { build } = await import('vite');
  await build({ root: appDir, configFile: path.join(appDir, 'vite.config.js') });
  const electron = require('electron');
  if (typeof electron !== 'string' || !fs.existsSync(electron)) throw new Error('Electron 桌面程序尚未安装完整，请在 app 目录重新运行 npm ci。');
  const child = spawn(electron, [appDir], { cwd: appDir, env: childEnv, stdio: 'inherit', windowsHide: true });
  child.once('error', error => { console.error(`应用启动失败：${error.message}`); process.exitCode = 1; });
  child.once('exit', code => { process.exitCode = code ?? 1; });
  const stop = () => { if (child.exitCode === null) child.kill(); };
  process.once('SIGINT', stop);
  process.once('SIGTERM', stop);
}

main().catch(error => { console.error(`应用启动失败：${error.message}`); process.exitCode = 1; });
