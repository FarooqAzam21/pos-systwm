import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig } from 'vite'
import { readdir, writeFile } from 'node:fs/promises'
import { join, relative, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

function precachePlugin() {
  const flatten = async (dir) => {
    const entries = await readdir(dir, { withFileTypes: true })
    const files = []
    for (const entry of entries) {
      const path = join(dir, entry.name)
      if (entry.isDirectory()) files.push(...await flatten(path))
      else files.push(path)
    }
    return files
  }
  return {
    name: 'offline-shell-precache',
    apply: 'build',
    async closeBundle() {
      const outputDir = fileURLToPath(new URL('./dist/', import.meta.url))
      const files = (await flatten(outputDir)).map((file) => `/${relative(outputDir, file).split(sep).join('/')}`).filter((url) => url !== '/sw.js')
      const source = `const CACHE = 'orvion-shell-v1'\nconst SHELL = ${JSON.stringify(['/', ...files])}\nself.addEventListener('install', (event) => event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting())))\nself.addEventListener('activate', (event) => event.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key)))).then(() => self.clients.claim())))\nself.addEventListener('fetch', (event) => {\n const request = event.request; const url = new URL(request.url); if (request.method !== 'GET' || url.origin !== self.location.origin) return; if (url.pathname.startsWith('/api/')) return; if (request.mode === 'navigate') { event.respondWith(fetch(request).then((response) => { if (response.ok) caches.open(CACHE).then((cache) => cache.put('/index.html', response.clone())); return response }).catch(async () => (await caches.match('/index.html')) || (await caches.match('/')))); return } event.respondWith(caches.match(request).then((cached) => cached || fetch(request).then((response) => { if (response.ok && response.type === 'basic') caches.open(CACHE).then((cache) => cache.put(request, response.clone())); return response })))\n})\n`
      await writeFile(join(outputDir, 'sw.js'), source)
    },
  }
}

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss(), precachePlugin()],
})
