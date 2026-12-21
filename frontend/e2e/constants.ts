// Credenciales del administrador en el entorno E2E (solo para tests).
export const ADMIN_PASSWORD = 'e2e-secreto'

// Carpeta del servidor para los orígenes sincronizados (#179): la crea y llena el test.
export const SOURCES_DIR = `${process.env.TMPDIR ?? '/tmp'}/chatbot-e2e-origenes`
