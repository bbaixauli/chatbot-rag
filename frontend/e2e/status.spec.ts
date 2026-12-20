import { expect, test } from '@playwright/test'
import { ADMIN_PASSWORD } from './constants.ts'

// Estado de la instalación (#162), con el backend real (modelo y embeddings simulados).
test('la página de estado comprueba los servicios y revisa los originales', async ({ page }) => {
  await page.goto('/admin/login')
  await page.getByLabel('Usuario').fill('admin')
  await page.getByLabel('Contraseña').fill(ADMIN_PASSWORD)
  await page.getByRole('button', { name: 'Entrar' }).click()
  await page
    .getByRole('navigation', { name: 'Administración' })
    .getByRole('link', { name: 'Estado' })
    .click()
  await expect(
    page.getByRole('heading', { level: 1, name: 'Estado de la instalación' }),
  ).toBeVisible()

  const services = page.getByRole('region', { name: 'Servicios' })
  await expect(services.getByRole('listitem').filter({ hasText: 'Base de datos' })).toContainText(
    'Funciona',
  )
  await services.getByRole('button', { name: 'Probar todo' }).click()
  await expect(
    services.getByRole('listitem').filter({ hasText: 'Modelo de lenguaje' }),
  ).toContainText('Funciona')
  await expect(services.getByRole('listitem').filter({ hasText: 'Embeddings' })).toContainText(
    'devuelve vectores',
  )

  const storage = page.getByRole('region', { name: 'Almacenamiento' })
  await expect(storage).toContainText('En el servidor:')
  await storage.getByRole('button', { name: 'Revisar los originales' }).click()
  // Un entorno recién creado no tiene subidas abandonadas ni originales perdidos.
  await expect(storage.getByText('Los originales están bien.')).toBeVisible()

  // Con la base de datos migrada (como en el servidor), la migración está al día.
  await expect(page.getByRole('region', { name: 'Versión' })).toContainText('(al día)')
})
