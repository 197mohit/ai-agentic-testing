import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'path'
import { fileURLToPath } from 'url'

const __dirname = fileURLToPath(new URL('.', import.meta.url))
const qacRoot = path.resolve(__dirname, '..')

export default defineConfig(({ mode }) => {
  // Same secret as orchestrator — read from QACopilot/.env (not committed).
  const env = loadEnv(mode, qacRoot, '')
  const orchestratorApiKey = env.QACOPILOT_ORCHESTRATOR_API_KEY ?? ''

  return {
    plugins: [react()],
    envDir: qacRoot,
    define: {
      'import.meta.env.VITE_ORCHESTRATOR_API_KEY': JSON.stringify(orchestratorApiKey),
    },
    resolve: {
      alias: {
        '@': path.resolve(__dirname, './src'),
      },
    },
    base: '/ui/',
    build: {
      outDir: '../platform/qacopilot/static',
      emptyOutDir: true,
    },
    server: {
      port: 5173,
      proxy: {
        '/workflow': 'http://127.0.0.1:8000',
        '/dlq': 'http://127.0.0.1:8000',
        '/health': 'http://127.0.0.1:8000',
        '/status': 'http://127.0.0.1:8000',
        '/batch': 'http://127.0.0.1:8000',
        '/knowledge': 'http://127.0.0.1:8000',
      },
    },
  }
})
