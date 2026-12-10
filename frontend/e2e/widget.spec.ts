import AxeBuilder from '@axe-core/playwright'
import { type APIRequestContext, expect, type Page, test } from '@playwright/test'
import { ADMIN_PASSWORD } from './constants.ts'

// Widget para otras webs (#31): se incluye en una web de OTRO origen (otra dirección y
// puerto que el chatbot), servida por e2e/widget-host-server.mjs. En desarrollo, el script
// /widget/chatbot.js carga el código fuente del widget (ver vite.config.ts).

// Los de la web anfitriona en playwright.config.ts.
const WIDGET_HOST_PORTS = [5199, 5198]
const HOST = `http://localhost:${WIDGET_HOST_PORTS[0]}`
const OTHER_HOST = `http://localhost:${WIDGET_HOST_PORTS[1]}`

test.describe.configure({ mode: 'serial' })

let admin: APIRequestContext
let chatbot: string

async function put(path: string, data: unknown) {
  const response = await admin.put(`/api/v1${path}`, { data })
  expect(response.ok(), await response.text()).toBe(true)
}

test.beforeAll(async ({ playwright }, testInfo) => {
  chatbot = String(testInfo.project.use.baseURL)
  admin = await playwright.request.newContext({ baseURL: chatbot })
  const login = await admin.post('/api/v1/admin/session', {
    data: { username: 'admin', password: ADMIN_PASSWORD },
  })
  expect(login.ok()).toBe(true)
  // Un documento propio, para que la respuesta tenga fuentes.
  const upload = await admin.post('/api/v1/admin/documents', {
    multipart: {
      files: {
        name: `widget-${Date.now()}.md`,
        mimeType: 'text/markdown',
        buffer: Buffer.from(`# Teletrabajo\n\nSe pueden teletrabajar dos días (${Date.now()}).\n`),
      },
    },
  })
  expect(upload.ok(), await upload.text()).toBe(true)
  const [{ document }] = (await upload.json()) as Array<{ document: { id: string } }>
  await expect
    .poll(async () => {
      const response = await admin.get(`/api/v1/admin/documents/${document.id}`)
      return ((await response.json()) as { status: string }).status
    })
    .toBe('ready')

  await put('/admin/access', { private_sessions: true })
  await put('/admin/widget', { enabled: true, allowed_origins: [HOST], title: 'Asistente' })
})

test.afterAll(async () => {
  await put('/admin/widget', { enabled: false, allowed_origins: [] })
  await put('/admin/access', { private_sessions: false })
  await admin.dispose()
})

/** Página de la web anfitriona (servida por e2e/widget-host-server.mjs). */
async function hostWeb(page: Page, origin = HOST) {
  await page.goto(`${origin}/`)
}

async function ask(page: Page, question: string) {
  await page.getByRole('textbox', { name: 'Escribe tu pregunta' }).fill(question)
  await page.getByRole('textbox', { name: 'Escribe tu pregunta' }).press('Enter')
  const log = page.getByRole('log')
  await expect(log).toHaveAttribute('aria-busy', 'false')
  await expect(log).toContainText(`Respuesta simulada a: ${question}`)
}

async function expectAccessible(page: Page) {
  const results = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
    .analyze()
  const serious = results.violations
    .filter((v) => v.impact === 'serious' || v.impact === 'critical')
    .map((v) => `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target.join(' ')).join(', ')}`)
  expect(serious).toEqual([])
}

test('se usa desde una web de un origen permitido y la conversación sigue al navegar', async ({
  page,
}) => {
  await hostWeb(page)
  const launcher = page.getByRole('button', { name: 'Abrir el chat' })
  await launcher.click()
  await expect(page.getByRole('dialog', { name: 'Asistente' })).toBeVisible()
  await expect(page.getByRole('textbox', { name: 'Escribe tu pregunta' })).toBeFocused()

  const question = `¿Cuántos días se puede teletrabajar? ${Date.now()}`
  await ask(page, question)

  // Las fuentes enlazan al original firmado, que se abre sin sesión.
  const source = page.locator('.fuentes a').first()
  const href = await source.getAttribute('href')
  expect(href).toContain('/api/v1/widget/documents/')
  expect((await page.request.get(href!)).status()).toBe(200)

  // Otra página de la misma web: el panel sigue abierto con la conversación.
  await page.getByRole('link', { name: 'Otra página' }).click()
  await expect(page).toHaveURL(`${HOST}/otra`)
  await expect(page.getByRole('log')).toContainText(question)
  await ask(page, 'Y con cuánta antelación')

  await page.getByRole('button', { name: 'Nueva conversación' }).click()
  await expect(page.getByRole('log')).not.toContainText(question)

  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toBeHidden()
  await expect(launcher).toBeFocused()
})

test('tiene el mismo tamaño aunque la web cambie su tamaño de letra raíz (#143)', async ({
  page,
}) => {
  const sizes = async () => {
    const launcher = await page.getByRole('button', { name: 'Abrir el chat' }).boundingBox()
    await page.getByRole('button', { name: 'Abrir el chat' }).click()
    const panel = await page.getByRole('dialog', { name: 'Asistente' }).boundingBox()
    await page.keyboard.press('Escape')
    return { launcher, panel }
  }
  await page.setViewportSize({ width: 1280, height: 800 })
  await hostWeb(page)
  const normal = await sizes()
  expect(normal.launcher?.width).toBe(56)
  expect(normal.panel?.width).toBe(384)

  for (const size of ['10px', '20px']) {
    await page.addStyleTag({ content: `html { font-size: ${size}; }` })
    expect(await sizes()).toEqual(normal)
  }
})

test('no aparece en una web que no está entre los orígenes permitidos', async ({ page }) => {
  const config = page.waitForResponse((r) => r.url().endsWith('/api/v1/widget/config'))
  await hostWeb(page, OTHER_HOST)
  expect((await config).status()).toBe(403)
  await expect(page.getByRole('button', { name: 'Abrir el chat' })).toHaveCount(0)
})

for (const viewport of [
  { name: 'escritorio', width: 1280, height: 800 },
  { name: 'móvil (320 px)', width: 320, height: 640 },
]) {
  test(`accesibilidad del widget abierto en ${viewport.name}`, async ({ page }) => {
    await page.setViewportSize({ width: viewport.width, height: viewport.height })
    await hostWeb(page)
    await page.getByRole('button', { name: 'Abrir el chat' }).click()
    await ask(page, `Pregunta de accesibilidad ${Date.now()}`)
    await expectAccessible(page)
    const overflow = await page.evaluate<number>(
      'document.documentElement.scrollWidth - document.documentElement.clientWidth',
    )
    expect(overflow).toBeLessThanOrEqual(0)
  })
}

test('deja de mostrarse al desactivar las sesiones anónimas', async ({ page }) => {
  await put('/admin/access', { private_sessions: false })
  const config = page.waitForResponse((r) => r.url().endsWith('/api/v1/widget/config'))
  await hostWeb(page)
  expect((await config).status()).toBe(403)
  await expect(page.getByRole('button', { name: 'Abrir el chat' })).toHaveCount(0)
})
