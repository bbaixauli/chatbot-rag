import { expect, test, type Page } from '@playwright/test'
import http from 'node:http'
import type { AddressInfo } from 'node:net'
import { ADMIN_PASSWORD } from './constants.ts'

// Configuración de la aplicación: cambia la de toda la instancia, así que va en su propio
// proyecto, después de los demás (ver playwright.config.ts), y en serie.
test.describe.configure({ mode: 'serial' })

const section = (page: Page, name: string) => page.getByRole('region', { name })

/** Abre un apartado de la configuración (#160). */
async function openSection(page: Page, name: string) {
  await page
    .getByRole('navigation', { name: 'Apartados de la configuración' })
    .getByRole('link', { name })
    .click()
}

async function login(page: Page) {
  await page.goto('/admin/config')
  await page.getByLabel('Usuario').fill('admin')
  await page.getByLabel('Contraseña').fill(ADMIN_PASSWORD)
  await page.getByRole('button', { name: 'Entrar' }).click()
  await expect(page).toHaveURL(/\/admin\/config$/)
}

test.afterEach(async ({ page }) => {
  // Restablece los límites que cambian estos tests (la sesión de admin sigue en el contexto).
  const response = await page.request.put('/api/v1/admin/config/chat', {
    data: { welcome_max_length: 2000 },
  })
  expect(response.ok()).toBe(true)
})

test('prueba la conexión con los modelos configurados', async ({ page }) => {
  await login(page)

  const llm = section(page, 'Modelo de lenguaje')
  await expect(llm.getByLabel('Proveedor')).toHaveValue('fake')
  // Los modelos del servidor (los del simulado) en un desplegable.
  const model = llm.getByRole('combobox', { name: 'Modelo', exact: true })
  await expect(model).toHaveValue('llama3.1')
  await expect(llm.getByText('3 modelos en el servidor.')).toBeVisible()
  await expect(model.getByRole('option')).toHaveText([
    'bge-m3',
    'llama3.1',
    'qwen2.5-vl',
    'Otro (escribir el nombre)…',
  ])
  await llm.getByRole('button', { name: 'Probar conexión' }).click()
  await expect(llm.getByRole('status')).toContainText('responde')

  const embeddings = section(page, 'Embeddings')
  await embeddings.getByRole('button', { name: 'Probar conexión' }).click()
  await expect(embeddings.getByRole('status')).toHaveText(
    'El modelo «fake-hashing» devuelve vectores de 256 dimensiones',
  )
})

