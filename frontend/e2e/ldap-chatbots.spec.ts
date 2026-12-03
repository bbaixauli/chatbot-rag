import { expect, test, type APIRequestContext } from '@playwright/test'
import { ADMIN_PASSWORD } from './constants.ts'

// Varios chatbots con LDAP (#130): el acceso anónimo se ofrece si algún chatbot lo permite, y
// entonces solo se pueden usar esos. (El directorio no existe en esta instancia: los grupos
// se prueban en el backend y en scripts/ldap-smoke.sh.)
test.describe.configure({ mode: 'serial' })

let admin: APIRequestContext
const SLUGS = ['e2e-abierto', 'e2e-publico', 'e2e-grupo']

async function allow(slug: string, anonymous: boolean) {
  const response = await admin.put(`/api/v1/admin/access?chatbot=${slug}`, {
    data: { anonymous_allowed: anonymous },
  })
  expect(response.ok(), await response.text()).toBe(true)
}

test.beforeAll(async ({ playwright }, testInfo) => {
  admin = await playwright.request.newContext({ baseURL: String(testInfo.project.use.baseURL) })
  const login = await admin.post('/api/v1/admin/session', {
    data: { username: 'admin', password: ADMIN_PASSWORD },
  })
  expect(login.ok()).toBe(true)
  for (const slug of SLUGS) {
    const response = await admin.post('/api/v1/admin/chatbots', {
      data: {
        slug,
        title: `Título ${slug}`,
        ldap_group_dn: slug === 'e2e-grupo' ? 'cn=grupo,dc=e2e' : null,
      },
    })
    expect(response.status(), await response.text()).toBe(201)
  }
})

test.afterAll(async () => {
  for (const slug of SLUGS) await admin.delete(`/api/v1/admin/chatbots/${slug}`)
  await admin.dispose()
})

test('el acceso anónimo solo se ofrece si lo permite algún chatbot', async ({ page }) => {
  const button = page.getByRole('button', { name: 'Acceder de forma anónima' })
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Iniciar sesión' })).toBeVisible()
  await expect(button).toHaveCount(0)

  // Un solo chatbot anónimo: se entra directamente en él.
  await allow('e2e-abierto', true)
  await page.reload()
  await button.click()
  await expect(page.getByLabel('Escribe tu mensaje')).toBeVisible()
  const listed = (await (await page.request.get('/api/v1/chatbots')).json()) as { slug: string }[]
  expect(listed.map((c) => c.slug)).toEqual(['e2e-abierto'])

  // Con dos se elige, y solo entre esos.
  await allow('e2e-publico', true)
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Elige un chatbot' })).toBeVisible()
  await expect(page.getByRole('list', { name: 'Elige un chatbot' }).getByRole('link')).toHaveText([
    'Título e2e-abierto',
    'Título e2e-publico',
  ])
  for (const slug of ['general', 'e2e-grupo']) {
    await page.goto(`/b/${slug}`)
    await expect(page.getByRole('alert')).toContainText('no tienes acceso')
  }

  // Al quitarlo de todos se cierra la sesión anónima.
  await allow('e2e-abierto', false)
  await allow('e2e-publico', false)
  await page.goto('/')
  await expect(page).toHaveURL(/\/login$/)
  await expect(button).toHaveCount(0)
})
