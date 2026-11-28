import { defineConfig } from 'vite';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const appDirectory = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(appDirectory, '..');
const source = path.join(root, 'extensions-src');

// Authoring only: the core loads the installed UI through its extension surface.
export default defineConfig(({ mode }) => {
  if (mode !== 'sillytavern') throw new Error('请用 --mode sillytavern 构建酒馆独立界面。');
  return {
    base: './',
    resolve: { alias: [
      { find: /^react\/jsx(?:-dev)?-runtime$/, replacement: path.join(source, 'react-shim.js') },
      { find: /^react-dom\/client$/, replacement: path.join(source, 'react-dom-client-shim.js') },
      { find: /^react-dom$/, replacement: path.join(source, 'react-dom-shim.js') },
      { find: /^react$/, replacement: path.join(source, 'react-shim.js') },
    ] },
    build: {
      outDir: path.join(root, 'extension-build', mode, 'ui'), emptyOutDir: true, target: 'chrome150',
      cssCodeSplit: false,
      lib: { entry: path.join(source, mode, 'entry.jsx'), formats: ['es'], fileName: () => 'index.js', cssFileName: 'style' },
      rollupOptions: { output: { assetFileNames: asset => asset.name?.endsWith('.css') ? 'style.css' : 'assets/[name]-[hash][extname]' } },
    },
  };
});
