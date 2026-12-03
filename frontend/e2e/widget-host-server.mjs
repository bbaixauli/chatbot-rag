// Web anfitriona para los E2E del widget (#31): otro origen que el chatbot. Cualquier ruta
// devuelve una página que incluye el script del widget. Escucha en dos puertos: uno está
// entre los orígenes permitidos y el otro no (ver widget.spec.ts).
import { createServer } from 'node:http'

const chatbot = process.env.CHATBOT_URL
const ports = (process.env.PORTS ?? '').split(',').map(Number)

// Con `?chatbot=` en la página, el script indica ese chatbot (#130).
const page = (slug) => `<!doctype html>
<html lang="es">
  <head><meta charset="utf-8"><title>Web de la organización</title></head>
  <body>
    <main>
      <h1>Web de la organización</h1>
      <p><a href="/otra">Otra página</a></p>
    </main>
    <script src="${chatbot}/widget/chatbot.js"${slug ? ` data-chatbot="${slug}"` : ''} async></script>
  </body>
</html>
`

for (const port of ports) {
  createServer((req, res) => {
    const slug = new URL(req.url ?? '/', 'http://localhost').searchParams.get('chatbot') ?? ''
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' })
    res.end(page(slug.replace(/[^a-z0-9-]/g, '')))
  }).listen(port)
}
