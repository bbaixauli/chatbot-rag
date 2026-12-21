import { defineConfig, devices } from '@playwright/test'
import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { ADMIN_PASSWORD, SOURCES_DIR } from './e2e/constants.ts'

// Puertos distintos a los de desarrollo para no chocar con `npm run dev`.
const API_PORT = 8001
const WEB_PORT = 5174
const dataDir = mkdtempSync(join(tmpdir(), 'chatbot-e2e-'))
// Segunda instancia con LDAP (acceso anónimo). El directorio no existe: el acceso anónimo
// y la cuenta local de administración no lo consultan.
const LDAP_API_PORT = 8002
const LDAP_WEB_PORT = 5175
const ldapDataDir = mkdtempSync(join(tmpdir(), 'chatbot-e2e-ldap-'))

const backendEnv = (dir: string) => ({
  CHATBOT_ENVIRONMENT: 'test',
  CHATBOT_DATA_DIR: dir,
  // Modelo simulado: respuestas deterministas sin depender del servidor de IA.
  CHATBOT_LLM_PROVIDER: 'fake',
  CHATBOT_EMBEDDING_PROVIDER: 'fake',
  CHATBOT_ADMIN_PASSWORD: ADMIN_PASSWORD,
  // Carpetas locales de los orígenes sincronizados (#179): los tests escriben en ella.
  CHATBOT_SOURCES_LOCAL_ROOT: SOURCES_DIR,
  // Todos los tests comparten IP: sin límite de peticiones.
  CHATBOT_RATE_LIMIT_CHAT_PER_MINUTE: '0',
  CHATBOT_RATE_LIMIT_LOGIN_PER_MINUTE: '0',
})

const backend = (port: number, env: Record<string, string>) => ({
  command: `uv run alembic upgrade head && uv run uvicorn app.main:app --host 127.0.0.1 --port ${port}`,
  cwd: '../backend',
  url: `http://127.0.0.1:${port}/api/v1/health`,
  env,
  reuseExistingServer: !process.env.CI,
  timeout: 120_000,
})

const frontend = (port: number, apiPort: number) => ({
  command: `npm run dev -- --host 127.0.0.1 --port ${port} --strictPort`,
  url: `http://127.0.0.1:${port}`,
  env: { API_PROXY_TARGET: `http://127.0.0.1:${apiPort}` },
  reuseExistingServer: !process.env.CI,
  timeout: 120_000,
})

export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  reporter: process.env.CI ? [['html', { open: 'never' }], ['list']] : 'list',
  use: {
    baseURL: `http://127.0.0.1:${WEB_PORT}`,
    // La del servidor (CHATBOT_TIMEZONE): si no, entre las 23:00 y las 24:00 UTC el «hoy»
    // del navegador (UTC en la CI) y el del registro de preguntas son días distintos.
    timezoneId: 'Europe/Madrid',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
      testIgnore:
        /(chat-start|private-sessions|appearance|config|widget|chatbots|ldap-.*)\.spec\.ts/,
    },
    {
      // Cambia la configuración global del chat (mensaje inicial): se ejecuta después del
      // resto para no alterar los demás tests, que comparten la base de datos.
      name: 'chromium-config-global',
      use: { ...devices['Desktop Chrome'] },
      testMatch: /chat-start\.spec\.ts/,
      dependencies: ['chromium'],
    },
    {
      // Sesiones privadas: cambian cómo acceden todos a la instancia principal. Van al final,
      // tras el resto de proyectos de esa instancia, y dejan el ajuste desactivado.
      name: 'chromium-private-sessions',
      use: { ...devices['Desktop Chrome'] },
      testMatch: /private-sessions\.spec\.ts/,
      dependencies: ['chromium-config-global'],
    },
    {
      // Apariencia: cambia colores y nombre de toda la instancia principal. Va la última
      // y restablece los valores por defecto al terminar.
      name: 'chromium-appearance',
      use: { ...devices['Desktop Chrome'] },
      testMatch: /appearance\.spec\.ts/,
      dependencies: ['chromium-private-sessions'],
    },
    {
      // Configuración de la aplicación (límites, modelos): cambia la de toda la instancia
      // principal. Va después de todos y restablece los valores que toca.
      name: 'chromium-app-config',
      use: { ...devices['Desktop Chrome'] },
      testMatch: /config\.spec\.ts/,
      dependencies: ['chromium-appearance'],
    },
    {
      // Widget para otras webs (#31): activa las sesiones privadas y el widget de la
      // instancia principal. Va después de todos y los deja desactivados.
      name: 'chromium-widget',
      use: { ...devices['Desktop Chrome'] },
      testMatch: /widget\.spec\.ts/,
      dependencies: ['chromium-app-config'],
    },
    {
      // Varios chatbots (#130): con más de uno, «/» pasa a ser la pantalla para elegirlo. Va
      // después de todos y los elimina al terminar.
      name: 'chromium-chatbots',
      use: { ...devices['Desktop Chrome'] },
      testMatch: /\/chatbots\.spec\.ts/,
      dependencies: ['chromium-widget'],
    },
    {
      // Instancia con LDAP (ver arriba): acceso anónimo.
      name: 'chromium-ldap',
      use: { ...devices['Desktop Chrome'], baseURL: `http://127.0.0.1:${LDAP_WEB_PORT}` },
      testMatch: /ldap-.*\.spec\.ts/,
      testIgnore: /ldap-chatbots\.spec\.ts/,
    },
    {
      // Varios chatbots con LDAP (#130), después del resto de la instancia con LDAP.
      name: 'chromium-ldap-chatbots',
      use: { ...devices['Desktop Chrome'], baseURL: `http://127.0.0.1:${LDAP_WEB_PORT}` },
      testMatch: /ldap-chatbots\.spec\.ts/,
      dependencies: ['chromium-ldap'],
    },
  ],
  webServer: [
    backend(API_PORT, backendEnv(dataDir)),
    frontend(WEB_PORT, API_PORT),
    backend(LDAP_API_PORT, {
      ...backendEnv(ldapDataDir),
      CHATBOT_AUTH_MODE: 'ldap',
      CHATBOT_LDAP_URL: 'ldap://127.0.0.1:1',
      CHATBOT_LDAP_USER_BASE_DN: 'ou=people,dc=e2e',
      CHATBOT_LDAP_TIMEOUT_SECONDS: '1',
    }),
    frontend(LDAP_WEB_PORT, LDAP_API_PORT),
    {
      // Web anfitriona del widget (#31), en otro origen: un puerto permitido y otro no.
      command: 'node e2e/widget-host-server.mjs',
      url: 'http://localhost:5199',
      env: { CHATBOT_URL: `http://127.0.0.1:${WEB_PORT}`, PORTS: '5199,5198' },
      reuseExistingServer: !process.env.CI,
    },
  ],
})
