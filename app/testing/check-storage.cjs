const path = require('node:path');
const fs = require('node:fs/promises');
const { randomBytes } = require('node:crypto');
const assert = require('node:assert/strict');

if (!process.versions.electron) {
  const { spawn } = require('node:child_process');
  const environment = { ...process.env };
  delete environment.ELECTRON_RUN_AS_NODE;
  const child = spawn(require('electron'), [__filename], { env: environment, windowsHide: true, stdio: 'inherit' });
  child.on('error', error => { process.stderr.write(`${error.message}\n`); process.exitCode = 1; });
  child.on('exit', code => { process.exitCode = code || 0; });
} else {
  const { app, safeStorage } = require('electron');
  const { SecretsStore, RedactingLogger } = require('../electron/storage.cjs');
  const { makeDataDir, removeDataDir } = require('../tests/helpers.cjs');
  let dataDir;
  (async () => {
    dataDir = await makeDataDir('native-storage-');
    app.setPath('userData', path.join(dataDir, 'electron'));
    await app.whenReady();
    const secret = `native-qa-${randomBytes(24).toString('hex')}`;
    const logger = new RedactingLogger(path.join(dataDir, 'logs', 'app'));
    const store = await new SecretsStore(dataDir, safeStorage, logger).load();
    assert.equal(store.available, true, 'native encryption is available');
    const saved = await store.set({ name: 'qa-key', value: secret });
    assert.equal(saved.ok, true);
    assert.deepEqual(store.list(), ['qa-key']);
    assert.equal(JSON.stringify(saved).includes(secret), false);
    const recovered = await new SecretsStore(dataDir, safeStorage, logger).load();
    assert.ok(recovered.values()['qa-key'] === secret, 'native decrypt restores the saved value');
    logger.info('test redaction', { value: secret });
    const files = [];
    async function collect(directory) {
      for (const entry of await fs.readdir(directory, { withFileTypes: true })) {
        const filename = path.join(directory, entry.name);
        if (entry.isDirectory()) await collect(filename); else files.push(filename);
      }
    }
    await collect(dataDir);
    for (const filename of files) assert.equal((await fs.readFile(filename)).includes(Buffer.from(secret)), false, `plaintext scan: ${path.basename(filename)}`);
    assert.equal(recovered.remove('qa-key').ok, true);
    assert.deepEqual((await new SecretsStore(dataDir, safeStorage, logger).load()).list(), []);
    process.stdout.write('ELECTRON_STORAGE_RESULT {"native_encryption":true,"decrypt_after_reload":true,"plaintext_matches":0,"remove_persisted":true}\n');
    await removeDataDir(dataDir);
    app.exit(0);
  })().catch(async error => {
    process.stderr.write(`${error.stack}\n`);
    if (dataDir) await removeDataDir(dataDir).catch(() => {});
    app.exit(1);
  });
}