test('un límite guardado se aplica de inmediato en otras pantallas', async ({ page }) => {
  await login(page)
  await openSection(page, 'Búsqueda y conversación')
  await expect(page).toHaveURL(/\/admin\/config\/busqueda$/)
  const chat = section(page, 'Conversación')
  const limit = chat.getByLabel('Longitud máxima del mensaje inicial')

  await limit.fill('5')
  await chat.getByRole('button', { name: 'Guardar' }).click()
  await expect(chat.getByRole('status')).toContainText('Cambios guardados.')
  await expect(chat.getByText(/Guardado por admin/)).toBeVisible()

  await page.reload()
  await expect(section(page, 'Conversación').getByLabel(/mensaje inicial/)).toHaveValue('5')

  await page.getByRole('link', { name: 'Mensaje inicial' }).click()
  // Se espera a la página nueva: en la de configuración, «Longitud máxima del mensaje
  // inicial» también encajaría con una búsqueda de etiqueta no exacta.
  await expect(
    page.getByRole('heading', { level: 1, name: 'Mensaje inicial del chat' }),
  ).toBeVisible()
  await page.getByLabel('Mensaje inicial', { exact: true }).fill('Demasiado largo')
  await expect(page.getByText('15 / 5 caracteres')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Guardar' })).toBeDisabled()
})

test('valida los valores antes de guardar', async ({ page }) => {
  await login(page)
  await openSection(page, 'Búsqueda y conversación')
  const rag = section(page, 'Recuperación')

  await rag.getByLabel('Puntuación mínima (0-1)').fill('2')
  await rag.getByRole('button', { name: 'Guardar' }).click()

  await expect(rag.getByText('Debe estar entre 0 y 1.')).toBeVisible()
  await expect(rag.getByRole('alert')).toHaveText('Revisa los campos marcados.')
})

test('no activa LDAP si el directorio no responde', async ({ page }) => {
  await login(page)
  await openSection(page, 'Acceso y seguridad')
  const users = section(page, 'Usuarios')

  await users.getByLabel('Acceso al chat').selectOption('ldap')
  await users.getByLabel('URL del directorio').fill('ldap://127.0.0.1:1')
  await users.getByLabel('Tiempo máximo de espera (segundos)').fill('1')
  await users.getByLabel('Base de búsqueda de usuarios').fill('ou=people,dc=e2e')
  await users.getByRole('button', { name: 'Probar conexión' }).click()
  await expect(users.getByRole('status')).toContainText('No se puede conectar con el directorio')

  await users.getByRole('button', { name: 'Guardar' }).click()
  await expect(users.getByRole('alert')).toContainText('el directorio no responde')

  // Nada ha cambiado: el chat sigue siendo anónimo.
  await page.reload()
  await expect(section(page, 'Usuarios').getByLabel('Acceso al chat')).toHaveValue('none')
})

test('prueba una dirección web sin darla de alta (#162)', async ({ page }) => {
  const server = http.createServer((_, response) => {
    response.writeHead(200, { 'content-type': 'text/html; charset=utf-8' })
    response.end(
      '<html><head><title>Plan de movilidad</title></head><body><main>' +
        '<h1>Plan de movilidad</h1><p>El plan regula el teletrabajo y los desplazamientos.</p>' +
        '</main></body></html>',
    )
  })
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
  const url = `http://127.0.0.1:${(server.address() as AddressInfo).port}/movilidad`
  try {
    await login(page)
    await openSection(page, 'Documentos')
    const web = section(page, 'Documentos web')
    await web.getByRole('textbox', { name: 'Dirección que se prueba' }).fill(url)
    await web.getByRole('button', { name: 'Probar la dirección' }).click()
    await expect(web.getByRole('status')).toContainText(
      'Se puede añadir: página web «Plan de movilidad»',
    )
  } finally {
    server.close()
  }
})

test('historial, exportar e importar la configuración (#165)', async ({ page }) => {
  await login(page)
  await openSection(page, 'Búsqueda y conversación')
  const chat = section(page, 'Conversación')
  await chat.getByLabel('Longitud máxima del mensaje inicial').fill('1500')
  await chat.getByRole('button', { name: 'Guardar' }).click()
  await expect(chat.getByRole('status')).toContainText('Cambios guardados.')

  await chat.getByRole('button', { name: 'Historial' }).click()
  const history = chat.getByRole('region', { name: 'Historial de cambios' })
  await expect(history.getByRole('listitem').first()).toContainText('→ 1500')

  // Se exporta con 1500 y se cambia después.
  await openSection(page, 'General')
  const transfer = section(page, 'Exportar e importar')
  const download = page.waitForEvent('download')
  await transfer.getByRole('link', { name: 'Exportar la configuración' }).click()
  const exported = await (await download).path()
  const changed = await page.request.put('/api/v1/admin/config/chat', {
    data: { welcome_max_length: 1000 },
  })
  expect(changed.ok()).toBe(true)

  await transfer.getByLabel('Fichero que se importa').setInputFiles(exported)
  await expect(transfer.getByRole('checkbox', { name: 'Conversación' })).toBeChecked()
  await expect(transfer.getByText('1000 → 1500')).toBeVisible()
  await expect(transfer.getByText(/Sin cambios: General, Modelo de lenguaje/)).toBeVisible()
  await transfer.getByRole('button', { name: 'Importar lo marcado' }).click()
  await expect(transfer.getByRole('status')).toContainText('Importación terminada.')

  // Se vuelve a la versión anterior a la importación.
  await openSection(page, 'Búsqueda y conversación')
  await expect(chat.getByLabel('Longitud máxima del mensaje inicial')).toHaveValue('1500')
  await chat.getByRole('button', { name: 'Historial' }).click()
  page.once('dialog', (dialog) => void dialog.accept())
  await history.getByRole('button', { name: 'Restaurar' }).first().click()
  await expect(chat.getByRole('status')).toContainText('Cambios guardados.')
  await expect(chat.getByLabel('Longitud máxima del mensaje inicial')).toHaveValue('1000')
})
