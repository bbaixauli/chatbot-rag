import { defineConfig } from 'vite'

// Widget para otras webs (#31): un único script autocontenido (IIFE), sin React ni estilos
// externos, en dist/widget/chatbot.js. Se compila después de la SPA (no vacía dist).
export default defineConfig({
  build: {
    outDir: 'dist/widget',
    emptyOutDir: true,
    copyPublicDir: false,
    target: 'es2020',
    lib: {
      entry: 'widget/src/main.ts',
      formats: ['iife'],
      name: 'ChatbotWidget',
      fileName: () => 'chatbot.js',
    },
  },
})
