'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { createSillyTavern, MAX_BYTES } = require('./sillytavern.cjs');

function createExtension(context) {
  return { methods: createSillyTavern(context.manager, {
    beforePaid: context.beforePaid,
    canPay: context.canPay,
    async chooseDirectory() {
      return context.chooseDirectory({ title: '选择酒馆 data/default-user 目录', properties: ['openDirectory'] });
    },
    async chooseFile({ kind }) {
      const extensions = kind === 'chat' ? ['jsonl', 'json'] : kind === 'character' ? ['png', 'json'] : ['json'];
      const chosen = await context.chooseFile({ title: '选择原生酒馆资料',
        filters: [{ name: '原生资料', extensions }], properties: ['openFile'] });
      if (chosen?.cancelled || chosen?.canceled) return { cancelled: true };
      if (chosen?.ok === false) return chosen;
      if (typeof chosen?.path !== 'string') throw Object.assign(new Error('未取得选定文件'), { code: 'ST_FILE_SELECTION', publicDetail: '未取得选定文件，请重新选择。' });
      const stat = await fs.promises.stat(chosen.path);
      if (!stat.isFile()) throw Object.assign(new Error('选定对象不是文件'), { code: 'ST_FILE_SELECTION', publicDetail: '请选择一个原生资料文件。' });
      if (stat.size > MAX_BYTES) throw Object.assign(new Error('文件超限'), { code: 'ST_SOURCE_TOO_LARGE', publicDetail: '文件超过 32 MiB，请选择范围或分组导出。' });
      return { filename: path.basename(chosen.path), bytes: await fs.promises.readFile(chosen.path) };
    },
  }) };
}
module.exports = { createExtension };
