// CA de confianza para npm al construir la imagen, por si la red sale por un proxy que
// inspecciona TLS (vuelve a firmar las conexiones con su propia CA).
//
// Escribe en SALIDA el bundle público de la imagen más, si los hay:
//   - los certificados .crt o .pem de la carpeta DIR (docker/ca/ del frontend);
//   - si CA_PROXY tiene un proxy (host:puerto o http://usuario:clave@host:puerto), el último
//     certificado de la cadena que presenta CA_HOST a través de él (la CA raíz del proxy).
// Sin ninguno de los dos, el bundle queda igual que el de la imagen y la construcción no cambia.
//
// Uso: node ca-corporativa.mjs DIR SALIDA
import { X509Certificate } from 'node:crypto'
import { existsSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import http from 'node:http'
import { join } from 'node:path'
import tls from 'node:tls'

const BUNDLE_PUBLICO = '/etc/ssl/certs/ca-certificates.crt'
const ESPERA_MS = 20_000

const [dir, salida] = process.argv.slice(2)
const proxy = (process.env.CA_PROXY ?? '').trim()
const host = (process.env.CA_HOST ?? '').trim() || 'registry.npmjs.org'

function pemsDe(texto, origen) {
  const pems = texto.match(/-----BEGIN CERTIFICATE-----[\s\S]+?-----END CERTIFICATE-----/g) ?? []
  if (pems.length === 0) throw new Error(`${origen} no contiene ningún certificado PEM`)
  for (const pem of pems) new X509Certificate(pem) // falla si alguno está mal
  return pems
}

function describe(pem) {
  const cert = new X509Certificate(pem)
  return `${cert.subject.replaceAll('\n', ', ')} (caduca ${cert.validTo})`
}

/** Último certificado de la cadena que presenta `destino` a través del proxy HTTP `direccion`. */
function caDelProxy(direccion, destino) {
  const url = new URL(direccion.includes('://') ? direccion : `http://${direccion}`)
  const cabeceras = { host: `${destino}:443` }
  if (url.username) {
    const credenciales = `${decodeURIComponent(url.username)}:${decodeURIComponent(url.password)}`
    cabeceras['proxy-authorization'] = `Basic ${Buffer.from(credenciales).toString('base64')}`
  }
  return new Promise((resolve, reject) => {
    const peticion = http.request({
      host: url.hostname,
      port: url.port || 80,
      method: 'CONNECT',
      path: `${destino}:443`,
      headers: cabeceras,
      timeout: ESPERA_MS,
    })
    peticion.on('timeout', () => peticion.destroy(new Error('el proxy no responde')))
    peticion.on('error', reject)
    peticion.on('connect', (respuesta, socket) => {
      if (respuesta.statusCode !== 200) {
        socket.destroy()
        reject(new Error(`el proxy respondió ${respuesta.statusCode} a CONNECT ${destino}:443`))
        return
      }
      // Sin verificar: justo se busca la CA que aún no es de confianza.
      const conexion = tls.connect({ socket, servername: destino, rejectUnauthorized: false })
      conexion.setTimeout(ESPERA_MS, () => conexion.destroy(new Error('sin respuesta TLS')))
      conexion.on('error', reject)
      conexion.on('secureConnect', () => {
        const cadena = []
        let cert = conexion.getPeerCertificate(true)
        while (cert?.raw && !cadena.some((c) => c.fingerprint256 === cert.fingerprint256)) {
          cadena.push(cert)
          cert = cert.issuerCertificate
        }
        conexion.end()
        if (cadena.length === 0) {
          reject(new Error(`${destino} no presentó certificados`))
          return
        }
        const ultimo = new X509Certificate(cadena.at(-1).raw)
        if (!ultimo.ca) {
          // El proxy envía solo el certificado del servidor, sin su CA: no hay de dónde sacarla.
          reject(
            new Error(
              `el proxy no envía su CA (solo «${ultimo.subject.replaceAll('\n', ', ')}», ` +
                `emitido por «${ultimo.issuer.replaceAll('\n', ', ')}»); copia esa CA en docker/ca/`,
            ),
          )
          return
        }
        resolve(ultimo.toString())
      })
    })
    peticion.end()
  })
}

const extra = []
if (dir && existsSync(dir)) {
  for (const nombre of readdirSync(dir).sort()) {
    if (!/\.(crt|pem)$/i.test(nombre)) continue
    try {
      for (const pem of pemsDe(readFileSync(join(dir, nombre), 'utf8'), nombre)) {
        extra.push(pem)
        console.log(`CA de ${nombre}: ${describe(pem)}`)
      }
    } catch (error) {
      console.error(`Certificado no válido en docker/ca/: ${error.message}`)
      process.exit(1)
    }
  }
}
if (proxy) {
  try {
    const pem = await caDelProxy(proxy, host)
    extra.push(pem)
    console.log(`CA del proxy (vía ${host}): ${describe(pem)}`)
  } catch (error) {
    console.error(`No se pudo obtener la CA del proxy indicado en CA_PROXY: ${error.message}`)
    process.exit(1)
  }
}

const publico = existsSync(BUNDLE_PUBLICO) ? readFileSync(BUNDLE_PUBLICO, 'utf8').trimEnd() : ''
writeFileSync(salida, [publico, ...extra].filter(Boolean).join('\n') + '\n')
if (extra.length === 0) console.log('Sin CA adicionales: solo las públicas.')
