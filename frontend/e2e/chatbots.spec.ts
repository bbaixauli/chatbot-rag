import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'
import { ADMIN_PASSWORD } from './constants.ts'

// Crea un chatbot y lo borra al terminar: el resto de los tests usa uno solo.
test('se crea un chatbot con su propio prompt y se elimina', async ({ page }) => {
  page.on('dialog', (dialog) => dialog.accept())
  await page.goto('/admin')
  await page.getByLabel('Usuario').fill('admin')
  await page.getByLabel('Contraseña').fill(ADMIN_PASSWORD)
  await page.getByRole('button', { name: 'Entrar' }).click()
  await page.getByRole('link', { name: 'Chatbots' }).click()

  const form = page.getByRole('form', { name: 'Nuevo chatbot' })
  await form.getByLabel('Identificador').fill('e2e-rrhh')
  await form.getByLabel('Título').fill('Recursos E2E')
  await form.getByRole('button', { name: 'Crear chatbot' }).click()
  await expect(page.getByRole('status')).toContainText('«Recursos E2E» creado')
  const scan = await new AxeBuilder({ page }).analyze()
  expect(scan.violations).toEqual([])

  await page
    .getByRole('navigation', { name: 'Secciones de Recursos E2E' })
    .getByRole('link', { name: 'Prompt de sistema' })
    .click()
  await expect(page.getByLabel('Chatbot', { exact: true })).toHaveValue('e2e-rrhh')
  await page.getByRole('textbox', { name: 'Prompt de sistema' }).fill('Prompt de RRHH')
  await page.getByRole('button', { name: 'Guardar' }).click()
  await expect(page.getByText('Prompt guardado.')).toBeVisible()
  await page.getByLabel('Chatbot', { exact: true }).selectOption('')
  await expect(page.getByRole('textbox', { name: 'Prompt de sistema' })).not.toHaveValue(
    'Prompt de RRHH',
  )

  await page.getByRole('link', { name: 'Chatbots' }).click()
  await page.getByRole('button', { name: 'Eliminar Recursos E2E' }).click()
  await expect(page.getByRole('status')).toContainText('Chatbot eliminado')
  await expect(page.getByText('Recursos E2E')).toBeHidden()
})
