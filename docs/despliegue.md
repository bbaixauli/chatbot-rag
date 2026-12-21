# Despliegue con Docker

Guía para instalar, actualizar y mantener el chatbot en un servidor con Docker.

## Arquitectura

```
navegador ──► frontend (nginx :8080) ──► /api/* ──► backend (FastAPI :8000)
                │                                     │
                └ SPA compilada                       └ volumen chatbot-data (/data)
                                                        ├ app.db       base de datos SQLite
                                                        ├ uploads/     documentos originales
                                                        ├ chroma/      índice vectorial
                                                        └ backups/     copias de seguridad
```

- **frontend**: nginx sirve la aplicación web y redirige `/api` al backend. Es el único
  contenedor que publica un puerto.
- **backend**: API, indexación de documentos y acceso al modelo. Al arrancar aplica las
  migraciones de la base de datos y reanuda las indexaciones pendientes.
- El servidor de IA (LiteLLM, vLLM, Ollama…) es externo. Su URL, modelos y claves se configuran
  en la administración (ver [Configuración de la aplicación](#configuración-de-la-aplicación)).

> El backend (API) debe ejecutarse con **una sola réplica**: el límite de peticiones se guarda
> en memoria. Para repartir la indexación entre varios procesos, usa el despliegue escalado
> (ver [Escalado](#escalado-qdrant-y-workers)).

## Escalado: Qdrant y workers

Con muchos documentos, o si la indexación ralentiza la API, el despliegue escalado mueve:

- el **índice vectorial** de ChromaDB (embebido en la API) a un servidor **Qdrant**, y
- la **indexación** a uno o varios **workers** que leen una cola de **Redis** (arq), de modo que
  subir o reindexar documentos no consume recursos de la API.

```
navegador ─► frontend (nginx) ─► backend (API) ──► Redis (cola) ──► worker × N
                                     │  │                                │  │
                                     │  └────────── Qdrant (índice) ◄────┘  │
                                     └──── volumen /data (BD y ficheros) ◄──┘
```

```bash
docker compose -f docker-compose.yml -f docker-compose.escalado.yml up -d --build
# Varios workers:
CHATBOT_WORKERS=3 docker compose -f docker-compose.yml -f docker-compose.escalado.yml up -d
```

El fichero `docker-compose.escalado.yml` añade Redis, Qdrant y el servicio `worker` (misma imagen
que el backend con el extra `escalado`), y configura `CHATBOT_VECTOR_STORE=qdrant` y
`CHATBOT_TASK_RUNNER=arq`. Para no repetir `-f` en cada comando, define en `.env`:

```dotenv
COMPOSE_FILE=docker-compose.yml:docker-compose.escalado.yml
```

(en Windows, separa los ficheros con `;`).

Notas:

- **Paso desde el despliegue normal**: tras arrancar el escalado, pulsa **Reindexar todo** en
  *Administración → Documentos* para llevar el índice a Qdrant.
- Cada worker indexa hasta `CHATBOT_INDEXING_CONCURRENCY` documentos a la vez (2 por defecto).
  Si un worker se detiene a mitad de un documento, el trabajo se reintenta (hasta 3 veces).
- La API y los workers comparten la base de datos. Con SQLite (en modo WAL) solo uno escribe a
  la vez: con varios workers, usa [PostgreSQL](#base-de-datos-postgresql). Para Qdrant o Redis
  externos, cambia `CHATBOT_QDRANT_URL` (y `CHATBOT_QDRANT_API_KEY`, solo con `https://`) y
  `CHATBOT_REDIS_URL`.
- Las copias de seguridad funcionan igual. Al restaurar se vacían también las colecciones de Qdrant,
  y los workers reindexan los documentos.
- `scripts/escalado-smoke.sh` comprueba este despliegue con dos workers.

## Originales en S3

Por defecto, los originales de los documentos se guardan en el volumen de datos
(`/data/uploads`). También se pueden guardar en un almacenamiento compatible con S3: un
**RustFS** propio (`docker-compose.s3.yml`), MinIO, Garage o el S3 que ya tenga la
organización. Tiene sentido si la API y los workers corren en máquinas distintas, o si la
organización ya hace copias del almacenamiento; en una sola máquina, el volumen de datos es más
sencillo.

```
backend (API) ─┐                      ┌─ bucket chatbot-rag
               ├──► S3 (RustFS…) ─────┤   └ documentos/<id>.pdf, <id>.docx…
worker × N ────┘                      └─ solo en la red interna
```

Con RustFS en un contenedor, añade a `.env`:

```dotenv
CHATBOT_FILE_STORE=s3
CHATBOT_S3_ENDPOINT_URL=http://rustfs:9000
CHATBOT_S3_ACCESS_KEY=chatbot
# Genera una con: python -c "import secrets; print(secrets.token_urlsafe(24))"
CHATBOT_S3_SECRET_KEY=...
```

y arranca con el fichero de S3:

```bash
docker compose -f docker-compose.yml -f docker-compose.s3.yml up -d --build
# Con el escalado, los tres ficheros y el extra de los dos:
CHATBOT_UV_EXTRAS="escalado s3" docker compose -f docker-compose.yml \
  -f docker-compose.escalado.yml -f docker-compose.s3.yml up -d --build
```

`docker-compose.s3.yml` añade RustFS (sin publicar puertos ni la consola web) y construye la
imagen con el extra `s3`. Las mismas claves de `.env` son las del administrador de RustFS. El
bucket (`CHATBOT_S3_BUCKET`, `chatbot-rag` por defecto) se crea al arrancar si no existe.

Con un S3 de la organización, no uses `docker-compose.s3.yml`: construye la imagen con
`CHATBOT_UV_EXTRAS=s3` y configura en `.env`:

| Variable | Valor |
|---|---|
| `CHATBOT_S3_ENDPOINT_URL` | Dirección del servidor (`https://s3.organizacion.es`); vacía, AWS |
| `CHATBOT_S3_REGION` | Región (`us-east-1` por defecto; la mayoría de servidores propios la ignoran) |
| `CHATBOT_S3_BUCKET` | Bucket (si no existe, la cuenta necesita permiso para crearlo) |
| `CHATBOT_S3_PREFIX` | Delante de cada original (`documentos/` por defecto): permite compartir el bucket |
| `CHATBOT_S3_ACCESS_KEY`, `CHATBOT_S3_SECRET_KEY` | Cuenta con permiso de leer, escribir, borrar y listar en el bucket |
| `CHATBOT_S3_CA_CERT_FILE` | CA que firma el certificado del servidor, si es de la organización (en el volumen de datos, p. ej. `/data/certs/ca-s3.pem`) |

En producción no se admiten las claves de ejemplo (`rustfsadmin`, `minioadmin` ni la de
`.env.example`).

Funcionamiento:

- Los originales se sirven a través del backend, que comprueba quién puede verlos; el bucket
  no necesita ser accesible desde los navegadores. Los PDF se abren en la página citada
  (peticiones `Range`).
- Para indexar, el backend o el worker descarga el original a un temporal del volumen de datos
  y lo borra al terminar.
- Si S3 no responde, la aplicación arranca igualmente (el log lo indica). Las subidas fallan,
  los enlaces a los originales responden «El almacenamiento de los documentos no responde» y
  una reindexación conserva la versión anterior del documento con el error a la vista.
- `python -m app.storage check` comprueba el acceso al bucket y lista lo que sobra o falta
  (ver [Carpeta de los originales](#carpeta-de-los-originales)).

### Pasar los originales a S3 (y volver)

`python -m app.storage migrate` copia los originales del volumen de datos al S3 de
`CHATBOT_S3_*` (`--to s3`) o al revés (`--to local`). Comprueba cada original con su SHA-256,
no borra nada del origen y se salta lo que ya está en el destino, así que se puede repetir:

```bash
# 1. Con la configuración de S3 en .env pero CHATBOT_FILE_STORE=local, y la aplicación en
#    marcha: copia lo que hay.
docker compose -f docker-compose.yml -f docker-compose.s3.yml up -d --build
docker compose exec backend python -m app.storage migrate --to s3
# 2. Para la API (y los workers) y copia lo subido mientras tanto.
docker compose stop backend
docker compose run --rm --no-deps backend python -m app.storage migrate --to s3
# 3. CHATBOT_FILE_STORE=s3 en .env y arranca.
docker compose up -d
```

Para volver al disco, lo mismo con `--to local` y `CHATBOT_FILE_STORE=local`. Cuando todo
funcione, borra los originales del almacenamiento que ya no se usa (la carpeta
`/data/uploads` o el bucket). Si algún original no está o no coincide con su SHA-256, el
comando lo lista y termina con el código 2; esos documentos hay que volver a subirlos.

`scripts/s3-smoke.sh` comprueba este despliegue: migración, uso, copia, restauración y vuelta
al disco.

## Base de datos PostgreSQL

Por defecto, la base de datos es un fichero SQLite en el volumen de datos, suficiente para una
instalación con pocos usuarios. PostgreSQL es preferible con el despliegue escalado (la API y
varios workers escriben a la vez) o si la organización prefiere una base de datos gestionada.
Los documentos subidos y el índice siguen en el volumen de datos (o en Qdrant).

La aplicación crea y actualiza las tablas al arrancar (migraciones), igual que con SQLite. Solo
admite instalaciones nuevas: no hay migración de los datos de una instalación SQLite.

La contraseña va en `CHATBOT_DATABASE_PASSWORD`, no en la URL: así no hay que codificar sus
caracteres especiales y no aparece cuando se muestra la URL (logs, diagnóstico).

### En un contenedor: docker-compose.postgres.yml

En `.env`:

```dotenv
CHATBOT_DATABASE_URL=postgresql+asyncpg://chatbot@postgres:5432/chatbot
# Genera una con: python -c "import secrets; print(secrets.token_urlsafe(24))"
CHATBOT_DATABASE_PASSWORD=<contraseña>
COMPOSE_FILE=docker-compose.yml:docker-compose.postgres.yml
```

Con el escalado y HTTPS:
`COMPOSE_FILE=docker-compose.yml:docker-compose.escalado.yml:docker-compose.postgres.yml:docker-compose.https.yml`
(en Windows, separados por `;`).

```bash
docker compose up -d --build
docker compose ps        # postgres debe aparecer como "healthy"
```

- Añade el servicio `postgres` (PostgreSQL 18), sin puertos publicados, con los datos en el
  volumen `postgres-data`. La API espera a que esté listo para arrancar.
- **La contraseña se fija al crear el volumen.** Cambiarla después en `.env` no cambia la de
  PostgreSQL: cámbiala también en la base de datos y recrea la API y los workers:

  ```bash
  docker compose exec postgres psql -U chatbot -c "ALTER ROLE chatbot PASSWORD 'nueva'"
  # Actualiza CHATBOT_DATABASE_PASSWORD en .env y:
  docker compose up -d
  ```

- Consola SQL: `docker compose exec postgres psql -U chatbot chatbot`.
- **Versión mayor.** La imagen está fijada en PostgreSQL 18. Las actualizaciones menores (18.x)
  llegan con `docker compose pull postgres && docker compose up -d`. Para pasar a otra versión
  mayor hay que volcar y restaurar los datos:

  ```bash
  docker compose stop backend worker frontend
  docker compose exec -T postgres pg_dump -U chatbot -Fc chatbot > chatbot.dump
  docker compose down                                  # conserva los volúmenes
  docker volume rm chatbot-rag_postgres-data           # ¡solo tras comprobar el volcado!
  # Cambia la versión de la imagen en docker-compose.postgres.yml y:
  docker compose up -d postgres --wait
  docker compose exec -T postgres pg_restore -U chatbot -d chatbot --no-owner < chatbot.dump
  docker compose up -d
  ```

### En un servidor PostgreSQL de la organización

No uses `docker-compose.postgres.yml`. El administrador de la base de datos crea el usuario y la
base de datos (probado con PostgreSQL 18):

```sql
CREATE ROLE chatbot LOGIN PASSWORD '…';
CREATE DATABASE chatbot OWNER chatbot ENCODING 'UTF8' TEMPLATE template0;
```

El usuario debe poder crear y modificar tablas en la base de datos (las migraciones se aplican
al arrancar): basta con que sea su propietario. En `.env`:

```dotenv
CHATBOT_DATABASE_URL=postgresql+asyncpg://chatbot@pg.ejemplo.es:5432/chatbot?ssl=verify-full
CHATBOT_DATABASE_PASSWORD=<contraseña>
# CA que firma el certificado del servidor, en el volumen de datos
PGSSLROOTCERT=/data/postgres-ca.pem
```

```bash
docker compose cp ca.pem backend:/data/postgres-ca.pem
docker compose up -d
```

- **TLS.** Con `?ssl=verify-full` la conexión va cifrada y se comprueba el certificado del
  servidor (CA y nombre) con la CA de `PGSSLROOTCERT`. `?ssl=require` cifra sin comprobarlo
  (no recomendable). La CA no puede indicarse en la propia URL.
- **Conexiones.** La API y cada worker abren hasta 15 conexiones; comprueba que caben en
  `max_connections` del servidor.
- El servidor debe ser accesible desde el contenedor `backend` (y los workers).


- Docker Engine 24 o superior con el plugin `docker compose` (v2.24+).
- Acceso desde el servidor al servidor de IA.
- 2 GB de RAM como mínimo (más si se usan embeddings locales).

## Instalación

```bash
git clone https://github.com/bbaixauli/chatbot-rag.git
cd chatbot-rag
cp .env.example .env
```

Edita `.env` y revisa como mínimo:

| Variable | Valor |
|---|---|
| `CHATBOT_LLM_BASE_URL`, `CHATBOT_LLM_API_KEY`, `CHATBOT_LLM_MODEL` | Servidor de IA y modelo de chat (valores iniciales, ver abajo) |
| `CHATBOT_EMBEDDING_MODEL` (y `CHATBOT_EMBEDDING_BASE_URL` si es otro servidor) | Modelo de embeddings (valor inicial) |
| `CHATBOT_ADMIN_PASSWORD` | Contraseña de la administración (no se admite la de ejemplo de `.env.example`) |
| `CHATBOT_SESSION_SECRET` | Clave aleatoria de al menos 16 caracteres, obligatoria si hay administración o LDAP: `python -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `CHATBOT_SESSION_COOKIE_SECURE` | `true` si se accede por HTTPS (recomendado) |

`CHATBOT_DATA_DIR` se ignora en Docker: los datos siempre están en el volumen `/data`.

Arranca:

```bash
docker compose up -d --build
docker compose ps        # ambos servicios deben aparecer como "healthy"
```

La aplicación queda en `http://<servidor>:8080` y la administración en `/admin`.

### Opciones del compose

Se definen como variables de entorno al ejecutar `docker compose` o en el **`.env` de la
carpeta del proyecto** (el que lee `docker compose` para sustituir las variables del compose).
Si la configuración de la aplicación está en otro fichero (`CHATBOT_ENV_FILE`), estas
variables **no se leen de él**: ese fichero solo llega como entorno al backend. Ponlas en el
`.env` del proyecto o usa `docker compose --env-file <fichero> …`. Para comprobar los puertos
que se publicarán: `docker compose config | grep published`.

| Variable | Por defecto | Uso |
|---|---|---|
| `CHATBOT_HTTP_PORT` | `8080` | Puerto publicado. Con `docker-compose.https.yml` el frontend no se publica y este es el puerto HTTP de Caddy (que redirige a HTTPS) si no se indica `CHATBOT_HTTP_REDIRECT_PORT` |
| `CHATBOT_HTTP_BIND` | `0.0.0.0` | Interfaz; usa `127.0.0.1` si hay un proxy HTTPS en el mismo servidor |
| `CHATBOT_MAX_BODY_SIZE` | `60m` | Tamaño máximo de una petición en nginx (debe superar el tamaño máximo de subida de la configuración). Limita también el tamaño de los ZIP con varios documentos: súbelo si se van a subir ZIP grandes (por ejemplo `500m`). El backend también lo recibe: avisa al guardar un tamaño máximo de subida mayor y *Estado* lo señala |
| `CHATBOT_UV_EXTRAS` | — | `local-embeddings` para incluir sentence-transformers en la imagen |
| `CHATBOT_IMAGE_TAG` | `latest` | Etiqueta de las imágenes construidas |
| `CHATBOT_TRUSTED_PROXIES` | — | IP o rangos del proxy HTTPS propio, para conocer la IP real de los clientes (ver [HTTPS](#https)) |
| `CHATBOT_BUILD_CA_PROXY` | — | Proxy (`host:puerto`) del que tomar su CA al construir el frontend (ver [Construir detrás de un proxy](#construir-detrás-de-un-proxy)) |

Con el proveedor de embeddings `local`, el modelo se descarga la primera vez en
`/data/modelos` y se conserva entre reinicios.

### Construir detrás de un proxy

Al construir, el frontend descarga los paquetes de npm (registry.npmjs.org). Si el servidor
sale a Internet por un proxy:

- **El proxy** se indica a Docker en `~/.docker/config.json` (`"proxies": {"default":
  {"httpProxy": …, "httpsProxy": …, "noProxy": …}}`), que lo pasa a la construcción, o con
  `docker compose build --build-arg HTTPS_PROXY=http://proxy.ejemplo.org:8080`.
- **Si además inspecciona TLS** (vuelve a firmar las conexiones con su propia CA), npm falla
  con `unable to verify the first certificate` o `self-signed certificate in certificate
  chain` hasta que la imagen confía en esa CA. Hay dos formas, y sin ninguna la construcción no
  cambia (solo las CA públicas):
  - **Su certificado en `frontend/docker/ca/`** (recomendada): la CA raíz del proxy en PEM,
    con extensión `.crt` o `.pem` (la que se instala en los navegadores de la organización).
    Esos ficheros no se suben al repositorio.
  - **Tomarla del propio proxy**: `CHATBOT_BUILD_CA_PROXY=proxy.ejemplo.org:8080` en el `.env`
    del proyecto (o `--build-arg CA_PROXY=…` con `docker build`). Al construir se conecta a
    registry.npmjs.org por el proxy y añade el último certificado de la cadena que presenta,
    si es una CA; si el proxy no la envía, la construcción se para y dice cuál falta para
    copiarla en `frontend/docker/ca/`. Confía en lo que presente ese proxy, así que solo
    debe usarse con el de la organización.

La CA solo se usa en la etapa que compila la aplicación: no queda en la imagen final (nginx),
y tampoco la dirección del proxy ni sus credenciales.

## Configuración de la aplicación

Los parámetros de funcionamiento se guardan en la base de datos y se cambian en
*Administración → Configuración*, sin reiniciar (con **Probar conexión** para el modelo de
lenguaje y los embeddings):

| Grupo | Variables de `.env` (valores iniciales) |
|---|---|
| Modelo de lenguaje | `CHATBOT_LLM_*` |
| Embeddings | `CHATBOT_EMBEDDING_*` |
| Indexación | `CHATBOT_UPLOAD_MAX_MB`, `CHATBOT_CHUNK_SIZE_CHARS`, `CHATBOT_CHUNK_OVERLAP_CHARS`, `CHATBOT_INDEXING_*` |
| OCR | `CHATBOT_OCR_*` (ver [OCR de los PDF escaneados](#ocr-de-los-pdf-escaneados)) |
| Recuperación | `CHATBOT_RAG_*` |
| Conversación | `CHATBOT_CHAT_*`, `CHATBOT_SYSTEM_PROMPT_MAX_LENGTH` |
| Límites de peticiones | `CHATBOT_RATE_LIMIT_*` |
| Usuarios | `CHATBOT_AUTH_MODE`, `CHATBOT_SESSION_MAX_AGE_SECONDS` (cierre de la sesión tras ese tiempo sin actividad; como mucho 30 días), `CHATBOT_LDAP_*` (salvo `CHATBOT_LDAP_CA_CERT_FILE`) |
| General | `CHATBOT_TIMEZONE` (zona horaria de la revisión de la auditoría y de las fechas del cuadro de mando y la auditoría), `CHATBOT_LOG_LEVEL` (los workers lo aplican en su siguiente trabajo) |
| Documentos web | `CHATBOT_WEB_TIMEOUT_SECONDS` (30), `CHATBOT_WEB_ALLOWED_DOMAINS` (dominios separados por comas, con sus subdominios; vacío: cualquiera), `CHATBOT_WEB_REFRESH_ENABLED` (`true`), `CHATBOT_WEB_REFRESH_INTERVAL_HOURS` (24), `CHATBOT_WEB_NOT_FOUND_LIMIT` (3) |
| Certificados | `CHATBOT_TLS_STRICT_X509` (`true`); los certificados de confianza solo se configuran en la administración (ver [Certificados de una CA propia](#certificados-de-una-ca-propia)) |

En el **primer arranque** se copian de `.env` a la base de datos; a partir de ahí esas
variables **se ignoran** (si alguna no coincide con lo guardado, el log lo avisa:
«`CHATBOT_LLM_MODEL` se ignora…»). Una instalación existente se migra sola al actualizar. Si
se define `CHATBOT_DEFAULT_SYSTEM_PROMPT`, pasa a ser la primera versión del prompt de sistema.

Siguen en `.env`, porque hacen falta para arrancar o dependen del despliegue: entorno, datos y
base de datos, formato de los logs (`CHATBOT_LOG_FORMAT`), clave y cookie de la sesión
(`CHATBOT_SESSION_SECRET`, `CHATBOT_SESSION_COOKIE_SECURE`), el usuario y la contraseña
inicial de la cuenta local de administración, índice y
cola (`CHATBOT_VECTOR_STORE`, `CHATBOT_QDRANT_*`, `CHATBOT_TASK_RUNNER`, `CHATBOT_REDIS_URL`,
`CHATBOT_INDEXING_CONCURRENCY`) y el fichero de la CA del directorio
(`CHATBOT_LDAP_CA_CERT_FILE`).

- Las **claves de API** se guardan cifradas con una clave derivada de
  `CHATBOT_SESSION_SECRET` y nunca se muestran. Si cambias `CHATBOT_SESSION_SECRET` (o
  restauras una copia en un servidor con otra), no se pueden descifrar: se usa el valor de
  `.env` y la administración pide volver a introducirlas.
- Cambiar el **modelo de embeddings**, el **troceado** o la **limpieza del texto** obliga a
  reindexar: al guardar se
  ofrece «Reindexar todo ahora» y *Documentos* avisa mientras queden documentos indexados con la
  configuración anterior. No se permite el cambio mientras haya documentos indexándose.
- Los workers de indexación leen la configuración antes de cada documento.
- Los **campos de modelo** (chat, embeddings, OCR, resúmenes y revisor de la auditoría) son un
  desplegable con los modelos que devuelve `GET /v1/models` del servidor, con la URL y la clave
  escritas en el formulario aunque no se hayan guardado (**Actualizar la lista** la vuelve a
  pedir). LiteLLM la responde con una clave normal, sin acceso a su administración. La lista
  no dice para qué sirve cada modelo, así que salen todos. «Otro» permite escribir un nombre
  que no esté. Si el servidor no responde, o con embeddings locales, el campo es de texto.
  También por API: `POST /admin/config/{grupo}/models`, con los valores del formulario.
- Los **documentos web** los descarga el backend desde su red al añadirlos; la
  **actualización periódica** la programa el backend y la hacen los workers (o el propio
  backend, sin ellos). Todos esos contenedores tienen que poder resolver y alcanzar las
  direcciones (proxy de salida, DNS interno). Como pueden llegar a servicios internos, conviene
  limitar los **dominios permitidos** a los de la intranet o las webs de la organización.

#### Historial de cambios

Cada grupo tiene un botón **Historial**: las últimas 50 versiones guardadas (quién y cuándo),
con lo que cambió respecto a la anterior, y **Restaurar** para volver a una de ellas. Restaurar
se guarda como un cambio más, con las mismas comprobaciones y avisos que al guardar a mano
(p. ej. «hay que reindexar»). Las claves y contraseñas no se guardan en el historial: al
restaurar se conservan las actuales. Al actualizar, lo que ya estaba guardado pasa a ser la
primera versión de cada grupo.

#### Exportar e importar

En *Configuración → General → Exportar e importar* se descarga un fichero JSON con todos los
grupos y, si se marca, la apariencia y el logo, **sin claves ni contraseñas**. Al importarlo en
otra instalación se ven las diferencias con la configuración actual, apartado por apartado, y
se eligen los que se aplican. Cada uno se guarda como si se hiciera a mano (con sus
comprobaciones y su versión en el historial); los que no son válidos se señalan y no se
aplican. Las claves no se importan aunque se añadan al fichero: se conservan las de la
instalación. Los chatbots, sus textos y sus documentos no forman parte del fichero.

También por la API, con una sesión de administración:

```bash
# Inicia sesión y guarda la cookie
curl -c sesion.txt -H 'Content-Type: application/json' \
  -d '{"username": "admin", "password": "…"}' https://chatbot.ejemplo.es/api/v1/admin/session
# Exporta (sin apariencia ni logo: ?appearance=false&logo=false)
curl -b sesion.txt -o configuracion.json https://chatbot.ejemplo.es/api/v1/admin/config/export
# Diferencias, sin aplicar nada
curl -b sesion.txt -H 'Content-Type: application/json' -d @configuracion.json \
  https://chatbot.ejemplo.es/api/v1/admin/config/import/preview
# Aplica los grupos elegidos (y, si se indica, "appearance": true y "logo": true)
jq '{file: ., groups: ["rag", "chat"]}' configuracion.json | curl -b sesion.txt \
  -H 'Content-Type: application/json' -d @- https://chatbot.ejemplo.es/api/v1/admin/config/import
```

#### Certificados de una CA propia

Las conexiones HTTPS con los servidores de los **documentos web**, del **modelo de lenguaje** y
de los **embeddings** solo confían en las CA públicas (las del paquete `certifi`, no las del
sistema): **instalar la CA de la organización en el contenedor no sirve**. Si alguno de esos
servidores usa un certificado de una CA propia, pega su certificado (PEM, uno o varios, con las
líneas `BEGIN`/`END CERTIFICATE`) en *Administración → Configuración → Acceso y seguridad →
Conexiones salientes → Certificados de confianza*. Se suman a las CA públicas y se aplican sin reiniciar (también en
**Probar conexión**). El directorio LDAP tiene su propio certificado, en *Usuarios*.

La **comprobación X.509 estricta** (activada por defecto) exige que los certificados cumplan el
RFC 5280. Algunas CA corporativas emiten certificados que no la superan, sobre todo porque les
falta el *Authority Key Identifier*. El error lo indica («no supera la comprobación X.509
estricta (Missing Authority Key Identifier)»), y entonces se puede desactivar en el mismo grupo.
Desactivarla **no** desactiva la verificación: se siguen comprobando la CA, la caducidad y el
nombre del servidor. No hay ninguna opción para dejar de verificar los certificados.

El error indica **qué servidor** presenta el certificado (nombre y puerto) y **quién lo emite**
(«Lo emite «CN=…»»), para compararlo con las CA configuradas. En una descarga web que sigue
redirecciones, el servidor es el del salto que falla: «El certificado del servidor
sso.ejemplo.org:443 (al que redirige intranet.ejemplo.org:443)…». Así se ve si el problema es la
web pedida, otro servidor al que redirige (p. ej. un SSO) o un proxy.

**Proxy de salida.** En *Conexiones salientes → Proxy de salida* (#161) se elige, sin reiniciar:

- **El del entorno del servidor** (por defecto): `HTTPS_PROXY`, `HTTP_PROXY`, `ALL_PROXY` y
  `NO_PROXY` del entorno de los contenedores del backend y los workers, como hasta ahora.
- **Este proxy**: su dirección (`http://proxy.ejemplo.org:3128`), el usuario y la contraseña si
  los pide (la contraseña se guarda cifrada) y **Sin proxy para**: servidores o dominios,
  separados por comas, que se conectan directamente (`ejemplo.org` incluye sus subdominios;
  también en cada salto de una redirección). Ignora las variables del entorno.
- **Sin proxy**: siempre directo, aunque el entorno indique uno.

Se aplica a los documentos web, al modelo de lenguaje, a los embeddings, al OCR y al
tokenizador; no al directorio LDAP ni a S3 (que usa el proxy del entorno). **Probar una
dirección** conecta con los valores del formulario, sin guardarlos, y dice si pasa por el proxy,
con qué servidor y, si falla el certificado, quién lo emite.

**Proxy de salida con inspección TLS.** Si las conexiones salen por un proxy y el servidor no
está excluido, el error lo avisa: «La conexión pasa por el proxy
http://proxy.ejemplo.org:3128…». Un proxy que inspecciona TLS vuelve a firmar el tráfico con su
propia CA, así que el emisor que muestra el error es la CA del proxy, no la del servidor (y por
eso falla aunque la CA de la web esté configurada). Hay dos soluciones:

- **Añadir la CA del proxy** en *Certificados de confianza*, junto a las demás, si las
  conexiones deben pasar por él.
- **Excluir el servidor del proxy**, lo habitual para los servidores internos (modelo,
  embeddings, intranet): en **Sin proxy para**, con el proxy configurado en la administración,
  o con `NO_PROXY` si se usa el del entorno (en el mismo entorno que `HTTPS_PROXY`, reiniciando
  los contenedores):

  ```bash
  NO_PROXY=localhost,127.0.0.1,.intranet.ejemplo.org,vllm.ejemplo.org
  ```

El usuario y la contraseña del proxy, si los lleva su dirección, no aparecen en los mensajes.

Para ver qué identificadores de clave tiene el certificado de un servidor:

```bash
openssl s_client -connect intranet.ejemplo.org:443 </dev/null 2>/dev/null \
  | openssl x509 -noout -text | grep -A1 "Key Identifier"
```

#### OCR de los PDF escaneados

Un PDF escaneado no tiene texto: sin OCR, no se puede indexar («El documento no contiene texto
extraíble»), y de un PDF con algunas páginas escaneadas solo se indexan las demás. Con el
**OCR** (*Configuración → OCR*, `CHATBOT_OCR_ENABLED`, **desactivado** por defecto), las
páginas con poco texto y las **imágenes** (PNG, JPG, TIFF de una o varias páginas y WebP; sin
OCR no se pueden subir) las **transcribe un modelo con visión**:

- **Qué páginas:** las que tienen menos caracteres de texto que el **umbral**
  (`CHATBOT_OCR_MIN_CHARS`, 100 por defecto). Así se reconocen también las escaneadas a las
  que la firma electrónica ha añadido solo su sello como texto. Con 0, ninguna.
- **Cómo:** cada página se convierte en una imagen (`CHATBOT_OCR_DPI`, 150 ppp) y se envía al
  modelo por la API de chat compatible con OpenAI, con la imagen en el mensaje (lo admiten
  vLLM y LiteLLM). Se le pide transcribir el texto tal cual, en español o inglés, con las
  tablas en Markdown y sin resumir ni inventar. Lo reconocido sustituye al texto de la página
  y se indexa como el resto: las citas indican la página y enlazan al PDF original.
- **Modelo:** el del chat, si tiene visión (p. ej. Qwen2.5-VL, Gemma 3 o Mistral Small 3.1),
  con su servidor y su clave; o uno propio (`CHATBOT_OCR_MODEL`, `CHATBOT_OCR_BASE_URL` y
  `CHATBOT_OCR_API_KEY`), por ejemplo la dirección de un vLLM que no esté publicado en
  LiteLLM. **Probar conexión** envía una página de prueba y muestra lo que reconoce. En vLLM,
  un modelo con visión admite imágenes sin más opciones; si limita las imágenes por petición
  (`--limit-mm-per-prompt`), basta con 1.
- **Imágenes:** se reconocen enteras; las de más de 2000 píxeles de lado se reducen antes de
  enviarlas. Si una imagen tiene una sola página, sus citas no indican página. Al abrir la
  referencia, el navegador muestra las PNG, JPG y WebP; las TIFF se descargan. Desactivar el
  OCR deja las imágenes desactualizadas y, al reindexarlas, con error.
- **Coste:** una llamada al modelo por página, que ocupa la GPU mientras se indexa (un
  escaneado de 100 páginas puede tardar varios minutos). Como mucho se reconocen
  `CHATBOT_OCR_MAX_PAGES` páginas por documento (200); el resto queda sin texto y
  *Documentos* lo indica.
- **Reutilización:** lo reconocido se guarda en el documento con el contenido, el modelo, el
  prompt y la resolución; reindexarlo (p. ej. al cambiar el troceado o el modelo de
  embeddings) no vuelve a llamar al modelo.
- **Si el modelo falla** con alguna página, el documento se indexa con lo que se haya podido
  leer, queda desactualizado y *Documentos* muestra el motivo; **Reindexar desactualizados**
  lo reintenta (solo esas páginas). Si no queda nada de texto, el documento queda con error.
- **Al activarlo**, los PDF ya indexados quedan desactualizados (no se sabía si tenían páginas
  escaneadas): **Reindexar desactualizados** los revisa y solo llama al modelo con las páginas
  que lo necesitan. Los PDF que habían fallado por no tener texto están con error: se
  reindexan seleccionándolos en la lista y pulsando **Reindexar**. Cambiar el modelo, el
  umbral o la resolución deja desactualizados los PDF con páginas reconocidas; desactivarlo,
  también (vuelven a su texto). Si se sube el umbral, para que se revisen todos los PDF hay que
  **Reindexar todo**.
- `app.diagnose` y `app.evaluation` (con los documentos de la aplicación) usan el texto
  reconocido guardado, sin llamar al modelo; con `--documents`, los PDF escaneados se omiten.

#### Limpieza del texto antes de indexar

Antes de trocear e indexar un documento se limpia el texto, para que la búsqueda no se
confunda con lo que se repite en todas las páginas. Cada paso se puede desactivar en
*Indexación*:

- **Encabezados y pies repetidos** (`CHATBOT_INDEXING_STRIP_REPEATED_LINES`): en los PDF de 3
  o más páginas se quitan las líneas que aparecen en al menos la proporción de páginas
  indicada (`CHATBOT_INDEXING_REPEATED_LINE_MIN_RATIO`, 0,5 por defecto). Para compararlas se
  ignoran mayúsculas, espacios y números, así que se quitan los sellos de firma electrónica
  (con su código de verificación y fecha), las cabeceras corporativas y los «Página 3 de 27».
- **Puntos de relleno de los índices** (`CHATBOT_INDEXING_CLEAN_TOC_LEADERS`):
  «Objetivo ........ 5» pasa a «Objetivo 5».
- **Título del documento y sección** (`CHATBOT_INDEXING_CONTEXT_PREFIX`): el vector de cada
  fragmento se calcula con «Documento: <nombre del fichero>» y la sección delante, así que
  las preguntas que nombran el documento («¿qué dice el NOR-013?») encuentran sus
  fragmentos. Las fuentes que se muestran conservan el texto original.
- **Apartados de los PDF** (`CHATBOT_INDEXING_PDF_HEADINGS`): en un PDF cada página es una
  sección sin título; se detectan las líneas de encabezado numeradas («4.2 Altas de
  usuarios», o el número en una línea y el título en la siguiente) o con palabra clave
  («CAPÍTULO V», «Anexo II», «Artículo 5») y cada fragmento guarda el apartado al que
  pertenece, como en Markdown, HTML o Word. Para no confundirlos con listas numeradas, solo
  cuentan los que siguen la numeración (tras el 4.2 vienen el 4.2.1, el 4.3 o el 5) y no
  terminan en punto; los anexos la reinician y las páginas de índice se ignoran. El apartado
  entra en el vector del fragmento, la fuente lo muestra («NOR-013, pág. 5 — 4.2 Altas de
  usuarios») y se puede preguntar por él (ver [Apartados citados en la
  pregunta](#apartados-citados-en-la-pregunta)). Activarlo o desactivarlo solo deja
  desactualizados los PDF.
- **Resumen de cada documento** (`CHATBOT_INDEXING_DOCUMENT_SUMMARY`, **desactivado** por
  defecto; requiere el anterior «Título del documento y sección»): al indexar un documento se
  pide al modelo de lenguaje un resumen de una o dos frases (de qué trata, a quién se dirige
  y para qué sirve) a partir de su principio (unos 12.000 caracteres), y se añade como
  «Resumen: …» al texto con el que se calcula el vector de cada fragmento. Ayuda con los
  fragmentos que no nombran el tema del documento («este procedimiento», tablas sueltas). Las
  fuentes conservan el texto original y el resumen se ve al editar el documento en
  *Documentos*.
  - **Modelo:** el del chat, o el de **«Modelo para los resúmenes»**
    (`CHATBOT_INDEXING_SUMMARY_LLM_MODEL`), en el mismo servidor; con temperatura 0.
  - **Coste:** una llamada al modelo por documento al indexarlo (unos 3.000–4.000 tokens de
    entrada). Con un servidor propio, como vLLM, no tiene coste por token, pero ocupa la GPU
    mientras se indexa: conviene activarlo y reindexar fuera del horario de uso.
  - **Reutilización:** el resumen se guarda en el documento con el contenido, el modelo y la
    versión del prompt con que se generó; reindexarlo sin cambios no vuelve a llamar al
    modelo. Desactivarlo conserva los resúmenes para cuando se vuelva a activar.
  - **Si el modelo falla:** el documento se indexa sin resumen, queda desactualizado y
    *Documentos* muestra el motivo al editarlo; **Reindexar desactualizados** lo reintenta.
  - **Reindexar:** activarlo, desactivarlo o cambiar el modelo deja desactualizados todos los
    documentos. `app.diagnose` compara con el resumen guardado y `app.evaluation`, con los
    documentos de la aplicación, también lo usa (con `--documents` no se generan resúmenes).
  - **Medirlo:** compara con `app.evaluation` el acierto antes y después de activarlo, con
    preguntas sobre el contenido de los documentos. Si no mejora, desactívalo. (Un contexto
    distinto para cada fragmento, más caro, queda para más adelante: #64.)

Además, los fragmentos que parecen el índice del documento (tabla de contenidos) se marcan al
indexar y la búsqueda multiplica su puntuación por el **peso de los fragmentos de índice**
(*Recuperación*, `CHATBOT_RAG_TOC_SCORE_FACTOR`, 0,8 por defecto; 1 no cambia nada). Así no
desplazan a las páginas de contenido, que es lo que hacía que el modelo respondiera que solo
tenía el índice del documento.

Si hay documentos indexados pero ningún fragmento llega a la puntuación mínima (o falla la
búsqueda), el modelo no recibe documentación ni, por tanto, las instrucciones de citar y de
no inventar datos. Con **«Avisar al modelo si no encuentra documentación»** (*Recuperación*,
`CHATBOT_RAG_NO_SOURCES_NOTE`, activado por defecto) se le añade una nota: no se ha
encontrado documentación interna para la pregunta y, si la respuesta depende de documentos o
normas internas, debe decir que no dispone de esa información en lugar de suponerla. Las
preguntas generales («¿qué hora es en Tokio?») las sigue respondiendo. Sin documentos
indexados no se añade. Desactívalo si el prompt de sistema ya da esa instrucción.

Tras actualizar a una versión que cambia esta limpieza, *Documentos* indica que hay
documentos desactualizados: pulsa *Reindexar todo*.

#### Búsqueda limitada a unos documentos

Cuando la búsqueda del chat se limita a unos documentos, se comparan todos sus fragmentos con
la pregunta (búsqueda exacta) y se usa la **puntuación mínima al buscar en documentos
concretos** (*Recuperación*, `CHATBOT_RAG_SCOPED_MIN_SCORE`, 0 por defecto) en lugar de la
general: basta con el top-k. El registro de preguntas guarda a qué documentos se limitó cada
búsqueda y si fue porque se eligieron en el chat o porque la pregunta los nombraba.

En el chat también se pueden elegir **categorías** enteras, sin el límite de 5 documentos:
se busca en sus documentos indexados de cada momento (un documento que se añada a la categoría
entra en las preguntas siguientes) y en los documentos sueltos elegidos. Una categoría que se
borra se quita de la limitación; si no queda ningún documento, se busca en todos. Cuando la
búsqueda abarca más de 5 documentos se usa la **puntuación mínima general**, como en una
búsqueda sin limitar, y la localización de apartados no se aplica. Con más de 50 documentos,
en lugar de comparar la pregunta con todos sus fragmentos (unos 5 ms por documento) se usa el
índice con un filtro. La auditoría muestra dónde se buscó cada pregunta (categorías o
documentos) y la exportación lo incluye en la columna «Búsqueda limitada a».

Las búsquedas **sin limitar** también comparan la pregunta con todos los fragmentos mientras
el índice tenga como mucho 2.000 (unos 50 documentos de 40 fragmentos; unos 0,26 s). El índice
aproximado de Chroma puede saltarse algún fragmento o devolver menos de los pedidos, y con
pocos fragmentos la búsqueda exacta no es más lenta. Con índices mayores se usa el índice
aproximado. Con Qdrant se aplica el mismo criterio. No hace falta reindexar.

Con **«Buscar solo en los documentos que nombre la pregunta»** (`CHATBOT_RAG_DETECT_DOCUMENT_NAMES`,
activado por defecto), la búsqueda se limita a los documentos que la pregunta nombra:

- por su **código**: letras mayúsculas y números del nombre del fichero («NOR-013»,
  «PRO_02», «IT0045»), que en la pregunta se reconocen con o sin guion, en minúsculas y sin
  ceros a la izquierda («nor 13»);
- por su **título completo**, sin tener en cuenta mayúsculas ni acentos, con o sin la versión
  y el código («Control de acceso lógico en DTIC»). Los títulos de menos de 3 palabras o 15
  caracteres no se reconocen, para no confundirlos con palabras sueltas.

Si se nombran más de 5 documentos no se limita. Los documentos elegidos en el chat tienen
prioridad. `app.diagnose query` aplica la misma detección e indica qué documentos ha
reconocido.

Con **«Buscar solo en las categorías que nombre la pregunta»**
(`CHATBOT_RAG_DETECT_CATEGORY_NAMES`, **desactivado** por defecto), la búsqueda se limita
también a los documentos indexados de las categorías que la pregunta nombra, sin tener en
cuenta mayúsculas, acentos ni signos y solo con palabras completas:

- los **nombres de varias palabras** («Recursos humanos») se reconocen en cualquier parte de
  la pregunta;
- los **nombres de una palabra** («Calidad», «Personal») y los **genéricos** («General»,
  «Otros documentos») son palabras corrientes, así que solo se reconocen tras una palabra
  introductoria: «categoría Calidad», «la categoría de calidad», «el área de Personal», «la
  normativa de calidad», «los documentos del área de calidad»;
- los **otros nombres** de la categoría (*Administración → Documentos → Categorías → Editar*,
  separados por comas: «RRHH, RR. HH.») se reconocen en cualquier parte, porque los elige el
  administrador para eso. No pueden coincidir con el nombre ni con otro nombre de otra
  categoría, y cambiarlos no obliga a reindexar.

Si la pregunta nombra categorías y documentos, se busca en la unión de todos; una categoría sin
documentos indexados no limita la búsqueda; con más de 3 categorías, la pregunta es ambigua y
no se limita. Lo elegido en el chat tiene prioridad. La respuesta indica «Buscado solo en:
Recursos humanos (nombrado en la pregunta)», y la auditoría y su exportación, la categoría.
`app.diagnose query` también indica las categorías reconocidas.

Antes de activarlo, conviene revisar los nombres de las categorías: si alguno de varias
palabras es una expresión habitual en las preguntas, limitaría la búsqueda cuando la pregunta
la usa en otro sentido.

#### Fragmentos vecinos

Si la respuesta queda partida entre dos fragmentos (una tabla que sigue en la página siguiente,
un procedimiento que empieza al final de un fragmento), con **«Fragmentos vecinos que se
añaden»** (*Recuperación*, `CHATBOT_RAG_NEIGHBOR_CHUNKS`, de 0 a 3; 0 por defecto) se añaden a
cada fragmento recuperado los anteriores y posteriores del mismo documento: primero los más
cercanos y los de los fragmentos más relevantes, mientras quepan en el máximo de contexto. Los
fragmentos contiguos se unen en un solo pasaje sin repetir el solapamiento del troceado, y la
fuente indica el rango de páginas («págs. 4-5»). Aumenta el texto que se envía al modelo en
cada pregunta: conviene subir también el máximo de contexto.

#### Documento completo

Preguntas como «resúmeme el NOR-013» no se pueden responder con unos fragmentos: piden el
documento entero. Con **«Documento completo hasta (caracteres)»** (*Recuperación*,
`CHATBOT_RAG_FULL_DOCUMENT_MAX_CHARS`, 0 por defecto: desactivado), si la búsqueda se limita a
**un solo documento** (elegido en el chat o nombrado en la pregunta) y su texto cabe en ese
límite, se envía completo al modelo en lugar de fragmentos. Se reconstruye a partir de los
fragmentos indexados (ya sin encabezados repetidos y sin repetir el solapamiento), dividido en
partes citables: una por página en los PDF y una por apartado en Markdown y HTML. Si el modelo
no cita ninguna parte, el documento aparece una sola vez como fuente. Si no cabe, se usan los
fragmentos más parecidos de ese documento, como siempre.

Este límite sustituye al máximo de contexto en ese caso, así que debe caber en la **ventana de
contexto del modelo de chat** (en español, unos 3,5 caracteres por token), junto con el
prompt de sistema y el historial: por ejemplo, 60000 caracteres son unos 17000 tokens. Cada
pregunta sobre un documento completo es más lenta y consume más tokens. `app.diagnose query`
indica si se enviaría el documento completo y su tamaño. Con la ventana de contexto
configurada (ver abajo), si no cabe se envían sus fragmentos.

#### Apartados citados en la pregunta

«¿Qué dice el apartado 4.2 del NOR-013?» depende de la búsqueda por similitud, y el número del
apartado apenas influye en ella: el fragmento que lo contiene puede quedarse fuera. Con
**«Añadir el apartado que cite la pregunta»** (*Recuperación*, `CHATBOT_RAG_LOCATE_SECTIONS`,
activado por defecto), cuando la búsqueda está limitada a unos documentos (elegidos en el chat
o nombrados en la pregunta) y no se envían completos, se buscan sus encabezados y se añade
**el apartado citado completo**, hasta el siguiente del mismo nivel o superior, aunque ocupe
varias páginas. Va delante de los fragmentos más parecidos, dentro del máximo de contexto y
de la ventana del modelo; si no cabe entero, se envía su principio.

Se reconocen, en la pregunta o en su reformulación y sin tener en cuenta mayúsculas ni
acentos:

- **Por número**, siempre con una palabra delante: «apartado 4.2», «punto 3», «sección
  2.1.3», «capítulo 5» o «capítulo V», «anexo II», «artículo 12», «epígrafe 4», «cláusula 7».
  Un número suelto («4.2 millones») no cuenta.
- **Por título**: entre comillas («Bajas de usuarios») o en la forma «el apartado / el punto /
  la sección de altas de usuarios». Solo cuenta si coincide con un encabezado del documento.

Los encabezados son los apartados de Markdown, HTML, Word y OpenDocument, y los de los PDF
detectados al indexar (ver [Limpieza del texto](#limpieza-del-texto-antes-de-indexar)); en los
PDF indexados antes, se buscan en el texto de sus páginas. Los fragmentos de índice no cuentan.
En Word, la numeración automática no forma parte del texto del encabezado: ahí solo funcionan
las referencias por título. El log indica los apartados citados y los añadidos, y
`app.diagnose query` los muestra; `app.diagnose index` lista los apartados de cada documento.

#### Ventana de contexto del modelo

El prompt que recibe el modelo de chat (prompt de sistema con la documentación, historial y
pregunta) tiene que caber en su **ventana de contexto**, junto con la respuesta. Algunos
servidores **recortan sin avisar** el prompt que no cabe, y lo hacen por el principio, que es
donde va la documentación: el modelo responde que no tiene la información aunque se le haya
enviado (pasa con Ollama y su `num_ctx` por defecto, de 2048 o 4096 tokens).

En *Configuración → Modelo de lenguaje*, indica en **«Ventana de contexto (tokens)»**
(`CHATBOT_LLM_CONTEXT_WINDOW_TOKENS`, 0 por defecto: sin comprobar) la ventana que tiene el
modelo **en el servidor**:

| Servidor | Dónde se configura |
|---|---|
| Ollama | `num_ctx` (en el `Modelfile`, la variable `OLLAMA_CONTEXT_LENGTH` o las opciones del modelo) |
| vLLM | `--max-model-len` |
| LiteLLM | `max_input_tokens` en `model_info` (lo que admita el servidor de detrás) |

De ella se reserva **«Reserva para la respuesta»** (`CHATBOT_LLM_RESPONSE_RESERVE_TOKENS`,
1024). El tamaño del prompt se estima sin el tokenizador del modelo, a partir de los
caracteres, con más peso para los dígitos y signos (ver [Caracteres por
token](#caracteres-por-token) más abajo), y, si no cabe, se
ajusta **antes** de enviarlo, en este orden:

1. Si iba el **documento completo**, se envían sus fragmentos más parecidos.
2. Se quita el **historial antiguo**, conservando el último intercambio.
3. Se quitan los **fragmentos** de menor puntuación.
4. Se quita el resto del historial.
5. Si ni el prompt de sistema y la pregunta caben, no se envía: el chat responde que la
   pregunta es demasiado larga para el modelo configurado.

Cada ajuste queda en el log («Prompt ajustado a la ventana del modelo…») y en el registro de
preguntas: la **auditoría** muestra el tamaño del prompt y lo que se quitó, y el **cuadro de
mando** cuenta las preguntas con el prompt recortado. Al guardar, la administración avisa si
«Documento completo hasta» no cabe en la ventana.

Además, se pide al servidor que devuelva cuántos tokens ha contado (`usage`), y se compara con
lo estimado:

- Si cuenta **bastantes menos** de los estimados, lo más probable es que haya recortado el
  prompt porque la ventana configurada es mayor que la del servidor. Esta comprobación
  funciona aunque la ventana no esté configurada.
- Con la ventana configurada, si cuenta **casi toda la ventana** (el 98 % o más), lo más
  probable es que la estimación se quedara corta y el servidor recortara el prompt al tope.
- Con la ventana configurada, si cuenta **más que el límite** (la ventana menos la reserva
  para la respuesta), la estimación se quedó corta: el prompt ocupó parte de la reserva o no
  cabía.

Los dos primeros casos quedan en el log («probablemente lo ha recortado») y en la auditoría
como «recortado por el servidor». El tercero queda en el log («la estimación se ha quedado
corta») y en la auditoría como «estimación por debajo del real». Las dos marcas cuentan en el
cuadro de mando entre las preguntas con el prompt recortado.

`app.diagnose query` muestra el tamaño estimado del prompt, por partes, frente al límite.

Para saber si la estimación es fiable con tu modelo, `app.diagnose tokens` compara lo estimado
con lo que contó el servidor en las preguntas de los últimos 30 días (`--days N` para otro
periodo), por modelo: la mediana y el percentil 95 de la relación real / estimado, cuántas
preguntas superaron lo estimado y el límite actual, y cuántos caracteres por token cubrirían el
95 % de los prompts. Si el percentil 95 pasa de 1, la estimación se queda corta en más del 5 %
de los prompts y el servidor podría recortarlos. Termina con código 2 en ese caso. También
compara distintos pesos de los dígitos y signos (ver más abajo).

#### Caracteres por token

**«Caracteres por token (0 = automático)»** (*Configuración → Modelo de lenguaje*, visible con
la ventana configurada; `CHATBOT_LLM_CHARS_PER_TOKEN`, 0 por defecto) decide cómo se pasan
caracteres a tokens:

- **0, automático:** se calibra para cada modelo con lo que contó el servidor en las preguntas
  de los últimos 30 días. Se toma el valor con el que la estimación habría cubierto el 95 % de
  los prompts, entre 2,5 y 5, sin contar los que el servidor probablemente recortó. Mientras
  no haya 30 preguntas con recuento, se usan 3,5 (algo conservador en español). La
  calibración se recalcula como mucho una vez por hora; al cambiar de modelo empieza de
  nuevo. Necesita que el servidor devuelva el recuento de tokens (`usage`).
- **Un valor fijo (de 1 a 8):** sustituye a la calibración, por ejemplo si el servidor no
  devuelve el recuento o si se quiere más margen. `app.diagnose tokens` muestra cuál cubriría
  el 95 % de los prompts y la calibración vigente de cada modelo.

Cada pregunta guarda los caracteres por token con los que se estimó, así que el informe y la
calibración siguen siendo correctos aunque el valor cambie.

Los caracteres se cuentan **según el contenido**: los dígitos y los signos (puntuación,
símbolos) cuentan el doble que las letras y los espacios, porque los tokenizadores les dedican
bastantes más tokens. Así, un texto numérico o tabular (las filas de una hoja de cálculo, una
tabla de un PDF, URL o códigos como «NOR-013») se estima más alto que una prosa de la misma
longitud, y la calibración no tiene que bajar los caracteres por token de todas las preguntas
para cubrir esas. Los caracteres por token, fijos o calibrados, son los de un texto corriente.
El máximo de contexto de *Recuperación* y «Documento completo hasta» siguen siendo caracteres
sin ponderar; lo que se ajusta a la ventana del modelo, en cambio, cuenta la longitud ponderada.

Cada pregunta guarda también los caracteres del prompt y cuántos son dígitos o signos. Con
ellos, `app.diagnose tokens` compara, por modelo, cómo se ajustaría la estimación con
distintos pesos de los dígitos y signos (`--pesos 1,1.5,2,2.5,3`, los de por defecto): los
caracteres por token que cubrirían el 95 % de los prompts con cada uno y cuánto se
sobreestimaría un prompt típico. El mejor peso es el de menos dispersión; si con tu modelo es
claramente otro, abre una issue con el informe. Las preguntas anteriores no tienen esos datos:
la calibración las usa mientras no haya 30 preguntas nuevas, y luego solo las nuevas.

#### Recuento con el tokenizador de vLLM

Si el modelo lo sirve **vLLM**, el prompt se puede contar con su tokenizador en lugar de solo
estimarlo: **«Tamaño del prompt» → «Contarlo con el tokenizador de vLLM»** (*Configuración →
Modelo de lenguaje*, visible con la ventana configurada; `CHATBOT_LLM_TOKEN_COUNTER=vllm`). Se
usa el endpoint `POST /tokenize` de vLLM con los mensajes del chat, que aplica la plantilla del
modelo: el recuento es el mismo que hará vLLM al responder.

- El prompt se ajusta con la estimación y se cuenta antes de enviarlo. Si no cabe, o si se
  recortó algo y sobra más del 10 % del límite, se corrigen los caracteres por token de esa
  pregunta con lo contado y se vuelve a ajustar: como mucho tres recuentos por pregunta (y, en
  cada reajuste, una búsqueda más en los documentos). Se envía el último que cabe.
- Si el tokenizador no responde (3 segundos como máximo) o falla, se usa la estimación y el log
  lo avisa (como mucho una vez cada cinco minutos).
- La auditoría muestra los tokens según el tokenizador y la exportación los incluye en una
  columna. La estimación se sigue registrando, así que la calibración sigue funcionando.

`/tokenize` está en la raíz del servidor de vLLM, no en `/v1`, y **no pasa por LiteLLM**: si el
modelo se usa a través de LiteLLM u otro proxy, indica en **«URL del servidor vLLM
(tokenizador)»** (`CHATBOT_LLM_TOKENIZER_URL`) la dirección del propio vLLM, sin `/v1` (por
ejemplo, `http://vllm:8000`), alcanzable desde el contenedor del backend. Vacía, se usa la URL
del servidor sin `/v1` (vLLM sin proxy). Se usan los mismos certificados de confianza que con
el modelo. No se envía clave de API: vLLM solo la exige en las rutas de `/v1`.

**Probar conexión** cuenta además un mensaje de prueba con el tokenizador y compara la ventana
configurada con la del servidor (`max_model_len`): si la configurada es mayor, avisa.

Para consultarla o, si una configuración deja la aplicación inservible, volver a los valores de
`.env`:

```bash
docker compose exec backend python -m app.config show
docker compose exec backend python -m app.config reset --group llm   # sin --group: todo
docker compose restart backend
```

## Orígenes sincronizados

Los orígenes (*Documentos → Orígenes sincronizados*) son carpetas cuyos documentos se añaden y se
revisan periódicamente. La revisión la programa el backend y la hace quien atiende la cola: el
propio backend o los workers.

**Carpetas compartidas (SMB).** El backend se conecta él mismo con el usuario y la contraseña del
origen (NTLM), sin montar nada en el servidor. El backend y los workers tienen que poder resolver
el nombre del servidor y llegar a su puerto 445 (o el indicado: `\\servidor:1445\recurso`). Basta
con un usuario con permiso de lectura. La contraseña se guarda cifrada con la clave derivada de
`CHATBOT_SESSION_SECRET`, como las demás.

**WebDAV.** También se conecta el backend, por HTTPS, con los certificados de confianza y el
proxy de *Configuración → Conexiones salientes*, como los documentos web. Admite Basic, Digest y
NTLM (el que pida el servidor; con Negotiate/Kerberos se usa NTLM), así que sirve para Nextcloud,
ownCloud y SharePoint local con autenticación de Windows. La dirección es la de la carpeta: en
Nextcloud, `https://nube/remote.php/dav/files/usuario/Carpeta`; en SharePoint, la de la biblioteca
de documentos (`https://sharepoint/sitios/rrhh/Documentos%20compartidos`). Basta con un usuario con
permiso de lectura; en Nextcloud conviene una contraseña de aplicación.

**Carpetas del servidor.** Para leer un recurso montado en el host (por ejemplo, un NFS), se monta
en los contenedores del backend y de los workers, de solo lectura, dentro de una carpeta que se
habilita con `CHATBOT_SOURCES_LOCAL_ROOT`. Solo se admiten orígenes dentro de ella: sin esta
variable, la administración podría leer cualquier fichero del contenedor. Por ejemplo, en un
`docker-compose.override.yml`:

```yaml
services:
  backend:
    environment:
      CHATBOT_SOURCES_LOCAL_ROOT: /origenes
    volumes:
      - /mnt/normativa:/origenes/normativa:ro
  # Y lo mismo en `worker` si se usa docker-compose.escalado.yml.
```

El origen se da de alta con la carpeta `normativa`, relativa a `/origenes`.

Los documentos que vienen de un origen muestran de cuál y su ruta. Su categoría la decide el
origen: si se cambia a mano, la siguiente revisión la vuelve a poner. Un documento borrado a mano
vuelve a darse de alta en la siguiente revisión si el fichero sigue en el origen. Al eliminar un
origen se elige si se borran también sus documentos o se conservan como subidos a mano.

## Usuarios con LDAP

El modo de acceso y la conexión con el directorio se configuran en *Administración →
Configuración → Usuarios* (los valores iniciales se toman de `CHATBOT_AUTH_MODE` y
`CHATBOT_LDAP_*`, ver [Configuración de la aplicación](#configuración-de-la-aplicación)).

Por defecto (acceso «Sin inicio de sesión») el chat es anónimo: todas las conversaciones forman
un único historial compartido y la administración usa la cuenta local
(`CHATBOT_ADMIN_USERNAME`/`CHATBOT_ADMIN_PASSWORD`, en `.env`).

**Contraseña de la cuenta local.** `CHATBOT_ADMIN_PASSWORD` es la contraseña inicial. La cuenta
local puede cambiarla en *Configuración → Acceso y seguridad → Contraseña de la cuenta local*
(con la actual; al menos 12 caracteres): se guarda en la base de datos como hash (scrypt) y la
del `.env` deja de valer. Si se pierde:

```bash
docker compose exec backend python -m app.admin_password         # pide una nueva
docker compose exec backend python -m app.admin_password --env   # vuelve a la del .env
```

**Sesiones privadas (sin LDAP)**: en *Administración → Mensaje inicial → Acceso al chat* se
puede marcar «Sesiones privadas y temporales» (desactivado por defecto). Cada visitante recibe
al entrar su propia sesión (`anon:<uuid>`), sin pantalla de inicio de sesión: solo ve sus
conversaciones y, al pulsar «Terminar sesión» (o al caducar la sesión tras el tiempo sin
actividad de *Configuración → Usuarios*), empieza una nueva sin conversaciones. Mientras esté
activado, el historial compartido no se muestra (no se borra) y vuelve a verse al desactivarlo;
las conversaciones privadas no aparecen en él. Todas se conservan en la base de datos para
auditoría y cada sesión queda en el log («Sesión privada», con su `user_id`). Crear sesiones
privadas tiene su propio límite por IP (el del chat), no el de
los inicios de sesión, para no bloquear a varias personas detrás de una misma IP. La sesión de
administración y la sesión privada son independientes: entrar o salir de una no cierra la otra.

Con acceso por **usuarios del directorio (LDAP)**:

- Cada usuario inicia sesión con su cuenta del directorio y **solo ve sus conversaciones**.
- Los miembros del grupo de administración acceden a la administración con su usuario. Las versiones del prompt registran quién las guardó.
- La cuenta local de administración sigue funcionando si está definida: sirve como acceso de
  emergencia cuando el directorio no está disponible. Sus credenciales nunca se envían al
  directorio. Si no se necesita, deja `CHATBOT_ADMIN_PASSWORD` vacío.

El backend busca al usuario con la cuenta de servicio, comprueba la contraseña haciendo *bind*
con su DN y, después, comprueba la pertenencia al grupo de administración. Los valores
introducidos se escapan antes de construir los filtros LDAP.

Salvaguardas al guardar la configuración de usuarios:

- Para activar LDAP o cambiar su conexión, el directorio tiene que responder con esos valores
  (cuenta de servicio y base de usuarios); si no, no se guarda. Se comprueba lo mismo que
  necesita el inicio de sesión: que la cuenta de servicio encuentra usuarios en la base con
  el filtro configurado. No hace falta que pueda leer el objeto de la base en sí (en Active
  Directory es habitual que solo tenga permiso sobre los usuarios). **Probar conexión** hace
  la misma comprobación sin guardar y, si se indica un usuario de prueba, comprueba también
  su inicio de sesión y si es administrador. Si falla, el motivo (con la respuesta del
  servidor) aparece en pantalla y en el log del backend.
- No se guarda una configuración con la que nadie podría entrar en la administración (sin
  cuenta local y sin grupo de administración LDAP).
- Al cambiar de modo, las sesiones abiertas del modo anterior se cierran.

Valores iniciales de ejemplo en `.env` (también se pueden introducir directamente en la
administración):

**OpenLDAP**

```dotenv
CHATBOT_AUTH_MODE=ldap
CHATBOT_LDAP_URL=ldaps://ldap.ejemplo.org:636
CHATBOT_LDAP_BIND_DN=cn=chatbot,ou=services,dc=ejemplo,dc=org
CHATBOT_LDAP_BIND_PASSWORD=...
CHATBOT_LDAP_USER_BASE_DN=ou=people,dc=ejemplo,dc=org
CHATBOT_LDAP_USER_FILTER=(uid={username})
CHATBOT_LDAP_USER_ID_ATTRIBUTE=uid
CHATBOT_LDAP_DISPLAY_NAME_ATTRIBUTE=cn
# groupOfNames, groupOfUniqueNames o posixGroup
CHATBOT_LDAP_ADMIN_GROUP_DN=cn=chatbot-admins,ou=groups,dc=ejemplo,dc=org
# Opcional: quién accede a la auditoría (sin él, los administradores)
CHATBOT_LDAP_AUDITOR_GROUP_DN=cn=chatbot-auditores,ou=groups,dc=ejemplo,dc=org
```

**Active Directory**

```dotenv
CHATBOT_AUTH_MODE=ldap
CHATBOT_LDAP_URL=ldaps://dc01.empresa.local:636
CHATBOT_LDAP_BIND_DN=CN=svc-chatbot,OU=Servicios,DC=empresa,DC=local
CHATBOT_LDAP_BIND_PASSWORD=...
CHATBOT_LDAP_USER_BASE_DN=OU=Usuarios,DC=empresa,DC=local
CHATBOT_LDAP_USER_FILTER=(&(objectClass=user)(sAMAccountName={username}))
CHATBOT_LDAP_USER_ID_ATTRIBUTE=sAMAccountName
CHATBOT_LDAP_DISPLAY_NAME_ATTRIBUTE=displayName
CHATBOT_LDAP_ADMIN_GROUP_DN=CN=Chatbot-Admins,OU=Grupos,DC=empresa,DC=local
CHATBOT_LDAP_AUDITOR_GROUP_DN=CN=Chatbot-Auditores,OU=Grupos,DC=empresa,DC=local
CHATBOT_LDAP_NESTED_GROUPS=true
```

Notas:

- **TLS**: usa `ldaps://` o StartTLS; el certificado del servidor se verifica siempre. Si la
  CA es interna, pega su certificado (PEM) en *Certificado de la CA*, o copia el fichero al
  volumen (por ejemplo `docker compose cp ca.pem backend:/data/ldap-ca.pem`) y define en `.env`
  `CHATBOT_LDAP_CA_CERT_FILE=/data/ldap-ca.pem`. Ese fichero es del despliegue: sigue en `.env`
  y se lee en cada conexión (se puede renovar sin tocar la administración); el certificado
  pegado en la administración tiene prioridad.
- La contraseña de la cuenta de servicio se guarda cifrada, como las claves de API.
- El identificador del usuario es el valor del atributo del identificador en minúsculas.
  Si se cambia ese atributo, los usuarios dejarán de ver sus conversaciones anteriores.
- Los permisos se leen al iniciar sesión: si se añade o quita a alguien del grupo de
  administración, el cambio se aplica en su siguiente inicio de sesión (la sesión se cierra
  tras el tiempo sin actividad de *Configuración → Usuarios*, 8 horas por defecto).
- Las conversaciones creadas en modo anónimo pertenecen al usuario `anonymous` y no aparecen
  en el historial de nadie al activar LDAP.
- **Acceso anónimo opcional**: en *Administración → Mensaje inicial → Acceso al chat* se puede
  marcar «Permitir el acceso anónimo» (desactivado por defecto). La pantalla de inicio de
  sesión muestra entonces «Acceder de forma anónima». Cada acceso anónimo recibe un id propio
  (`anon:<uuid>`): solo ve sus conversaciones, no las de otras personas anónimas ni las de los
  usuarios del directorio, y al cerrar sesión (o caducar la sesión) deja de verlas; un nuevo
  acceso empieza sin conversaciones. Las conversaciones se **conservan** en la base de datos
  para auditoría (`user_id` empieza por `anon:`) y cada acceso queda en el log («Acceso
  anónimo», con su `user_id`). Un acceso anónimo nunca administra. Al desmarcar la casilla, las
  sesiones anónimas abiertas dejan de funcionar en su siguiente petición. Ten en cuenta que,
  activado, cualquiera que llegue a la aplicación puede usar el chat y abrir los documentos
  citados en las respuestas.
- Si el directorio no responde, el inicio de sesión muestra un aviso y el log del backend
  registra el motivo. Las sesiones ya iniciadas siguen funcionando.
- Es imprescindible definir `CHATBOT_SESSION_SECRET`; con HTTPS, también
  `CHATBOT_SESSION_COOKIE_SECURE=true`.

## Apariencia e identidad corporativa

Los colores, tipos de letra, logo y textos del pie se configuran en *Administración →
Apariencia*. Los valores para el Ayuntamiento de Valladolid, según su manual de estilos para
aplicaciones internas, están en [estilos-valladolid.md](estilos-valladolid.md).

## Varios chatbots

*Administración → Chatbots* permite crear varios chatbots (ver el
[README](../README.md#varios-chatbots)). Los datos de una instalación anterior pasan al chatbot
**predeterminado** (identificador `general`), que no se puede eliminar, y no hay que reindexar.

Quién puede usar cada chatbot activado (se comprueba en cada petición):

| Quién | Chatbots |
|---|---|
| Administradores | Todos |
| Con cuenta de LDAP | Los que no tienen grupo y los de un grupo al que pertenece |
| Acceso anónimo con LDAP | Los que lo permiten (*Mensaje inicial → Acceso al chat*) |
| Sin LDAP | Los que no tienen grupo |

- El **grupo** se indica con su DN (`cn=rrhh,ou=groups,dc=ejemplo,dc=org`). La pertenencia se
  comprueba al iniciar sesión: los cambios en el directorio, o un grupo nuevo, se aplican al volver
  a entrar. Desactivar un chatbot, quitarle el acceso anónimo o cambiarle el grupo tiene efecto al
  momento.
- Un chatbot con grupo no puede permitir además el acceso anónimo ni tener widget.
- **Sin LDAP** no hay grupos que comprobar: un chatbot con grupo solo se puede usar mientras está
  abierta la sesión de la cuenta local de administración.
- Al perder el acceso a un chatbot dejan de verse sus conversaciones, pero se conservan.
- Solo se puede **eliminar** un chatbot sin documentos ni conversaciones; si no, se desactiva. El
  registro de preguntas conserva su título.
- El **identificador** no se puede cambiar: está en las direcciones (`/b/rrhh`) y en el widget.

Cada chatbot tiene su propia colección en el índice: el predeterminado, la de siempre; los demás,
`<colección>__<número>`. En Qdrant, «Reindexar todo» (desde *Configuración*) y la restauración de
copias borran todas las que tengan ese nombre: no lo uses para otras colecciones.
*Reindexar todo* en *Documentos* es solo del chatbot elegido.

## Widget para otras webs

Con [varios chatbots](#varios-chatbots), cada uno tiene su widget, con sus orígenes permitidos. El
código que da la administración indica cuál; sin `data-chatbot`, es el predeterminado:

```html
<script src="https://chatbot.organizacion.es/widget/chatbot.js" data-chatbot="rrhh" async></script>
```


*Administración → Widget* activa el widget, fija los **orígenes permitidos** y da el código que
se pega en las páginas de la web (antes de `</body>`):

```html
<script src="https://chatbot.organizacion.es/widget/chatbot.js" async></script>
```

Funciona así:

- **Requisito:** el acceso anónimo (con LDAP) o las sesiones privadas (sin LDAP), en *Mensaje
  inicial → Acceso al chat*. Con el historial compartido no funciona. Si se desactivan, el
  widget deja de funcionar al momento, también en las páginas ya abiertas.
- **Orígenes permitidos:** esquema, servidor y puerto de cada web (`https://www.organizacion.es`,
  `http://intranet:8080`), sin ruta. Una web con otro origen no ve el widget. Solo las rutas
  `/api/v1/widget/*` responden a otros orígenes (CORS, sin cookies); el resto de la API no.
- **Sesión:** cada visitante recibe un token firmado con `CHATBOT_SESSION_SECRET`, ligado a la
  web que lo pidió, que caduca a las 8 horas. Si el secreto cambia (o no se define y el
  contenedor se reinicia), el widget empieza una conversación nueva.
- **Fuentes:** los enlaces a los documentos citados llevan una firma que caduca a las 24 horas,
  y se abren sin iniciar sesión, también con LDAP. Quien tenga el enlace puede abrir ese
  documento mientras no caduque.
- **Registro:** las preguntas aparecen en el cuadro de mando y la auditoría con el acceso
  «widget», con la IP y el navegador del visitante. El límite de peticiones del chat se aplica
  por IP, como en el chat.

Requisitos de la web anfitriona:

- **HTTPS:** si la web usa HTTPS, el chatbot también debe usarlo: el navegador bloquea un
  script `http://` en una página `https://` (contenido mixto).
- **Política de seguridad de contenidos (CSP):** si la web la tiene, debe permitir la dirección
  del chatbot en `script-src` (el script), `connect-src` (las preguntas) e `img-src` (el icono
  configurado). Por ejemplo:
  `script-src 'self' https://chatbot.organizacion.es; connect-src 'self' https://chatbot.organizacion.es; img-src 'self' https://chatbot.organizacion.es`.
  Los estilos van dentro del propio widget (`style-src` no necesita cambios si admite
  `<style>` en línea; si no, añade `'unsafe-inline'`).

Con un **proxy propio** delante del chatbot, este debe dejar pasar sin cambios las cabeceras
`Origin`, `Authorization` y `Sec-Fetch-Site` y las peticiones `OPTIONS` de `/api/v1/widget/*`,
y no añadir cabeceras CORS propias. `/widget/chatbot.js` no lleva el hash en el nombre (las webs
lo incluyen con una dirección fija): nginx lo sirve con `Cache-Control: no-cache`, así que los
navegadores toman la versión nueva tras una actualización.

En desarrollo (`npm run dev`), `/widget/chatbot.js` carga el código fuente del widget
(`frontend/widget/src`), para probarlo desde otra web sin compilarlo.

## HTTPS

El contenedor `frontend` sirve HTTP. Para servir la aplicación por HTTPS hay dos opciones:

- **`docker-compose.https.yml`** (recomendada si no hay otro proxy): añade
  [Caddy](https://caddyserver.com) delante de la aplicación, con un certificado autofirmado o
  con el de la organización. Sirve igual en una DMZ que en la red interna, y no necesita salida
  a Internet: los certificados nunca se piden a Let's Encrypt ni a otra CA pública.
- **El proxy inverso de la organización** (nginx, Traefik, un balanceador…), ver
  [Con un proxy HTTPS propio](#con-un-proxy-https-propio).

### Con docker-compose.https.yml

```
navegador ──► caddy (:443, :80 redirige) ──► frontend (nginx) ──► backend
               └ volumen caddy-data: CA interna y certificados
```

En `.env`:

```bash
# Nombre (o IP) con el que acceden los usuarios; varios separados por comas
CHATBOT_DOMAIN=chatbot.ejemplo.es
# interno (autofirmado) | certificado (el de la organización)
CHATBOT_TLS=certificado
# Para no repetir -f en cada comando de docker compose (logs, copias…)
COMPOSE_FILE=docker-compose.yml:docker-compose.https.yml
```

Y arranca como siempre:

```bash
docker compose up -d --build
docker compose ps        # caddy, frontend y backend deben aparecer como "healthy"
```

Con el escalado, añade el fichero:
`COMPOSE_FILE=docker-compose.yml:docker-compose.escalado.yml:docker-compose.https.yml`.

Este compose:

- Publica el puerto 443 (TCP, y UDP para HTTP/3) y el 80, que solo redirige a HTTPS. El
  frontend deja de publicar el 8080.
- Activa la cookie de sesión segura (`CHATBOT_SESSION_COOKIE_SECURE=true`) y la cabecera HSTS.
- Mantiene el streaming del chat sin búfer, sin límite propio de tamaño de subida (el de nginx,
  `CHATBOT_MAX_BODY_SIZE`, sigue aplicándose).
- Conserva la IP real de los clientes para el límite de peticiones y la auditoría: Caddy
  sustituye el `X-Forwarded-For` que envíe el cliente por su IP, y nginx se fía solo de Caddy
  (ver `CHATBOT_TRUSTED_PROXIES` abajo).

| Variable | Por defecto | Uso |
|---|---|---|
| `CHATBOT_DOMAIN` | — (obligatoria) | Nombres o IP del servidor. Deben coincidir con los del certificado |
| `CHATBOT_TLS` | `interno` | `interno` (autofirmado) o `certificado` (el de la organización) |
| `CHATBOT_CERTS_DIR` | `./certs` | Directorio con `cert.pem` y `key.pem` (modo `certificado`) |
| `CHATBOT_HTTPS_PORT` | `443` | Puerto HTTPS |
| `CHATBOT_HTTP_REDIRECT_PORT` | `CHATBOT_HTTP_PORT` o `80` | Puerto HTTP (solo redirige a HTTPS). Sin indicarlo, se usa `CHATBOT_HTTP_PORT` si está definido y, si no, el 80 |
| `CHATBOT_HTTP_BIND` | `0.0.0.0` | Interfaz en la que se publican los puertos |
| `CHATBOT_HSTS_MAX_AGE` | `31536000` | Segundos durante los que el navegador solo usará HTTPS |

**Otros puertos.** Por ejemplo, HTTPS en el 9443 y la redirección en el 9080 (útil si el 443
y el 80 están ocupados o si Docker no tiene privilegios para puertos por debajo del 1024), en el
`.env` del proyecto:

```bash
CHATBOT_HTTPS_PORT=9443
CHATBOT_HTTP_REDIRECT_PORT=9080   # o CHATBOT_HTTP_PORT=9080
```

Caddy escucha dentro del contenedor en esos mismos puertos, así que la redirección los
incluye (`http://chatbot.ejemplo.es:9080/` → `https://chatbot.ejemplo.es:9443/`). Los usuarios
entran por `https://chatbot.ejemplo.es:9443`; `CHATBOT_DOMAIN` sigue siendo solo el nombre, sin
el puerto. Antes de arrancar, `docker compose config | grep published` debe mostrar 9443 y
9080 (si muestra 443 u 80, las variables no se están leyendo: ver
[Opciones del compose](#opciones-del-compose)).

> **Al actualizar:** si el `.env` ya tenía `CHATBOT_HTTP_PORT` (p. ej. `8080`) y se usa
> `docker-compose.https.yml` sin `CHATBOT_HTTP_REDIRECT_PORT`, la redirección pasa a escuchar en
> ese puerto en lugar del 80. Para mantener el 80, añade `CHATBOT_HTTP_REDIRECT_PORT=80`.

**Red interna o DMZ.** Caddy no necesita salida a Internet (el backend sí necesita llegar al
servidor de IA, como siempre). En el cortafuegos basta con abrir el puerto 443 hacia el
servidor; el 80 es opcional (sin él, quien escriba `http://` no será redirigido).

- **En una DMZ** o con usuarios en equipos no gestionados, usa un certificado real (modo
  `certificado`) emitido por una CA en la que confíen los navegadores: comercial, o la
  corporativa si solo acceden equipos de la organización.
- **En la red interna**, lo mejor también es el certificado de la CA corporativa. El modo
  `interno` sirve para pruebas o si no se dispone de él, instalando su CA en los equipos.

#### Certificado autofirmado (`CHATBOT_TLS=interno`)

Caddy crea su propia CA y emite y renueva solo el certificado del servidor (también para una
IP). Los navegadores mostrarán un aviso hasta que se instale en los equipos el certificado
raíz de esa CA:

```bash
docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt ./chatbot-ca.crt
```

- **Windows**: instálalo en *Entidades de certificación raíz de confianza* del equipo, o
  distribúyelo por directiva de grupo (GPO). Chrome y Edge usan ese almacén; Firefox también,
  si está activada `security.enterprise_roots.enabled` (por defecto en Windows).
- **Linux**: cópialo a `/usr/local/share/ca-certificates/` y ejecuta `update-ca-certificates`.

Mientras los equipos no confíen en la CA, define `CHATBOT_HSTS_MAX_AGE=0`: con HSTS, el
navegador no permite continuar tras el aviso del certificado.

La CA se guarda en el volumen `caddy-data` (es válida unos 10 años). Si se pierde el volumen se
crea otra y hay que volver a instalarla en los equipos: incluye el volumen en las copias (ver
[Copias de seguridad](#copias-de-seguridad)).

#### Certificado de la organización (`CHATBOT_TLS=certificado`)

Copia en `certs/` (o en `CHATBOT_CERTS_DIR`), en formato PEM:

- `cert.pem`: el certificado del servidor seguido de los intermedios (cadena completa; el del
  servidor, primero). Debe incluir en *Nombres alternativos del sujeto* (SAN) los de
  `CHATBOT_DOMAIN`.
- `key.pem`: su clave privada, **sin contraseña**.

Si la CA lo entrega en formato `.pfx` o `.p12` (habitual en una CA de Windows):

```bash
openssl pkcs12 -in certificado.pfx -clcerts -nokeys -out servidor.pem
openssl pkcs12 -in certificado.pfx -cacerts -nokeys -out intermedios.pem
openssl pkcs12 -in certificado.pfx -nocerts -nodes -out certs/key.pem
cat servidor.pem intermedios.pem > certs/cert.pem
chmod 600 certs/key.pem
```

(Quita de `intermedios.pem` el certificado raíz, si viene: no hace falta enviarlo.) El
directorio `certs/` está en `.gitignore`.

Comprueba el certificado que se sirve:

```bash
openssl s_client -connect chatbot.ejemplo.es:443 -servername chatbot.ejemplo.es </dev/null \
  | openssl x509 -noout -subject -issuer -dates
```

**Renovación.** Caddy no vigila los ficheros: tras sustituirlos, recárgalo (sin cortar las
conexiones):

```bash
docker compose exec caddy caddy reload --config /etc/caddy/Caddyfile --force
```

Programa un aviso antes de la fecha de caducidad (`notAfter` en la salida anterior).

### Con un proxy HTTPS propio

Coloca el proxy delante del frontend, apuntando a `http://127.0.0.1:8080`, con
`CHATBOT_HTTP_BIND=127.0.0.1` y `CHATBOT_SESSION_COOKIE_SECURE=true`.

El proxy debe:

- No almacenar en búfer las respuestas de `/api/v1/chat` (streaming SSE). En nginx:
  `proxy_buffering off;` y `proxy_read_timeout 300s;`.
- Permitir subidas del tamaño configurado (`client_max_body_size` en nginx).
- Enviar `X-Forwarded-For` con la IP del cliente (sustituyendo, no añadiendo, la que envíe el
  propio cliente si este no es de confianza) y `X-Forwarded-Proto`.

**IP real de los clientes.** El límite de peticiones y la auditoría usan la IP del cliente.
Por seguridad, el nginx del contenedor ignora las cabeceras `X-Forwarded-*` que reciba: detrás
de otro proxy, todas las peticiones parecerían venir de él. Indica en `.env` la IP (o rangos
CIDR, separados por espacios o comas) del proxy y vuelve a crear el contenedor:

```bash
CHATBOT_TRUSTED_PROXIES=10.0.0.5
```

```bash
docker compose up -d frontend
docker compose logs frontend | grep proxies     # «IP real tomada de X-Forwarded-For de: …»
```

## Actualización

```bash
git pull
docker compose up -d --build
```

Las migraciones de la base de datos se aplican solas al arrancar el backend. Haz antes una copia
de seguridad (ver abajo). Si una versión cambia el modelo de embeddings o el troceado, pulsa
**Reindexar todo** en *Administración → Documentos*: vacía el índice y vuelve a indexar todos
los documentos (mientras tanto, el chat responde sin ellos).

## Logs

```bash
docker compose logs -f backend
docker compose logs -f frontend
```

El backend escribe una línea JSON por evento (`CHATBOT_LOG_FORMAT=json`), apta para Loki, ELK u
otros agregadores. Cada petición se registra con método, ruta, estado y duración, y lleva un
`request_id` que también aparece en la cabecera `X-Request-ID` de la respuesta: sirve para
localizar en el log los errores que reporte un usuario. Nunca se registra el contenido de los
mensajes.

Docker rota los logs según su configuración (`/etc/docker/daemon.json`). Por ejemplo:

```json
{ "log-driver": "json-file", "log-opts": { "max-size": "20m", "max-file": "5" } }
```

## Errores del modelo y límite de peticiones

- Si el servidor de IA falla, el chat muestra un mensaje según la causa (tiempo de espera, sin
  conexión, saturado, credenciales, conversación demasiado larga) y el detalle técnico queda en
  el log del backend. La pregunta del usuario se conserva en el historial.
- Si el servicio de embeddings o el índice vectorial no responden, por defecto el chat
  responde sin documentación y lo avisa encima de la respuesta (el modelo responde con lo que
  sabe por su cuenta). Con **«Si no se puede consultar la documentación»** (*Recuperación*,
  `CHATBOT_RAG_ON_RETRIEVAL_FAILURE`) en **«No responder y mostrar un error»** (`refuse`), no
  se llama al modelo: el chat muestra «No se puede consultar la documentación en este momento»
  y la pregunta queda en el registro como error. Es lo recomendable si una respuesta sin
  respaldo documental es peor que ninguna.
- Límite por IP y minuto, configurable en la administración (`0` lo desactiva): chat (20) e
  inicios de sesión (5). Al superarlo, la API responde `429` con la cabecera `Retry-After`.

## Auditoría

Cada pregunta queda registrada con su respuesta, el usuario, la IP, el navegador, la hora, el
tiempo de respuesta, el modelo, la versión del prompt, la consulta de búsqueda y los documentos
mostrados. Un proceso revisa periódicamente lo nuevo desde la última ejecución:

- **Reglas** (siempre): datos sensibles en la respuesta (DNI/NIE, IBAN, tarjetas, correos,
  teléfonos, claves) e intentos de manipular al asistente en la pregunta.
- **Modelo revisor** (activable): clasifica intención maliciosa, respuesta inapropiada e
  información sensible. Solo revisa lo de los últimos `CHATBOT_AUDIT_LLM_HISTORY_DAYS` días.
- **Preguntas sin documentación**: si entre las preguntas revisadas hay al menos
  `CHATBOT_AUDIT_RETRIEVAL_FAILURE_THRESHOLD` (10 por defecto; *Configuración → Auditoría*,
  «Alerta por preguntas sin documentación»; 0 la desactiva) en las que no se pudo consultar la
  documentación, se crea **una** alerta de gravedad media para toda la revisión, asociada a la
  última pregunta afectada. No es un problema de esas preguntas, sino del servicio de
  embeddings o del índice: revisa `/api/v1/health` y el log.

Los avisos se gestionan en *Administración → Auditoría*. La revisión se programa allí (cada hora
o a diario) y la ejecuta la propia API; también se puede lanzar a mano desde esa pantalla o
desde un cron externo:

```bash
docker compose exec backend python -m app.audit run
```

**Quién accede.** Sin grupo de auditores (`CHATBOT_LDAP_AUDITOR_GROUP_DN`, también en
*Configuración → Usuarios*), los administradores son también auditores. Con él, solo sus
miembros ven la auditoría: un auditor que no administra entra en la administración y solo ve
esa pantalla, y un administrador que no es auditor no la ve. La cuenta local de administración
(`CHATBOT_ADMIN_PASSWORD`) solo audita si no hay grupo de auditores. Cada consulta a la
auditoría queda en el log («Acceso a la auditoría»).

Nunca hay dos revisiones a la vez. Si se configuran los avisos por correo (SMTP), se envía un
resumen de los avisos de la gravedad elegida, sin los textos de las preguntas. Pasado
`CHATBOT_AUDIT_RETENTION_DAYS` días, el usuario se sustituye por un seudónimo irreversible
(derivado de `CHATBOT_SESSION_SECRET`) y se borran la IP, el navegador y el nombre; los textos
se conservan.

## Copias de seguridad

Una copia incluye la base de datos (conversaciones, prompts, configuración y documentos) y los
ficheros originales subidos. Las claves de API van cifradas con `CHATBOT_SESSION_SECRET`: para
restaurarlas en otro servidor, usa la misma clave o vuelve a introducirlas. El índice vectorial
no se incluye: se reconstruye a partir de los documentos al restaurar.

Los comandos son los mismos con SQLite y con [PostgreSQL](#base-de-datos-postgresql):

- **SQLite**: la copia contiene el fichero de la base de datos.
- **PostgreSQL**: la copia contiene un volcado portable de las tablas (JSON), hecho en una
  única transacción, y la versión del esquema. Se restaura en una instalación con PostgreSQL de
  la misma versión de la aplicación o de una posterior (al restaurar se aplican las migraciones
  que falten).

Una copia de SQLite no se restaura en PostgreSQL ni al revés.

Con los [originales en S3](#originales-en-s3), la copia los descarga del bucket y los guarda en
el fichero como si estuvieran en el disco: una copia hecha con S3 se restaura en una instalación
con disco y al revés. Si la organización ya hace copias del bucket, `--sin-ficheros` deja fuera
los originales (solo la base de datos); al restaurar una copia así, se conservan los originales
que haya.

### Crear una copia

Se puede hacer con la aplicación en marcha:

```bash
docker compose exec backend python -m app.backup create --keep 7
```

Crea `/data/backups/chatbot-backup-<fecha>.tar.gz` y conserva las 7 más recientes. Para sacarla
del servidor:

```bash
docker compose cp backend:/data/backups ./backups
```

**Copia diaria** con cron en el servidor (a las 3:00, guardando una copia fuera del volumen):

```cron
0 3 * * * cd /opt/chatbot-rag && docker compose exec -T backend python -m app.backup create --keep 7 && docker compose cp backend:/data/backups /srv/copias/chatbot
```

Guarda las copias también en otro equipo o almacenamiento: el volumen de Docker no protege ante
un fallo del disco.

Con un servidor PostgreSQL de la organización, su administrador puede hacer además sus propias
copias con `pg_dump`; la de la aplicación sigue haciendo falta por los documentos subidos.

**Con `docker-compose.https.yml` y certificado autofirmado**, guarda también el volumen
`caddy-data`, que contiene la CA interna instalada en los equipos (y su clave privada: protege
la copia):

```bash
docker run --rm -v chatbot-rag_caddy-data:/data:ro -v "$PWD/backups:/copia" alpine \
  tar czf /copia/caddy-data.tar.gz -C /data .
```

Para restaurarlo, con Caddy parado (`docker compose stop caddy`), extrae la copia en el volumen
(`tar xzf /copia/caddy-data.tar.gz -C /data` en el mismo contenedor, sin `:ro`).

### Restaurar una copia

Con la aplicación parada, usando un contenedor temporal sobre el mismo volumen:

```bash
docker compose stop backend
docker compose run --rm -v "$PWD/backups:/restaurar:ro" --entrypoint python backend \
  -m app.backup restore /restaurar/chatbot-backup-20261118-030000.tar.gz --force
docker compose start backend
```

`--force` sustituye la base de datos y los documentos actuales (con S3, vacía el prefijo del
bucket y sube los originales de la copia; el bucket debe estar en marcha). Al arrancar, el backend reindexa
todos los documentos (en *Administración → Documentos* se ve el progreso). Mientras tanto, el
chat responde sin documentación.

Con el despliegue escalado, para también los workers (`docker compose stop backend worker`) y
arráncalos después. Con PostgreSQL, la base de datos debe estar en marcha (el comando la
arranca si es el contenedor de `docker-compose.postgres.yml`). La restauración vacía las tablas
de la aplicación (no toca otras del mismo esquema), carga las de la copia y aplica las
migraciones; si se interrumpe, vuelve a ejecutarla con `--force`.

### Instalación nueva a partir de una copia

```bash
docker compose up -d --no-start      # crea el volumen y las imágenes
docker compose run --rm -v "$PWD/backups:/restaurar:ro" --entrypoint python backend \
  -m app.backup restore /restaurar/chatbot-backup-20261118-030000.tar.gz
docker compose up -d
```

Con PostgreSQL, la base de datos debe estar vacía (sin las tablas de la aplicación); si no, usa
`--force`.

## Comprobación del despliegue

`scripts/docker-smoke.sh` construye las imágenes, arranca un entorno aislado con modelos
simulados (puerto 18080) y comprueba el recorrido principal: aplicación web, API, chat en
streaming, subida e indexación de un documento, límite de peticiones, copia de seguridad,
persistencia de los datos y formato de los logs. Al terminar elimina contenedores y volúmenes.
Se ejecuta también en el CI.

`scripts/ldap-smoke.sh` comprueba el modo LDAP contra un OpenLDAP real en Docker, con TLS y una
CA de prueba: rechazo de certificados no verificados, inicio de sesión, rol de administración por
grupo, aislamiento de las conversaciones entre usuarios, intentos de inyección y comportamiento
cuando el directorio no responde. También se ejecuta en el CI.

`scripts/escalado-smoke.sh` comprueba el despliegue escalado con dos workers: indexación desde
la cola de Redis, búsqueda en Qdrant, eliminación de documentos y copia y restauración (con la
colección de Qdrant vaciada y reindexada por los workers). También se ejecuta en el CI.

`scripts/postgres-smoke.sh` comprueba el despliegue con PostgreSQL y el escalado (dos workers
indexando a la vez): migraciones en PostgreSQL (sin SQLite), conversaciones y documentos
guardados en él, estado «degraded» con PostgreSQL parado, recuperación tras reiniciarlo sin
reiniciar la API, persistencia de los datos y que la contraseña (con caracteres especiales) no
aparece en los logs, y la copia de seguridad en formato portable y su restauración (con la
reindexación en Qdrant por los workers). También se ejecuta en el CI.

`scripts/s3-smoke.sh` comprueba los [originales en S3](#originales-en-s3) con RustFS (puerto
18140): migración desde el disco (repetida, sin copiar dos veces), descarga parcial de un PDF
servido desde el bucket, subida, reindexación y chat con S3, `app.storage check`, copia de
seguridad con los originales y restauración en el bucket, y vuelta al disco. También se ejecuta
en el CI.

`scripts/https-smoke.sh` comprueba el despliegue con `docker-compose.https.yml` (puertos 18443
y 18081) en sus dos modos: certificado autofirmado (extrayendo la CA interna) y certificado
propio (con una CA de prueba, incluida su renovación), la redirección a HTTPS, HSTS, la cookie
segura, el streaming del chat sin búfer, una subida grande y la IP real del cliente (sin
aceptar una falsificada). También se ejecuta en el CI.

## Solución de problemas

| Síntoma | Causa probable |
|---|---|
| `backend` no llega a *healthy* | Revisa `docker compose logs backend`: variables mal escritas, migración fallida, falta `CHATBOT_SESSION_SECRET` (o es corta) o `CHATBOT_ADMIN_PASSWORD` es la de ejemplo |
| La respuesta del chat aparece de golpe al final | Un proxy intermedio almacena en búfer el SSE (`proxy_buffering off`) |
| `413 Request Entity Too Large` al subir | Aumenta `CHATBOT_MAX_BODY_SIZE` (y `client_max_body_size` en el proxy externo) |
| El modelo dice que no tiene la información aunque el documento se envía | El servidor recorta el prompt: configura la [ventana de contexto](#ventana-de-contexto-del-modelo) y revisa el log («probablemente lo ha recortado») |
| «No se pudo conectar con el modelo» | El contenedor no alcanza `CHATBOT_LLM_BASE_URL`. Si el servidor de IA está en el mismo equipo, usa su IP o `host.docker.internal`, no `localhost` |
| «El certificado del servidor no es de una CA de confianza» o «no supera la comprobación X.509 estricta» | El servidor que indica el error (web, servidor al que redirige, modelo o embeddings) usa una CA propia, o la conexión pasa por un proxy que inspecciona TLS (el error lo avisa): ver [Certificados de una CA propia](#certificados-de-una-ca-propia) |
| Las sesiones de administración se pierden al reiniciar (fuera de Docker) | Falta `CHATBOT_SESSION_SECRET` |
| Todos los usuarios reciben `429` a la vez | Hay un proxy delante sin configurar `real_ip` (ver HTTPS) |
| El modelo dice que los documentos no contienen la respuesta | Revisa el índice y la recuperación con `app.diagnose` (abajo) |
| El log avisa de ficheros «que no son de ningún documento» o de documentos sin su original | Revisa la carpeta de originales (abajo) |
| «El almacenamiento de los documentos no responde» al abrir un original o al subir | Con S3, el backend no alcanza el bucket: revisa `docker compose logs rustfs` (o el servidor S3), `CHATBOT_S3_*` y `python -m app.storage check` |
| La cabecera muestra «Documentación no disponible» | `/api/v1/health` no alcanza el índice vectorial o el servicio de embeddings: el chat responde sin documentación y lo avisa en cada respuesta. Revisa `docker compose logs backend` («Estado: falla…») y la configuración de embeddings. El estado se comprueba como mucho una vez por minuto; el healthcheck de Docker no reinicia el contenedor por esto |

### Carpeta de los originales

Cada subida se escribe primero en un temporal (`.subida-…`, `.zip-…`, `.actualizacion-…`) dentro
de `/data/uploads` (también con S3: de ahí se sube al bucket). Si el contenedor se para a mitad de una subida, el temporal se queda; el
backend borra al arrancar los que tienen más de una hora. Avisa en el log, sin borrarlos, si hay
ficheros que no son el original de ningún documento o documentos cuyo original falta.

```bash
docker compose exec backend python -m app.storage check         # lo lista
docker compose exec backend python -m app.storage check --fix   # borra temporales y huérfanos
```

Lo mismo se puede hacer desde *Administración → Estado → Revisar los originales* (y borrar los
ficheros abandonados, tras confirmarlo).

Con S3, revisa además los objetos del bucket bajo `CHATBOT_S3_PREFIX` (y falla si no lo
alcanza). Solo cuenta lo que tiene más de una hora, para no tocar subidas en curso. Los documentos sin
original no se pueden reindexar: vuelve a subirlos o bórralos desde *Documentos*. Código de
salida: 0 en orden, 1 por error y 2 si queda algo por resolver.

### Diagnóstico del índice y de la recuperación

`app.diagnose` solo lee: no modifica la base de datos ni el índice.

```bash
# ¿Están completos los fragmentos de un documento y coinciden sus vectores con los que
# calcula ahora el servicio de embeddings? (id o parte del nombre del fichero)
docker compose exec backend python -m app.diagnose index manual-empleado --batch-check -v

# Todos los documentos indexados (limitando los fragmentos que se vuelven a calcular)
docker compose exec backend python -m app.diagnose index --all --max-chunks 50

# Qué fragmentos se recuperan para una pregunta y cuáles usaría el chat
docker compose exec backend python -m app.diagnose query "¿cómo se solicitan las vacaciones?"

# En qué puesto quedan los fragmentos del documento que debería responder
docker compose exec backend python -m app.diagnose query "¿cómo se solicitan las vacaciones?" \
  --document manual-empleado

# Qué recuperaría el chat si la búsqueda se limita a un documento (se puede repetir)
docker compose exec backend python -m app.diagnose query "resúmeme el procedimiento" \
  --scope manual-empleado

# ¿Recorta el servidor de embeddings los fragmentos largos?
docker compose exec backend python -m app.diagnose index manual-empleado --truncation-check --max-chunks 10

# Con varios chatbots, los de uno (`index` los revisa todos; `query` usa el predeterminado)
docker compose exec backend python -m app.diagnose query "¿cuántos días hay?" --chatbot rrhh

# ¿Es fiable la estimación del tamaño del prompt con cada modelo? (últimos 30 días)
docker compose exec backend python -m app.diagnose tokens
```

`index` compara, por documento:

- los fragmentos que indica la base de datos, los que hay en el índice y los que se generan
  ahora a partir del fichero original;
- cada vector guardado con el que devuelve ahora el servicio de embeddings, enviando los
  fragmentos de uno en uno (similitud mínima esperada: 0,99);
- con `--batch-check`, los vectores calculados en lotes (tamaño de lote de la configuración de
  embeddings) con los calculados de uno en uno. Si difieren, el servidor de embeddings no es
  fiable con lotes: baja el tamaño de lote y pulsa *Reindexar todo*.

- con `--truncation-check`, si el servidor de embeddings ignora el final de los fragmentos:
  añade un texto de control al final de cada uno y comprueba si el vector cambia. Si no
  cambia, el servidor recorta los textos (contexto del modelo demasiado corto) y el script
  estima a partir de cuántos caracteres. En ese caso, baja el tamaño de fragmento por
  debajo de ese límite o amplía el contexto del modelo en el servidor, y reindexa.

También señala los vectores nulos, los textos distintos con el mismo vector, los fragmentos
con aspecto de índice (tabla de contenidos) y los documentos indexados con otra limpieza del
texto. Aplica la misma limpieza y el mismo título y sección que la indexación, así que los
vectores deben coincidir. Termina con código 2 si encuentra anomalías.

`query` busca la pregunta sin reformularla (el chat reescribe las preguntas de seguimiento) y
marca con ✓ los fragmentos que llegarían al modelo según el top-k, la puntuación mínima y el
máximo de contexto de la configuración de recuperación, y con el peso de los fragmentos de
índice aplicado. Con `--document` (se puede repetir)
clasifica todo el índice y muestra en qué puesto quedan los fragmentos de ese documento, con
la diferencia de score respecto al último fragmento que llega al modelo. Con `--scope` (se
puede repetir) busca solo en esos documentos, como el chat cuando se limita la búsqueda.
