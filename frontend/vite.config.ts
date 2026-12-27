import { fileURLToPath, URL } from 'node:url'

import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// dev server 把 /api 反代到本地后端；生产由 Nginx 做同样的事
const backend = process.env.VITE_BACKEND_ORIGIN ?? 'http://localhost:8020'

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    port: 5180,
    proxy: {
      // **ws: true 是终端必需的**——交互式终端走 WebSocket，
      // 不开这个开关代理不会升级连接，握手直接失败
      '/api': { target: backend, changeOrigin: true, ws: true },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    chunkSizeWarningLimit: 1200,
  },
})
