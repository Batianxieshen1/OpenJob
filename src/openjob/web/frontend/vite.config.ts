import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'path'

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:8686',
      // 采集落盘的公司 Logo / HR 头像由后端静态路由提供，dev 模式下必须一并代理，
      // 否则 <img> 拿到的是 index.html → onError 回退成「公司首字」占位头像。
      '/company-logos': 'http://127.0.0.1:8686',
      '/hr-avatars': 'http://127.0.0.1:8686'
    }
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true
  }
})
