import AxeBuilder from '@axe-core/playwright'
import { expect, test, type APIRequestContext, type Page } from '@playwright/test'
import { ADMIN_PASSWORD } from './constants.ts'

// Varios chatbots (#130). Los crea y los deja eliminados o desactivados: el resto de los
// proyectos, que van antes, usan uno solo.
test.describe.configure({ mode: 'serial' })

const HOST = 'http://localhost:5199'
const SLUG = 'e2e-rrhh'
const TITLE = 'Recursos E2E'

const history = (page: Page) =>
  page.getByRole('navigation', { name: 'Historial de conversaciones' })

async function expectAccessible(page: Page) {
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
}

async function ask(page: Page, question: string) {
  await page.getByLabel('Escribe tu mensaje').fill(question)
  await page.getByLabel('Escribe tu mensaje').press('Enter')
  await expect(history(page).getByRole('link', { name: question })).toBeVisible()
}

let admin: APIRequestContext

test.beforeAll(async ({ playwright }, testInfo) => {
  admin = await playwright.request.newContext({ baseURL: String(testInfo.project.use.baseURL) })
  const login = await admin.post('/api/v1/admin/session', {
    data: { username: 'admin', password: ADMIN_PASSWORD },
  })
  expect(login.ok()).toBe(true)
})

test.afterAll(async () => {
  // Con conversaciones no se puede eliminar: se desactiva.
  await admin.patch(`/api/v1/admin/chatbots/${SLUG}`, { data: { enabled: false } })
  await admin.put('/api/v1/admin/access', { data: { private_sessions: false } })
  await admin.dispose()
})

test('se crea un chatbot con su propio prompt y se elimina', async ({ page }) => {
  page.on('dialog', (dialog) => void dialog.accept())
  await page.goto('/admin')
  await page.getByLabel('Usuario').fill('admin')
  await page.getByLabel('Contraseña').fill(ADMIN_PASSWORD)
  await page.getByRole('button', { name: 'Entrar' }).click()
  await page.getByRole('link', { name: 'Chatbots' }).click()

  const form = page.getByRole('form', { name: 'Nuevo chatbot' })
  await form.getByLabel('Identificador').fill('e2e-borrar')
  await form.getByLabel('Título').fill('Para borrar')
  await form.getByRole('button', { name: 'Crear chatbot' }).click()
  await expect(page.getByRole('status')).toContainText('«Para borrar» creado')
  await expectAccessible(page)

  await page
    .getByRole('navigation', { name: 'Secciones de Para borrar' })
    .getByRole('link', { name: 'Prompt de sistema' })
    .click()
  // El selector está en el menú, junto a las secciones del chatbot (#160).
  const select = page.getByRole('combobox', { name: 'Chatbot que se administra' })
  await expect(select).toHaveValue('e2e-borrar')
  await page.getByRole('textbox', { name: 'Prompt de sistema' }).fill('Prompt propio')
  await page.getByRole('button', { name: 'Guardar' }).click()
  await expect(page.getByText('Prompt guardado.')).toBeVisible()
  await select.selectOption('')
  await expect(page.getByRole('textbox', { name: 'Prompt de sistema' })).not.toHaveValue(
    'Prompt propio',
  )

  await page.getByRole('link', { name: 'Chatbots' }).click()
  await page.getByRole('button', { name: 'Eliminar Para borrar' }).click()
  await expect(page.getByRole('status')).toContainText('Chatbot eliminado')
})

test('con varios se elige y cada uno tiene su historial', async ({ page }) => {
  const created = await admin.post('/api/v1/admin/chatbots', {
    data: { slug: SLUG, title: TITLE, description: 'Permisos y vacaciones' },
  })
  expect(created.status(), await created.text()).toBe(201)
  const upload = await admin.post(`/api/v1/admin/documents?chatbot=${SLUG}`, {
    multipart: {
      files: {
        name: 'permisos.md',
        mimeType: 'text/markdown',
        buffer: Buffer.from('# Permisos\n\nTexto de permisos.\n'),
      },
    },
  })
  expect(upload.ok()).toBe(true)

  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Elige un chatbot' })).toBeVisible()
  await expect(page.getByText('Permisos y vacaciones')).toBeVisible()
  await expectAccessible(page)
  await page.getByRole('link', { name: TITLE }).click()
  await expect(page).toHaveURL(new RegExp(`/b/${SLUG}$`))
  const question = `Pregunta de RRHH ${Date.now()}`
  await ask(page, question)
  await expect(page).toHaveURL(new RegExp(`/b/${SLUG}/c/[0-9a-f-]{36}$`))
  const id = new URL(page.url()).pathname.split('/').at(-1)!
  await expectAccessible(page)

  // El otro chatbot no la tiene, ni sus documentos.
  await page.getByRole('link', { name: 'Cambiar de chatbot' }).click()
  await page
    .getByRole('list', { name: 'Elige un chatbot' })
    .getByRole('link', { name: 'Chatbot RAG' })
    .click()
  await expect(page).toHaveURL(/\/b\/general$/)
  await expect(page.getByLabel('Escribe tu mensaje')).toBeVisible()
  await expect(history(page).getByRole('link', { name: question })).toHaveCount(0)
  const documents = async (slug: string) =>
    (await (await page.request.get(`/api/v1/documents?chatbot=${slug}`)).text()).includes(
      'permisos.md',
    )
  await expect.poll(() => documents(SLUG)).toBe(true)
  expect(await documents('general')).toBe(false)

  // Los enlaces sin chatbot llevan al suyo.
  await page.goto(`/c/${id}`)
  await expect(page).toHaveURL(new RegExp(`/b/${SLUG}/c/${id}$`))
  await expect(history(page).getByRole('link', { name: question })).toBeVisible()
})

test('el widget usa el chatbot que indica la web', async ({ page }) => {
  await admin.put('/api/v1/admin/access', { data: { private_sessions: true } })
  const saved = await admin.put(`/api/v1/admin/widget?chatbot=${SLUG}`, {
    data: { enabled: true, allowed_origins: [HOST], title: 'Asistente de RRHH' },
  })
  expect(saved.ok()).toBe(true)

  await page.goto(`${HOST}/?chatbot=${SLUG}`)
  await page.getByRole('button', { name: 'Abrir el chat' }).click()
  await expect(page.getByRole('dialog', { name: 'Asistente de RRHH' })).toBeVisible()
  const input = page.getByRole('textbox', { name: 'Escribe tu pregunta' })
  await input.fill('¿Qué permisos hay?')
  await input.press('Enter')
  await expect(page.getByRole('log')).toContainText('Respuesta simulada a: ¿Qué permisos hay?')

  // El del predeterminado no está activado: en la misma web no aparece.
  const config = page.waitForResponse((r) => r.url().endsWith('/api/v1/widget/config'))
  await page.goto(`${HOST}/`)
  expect((await config).status()).toBe(403)
})

test('al desactivar un chatbot deja de poder usarse', async ({ page }) => {
  await admin.patch(`/api/v1/admin/chatbots/${SLUG}`, { data: { enabled: false } })
  await page.goto(`/b/${SLUG}`)
  await expect(page.getByRole('alert')).toContainText('no tienes acceso')
  // Queda uno: se entra directamente.
  await page.goto('/')
  await expect(page.getByLabel('Escribe tu mensaje')).toBeVisible()
  await expect(page.getByRole('link', { name: 'Cambiar de chatbot' })).toHaveCount(0)
})
