/// <reference types="vitest/config" />
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, type Plugin } from 'vite'

// En desarrollo, /api se redirige al backend para evitar CORS.
const apiTarget = process.env.API_PROXY_TARGET ?? 'http://127.0.0.1:8000'

/**
 * En desarrollo, `/widget/chatbot.js` carga el código fuente del widget (#31), para
 * probarlo desde otra web sin compilarlo. En producción es el script compilado (ver
 * vite.widget.config.ts). El widget localiza su script por la ruta, no por currentScript.
 */
function widgetDevScript(): Plugin {
  return {
    name: 'widget-dev-script',
    apply: 'serve',
    configureServer(server) {
      server.middlewares.use('/widget/chatbot.js', (_req, res) => {
        res.setHeader('Content-Type', 'text/javascript; charset=utf-8')
        res.end("import(new URL('/widget/src/main.ts', document.currentScript.src).href)\n")
      })
    },
  }
}

export default defineConfig({
  plugins: [react(), tailwindcss(), widgetDevScript()],
  server: {
    proxy: {
      '/api': { target: apiTarget, changeOrigin: true },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}', 'widget/**/*.test.ts'],
    coverage: {
      provider: 'v8',
      include: ['src/**/*.{ts,tsx}', 'widget/src/**/*.ts'],
      exclude: ['src/main.tsx', 'src/test/**', 'src/**/*.test.{ts,tsx}', 'widget/**/*.test.ts'],
      thresholds: { lines: 80, functions: 80, branches: 80, statements: 80 },
    },
  },
})
