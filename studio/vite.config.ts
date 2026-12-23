import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import { viteSingleFile } from 'vite-plugin-singlefile'
import { fileURLToPath } from 'node:url'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'

const require = createRequire(import.meta.url)
const notices = [
  'react',
  'react-dom',
  'lucide-react',
  '@fontsource-variable/inter',
  'marked',
  'entities',
].map(
  (name) =>
    name +
    '\n' +
    readFileSync(
      join(fileURLToPath(new URL('.', import.meta.url)), 'node_modules', name, 'LICENSE'),
      'utf8',
    ),
)
const scheduler = createRequire(require.resolve('react-dom')).resolve('scheduler')
notices.push('scheduler\n' + readFileSync(join(dirname(scheduler), 'LICENSE'), 'utf8'))

export default defineConfig(({ mode }) => ({
  base: './',
  plugins: [
    react(),
    viteSingleFile(),
    {
      name: 'bundle-notices',
      transformIndexHtml(html) {
        const attribution = notices.join('\n').replaceAll('&', '&amp;').replaceAll('<', '&lt;')
        return html.replace(
          '</body>',
          () => '<pre hidden id="third-party-licenses">' + attribution + '</pre></body>',
        )
      },
    },
  ],
  build: {
    assetsInlineLimit: 10000000,
    ...(mode === 'desktop'
      ? { outDir: '.build/web', rollupOptions: { input: 'desktop.html' } }
      : {}),
  },
}))
