# Chatbot RAG

Chat conectado a un modelo de IA compatible con la API de OpenAI, con RAG sobre documentos
(PDF, Markdown, HTML, Word, PowerPoint, Excel, OpenDocument y, con OCR, PDF escaneados e
imágenes) y referencias a los ficheros de origen. Incluye una zona de
administración para definir el prompt de sistema, el mensaje inicial del chat y gestionar los
documentos.

Desarrollado utilizando Vibe Coding con Claude Code.

## Estructura

```
.github/workflows/   CI de GitHub Actions (backend, frontend, E2E y Docker)
backend/
  app/api/           Endpoints (chat, conversaciones, documentos, administración)
  app/services/      Lógica: chat, RAG, embeddings, índice vectorial, ingesta…
  app/db/            Modelos SQLAlchemy y sesión
  alembic/           Migraciones de la base de datos
  tests/             Tests de pytest
frontend/
  src/               SPA React + TypeScript (Vite, Tailwind)
  widget/            Widget para incluir el chat en otras webs (TypeScript, sin frameworks)
  e2e/               Tests de interfaz con Playwright
  docker/            Configuración de nginx para la imagen
docs/                Guía de despliegue
scripts/             Pruebas de humo del despliegue con Docker
docker-compose.yml   Despliegue con Docker (y docker-compose.escalado.yml: Qdrant, Redis y workers;
                     docker-compose.https.yml: HTTPS con Caddy;
                     docker-compose.postgres.yml: base de datos PostgreSQL;
                     docker-compose.s3.yml: originales en RustFS)
deploy/caddy/        Configuración de Caddy (proxy HTTPS)
data/                Datos locales: BD, índice y ficheros subidos (no versionado)
```

## Requisitos

- [uv](https://docs.astral.sh/uv/) (gestiona Python 3.12 automáticamente)
- Node.js LTS (≥ 20.19)

## Despliegue con Docker

```bash
cp .env.example .env      # configura el servidor de IA y la contraseña de administración
docker compose up -d --build
```

La aplicación queda en http://localhost:8080. Para servirla por HTTPS (certificado autofirmado o
de la organización), añade `docker-compose.https.yml`, que incluye Caddy como proxy. La base de
datos es SQLite por defecto; para usar PostgreSQL, en un contenedor (`docker-compose.postgres.yml`)
o en un servidor de la organización, se configuran `CHATBOT_DATABASE_URL` y
`CHATBOT_DATABASE_PASSWORD`. La
[guía de despliegue](docs/despliegue.md) explica la configuración, HTTPS, PostgreSQL, actualizaciones, logs
y copias de seguridad (`docker compose exec backend python -m app.backup create`).

## Puesta en marcha en local

```bash
# Backend (puerto 8000)
cd backend
cp ../.env.example .env
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --reload

# Frontend (puerto 5173, redirige /api al backend)
cd frontend
npm install
npm run dev
```

Abre http://localhost:5173.

Configura en `backend/.env` la URL y el modelo del servidor de IA (`CHATBOT_LLM_*`). Para
probar la interfaz sin servidor de IA, usa `CHATBOT_LLM_PROVIDER=fake`.

### Configuración

La configuración de funcionamiento (modelo de lenguaje, embeddings, troceado, recuperación,
conversación, límites de peticiones y certificados) se guarda en la base de datos y se edita en
*Administración → Configuración*, sin reiniciar. Cada grupo se guarda por separado; los del
modelo de lenguaje y los embeddings tienen **Probar conexión** (prueba los valores del
formulario sin guardarlos), y si un cambio obliga a reindexar se ofrece hacerlo en el momento. Las variables `CHATBOT_*` correspondientes solo se usan en el
**primer arranque**, para rellenarla; después se ignoran (el log avisa si alguna no coincide).
Las claves de API se guardan cifradas con `CHATBOT_SESSION_SECRET`. En `.env` queda lo
necesario para arrancar o que depende del despliegue: datos, sesión, cuenta local de
administración (acceso de rescate), índice y cola. `python -m app.config show` muestra la configuración vigente
y `python -m app.config reset [--group …]` la vuelve a copiar de `.env`. Detalles en la
[guía de despliegue](docs/despliegue.md#configuración-de-la-aplicación).

La administración (http://localhost:5173/admin) se habilita definiendo
`CHATBOT_ADMIN_PASSWORD` (y, recomendado, `CHATBOT_SESSION_SECRET`, de al menos 16 caracteres;
en producción es obligatorio y no se admite la contraseña de ejemplo). Desde ella se edita el
prompt de sistema, que se guarda con histórico de versiones y se aplica a los mensajes nuevos,
se configura el inicio del chat y se gestionan los documentos del RAG (ver
[Formatos de documento](#formatos-de-documento)).

### Usuarios

Por defecto el chat es anónimo, con un historial compartido; la administración puede activar
sesiones privadas y temporales (*Mensaje inicial → Acceso al chat*) para que cada visitante solo
vea sus conversaciones. Con acceso por LDAP (*Administración → Configuración → Usuarios*;
valores iniciales en `CHATBOT_AUTH_MODE` y `CHATBOT_LDAP_*`) cada usuario inicia sesión con su
cuenta del directorio (OpenLDAP o Active Directory) y solo ve sus conversaciones; los miembros
del grupo de administración LDAP administran la aplicación y los del grupo de auditores
(opcional; sin él, los administradores) acceden a la auditoría. Con LDAP, la administración puede
permitir además el acceso anónimo (*Mensaje inicial → Acceso al chat*, en cada chatbot): cada acceso anónimo
solo ve sus conversaciones durante esa sesión, y se conservan para auditoría. Configuración y
ejemplos en la [guía de despliegue](docs/despliegue.md#usuarios-con-ldap).

### Varios chatbots

En *Administración → Chatbots* se pueden crear varios chatbots en la misma aplicación. Cada uno
tiene su título y descripción, prompt, documentos y categorías, mensaje inicial y preguntas
sugeridas, acceso anónimo, widget y, opcionalmente, un grupo de LDAP. El modelo, los embeddings,
la indexación, los límites y la apariencia son comunes.

La recuperación y la temperatura también son comunes, pero cada chatbot puede tener **ajustes
propios** (*Chatbots → Editar*): fragmentos por pregunta, puntuación mínima, fragmentos
vecinos, documento completo, detección de documentos y categorías nombrados y temperatura. Los
que se dejan vacíos usan los de *Configuración* (aparecen de ejemplo); también los usan
`app.diagnose query --chatbot` y el widget. Los de la indexación (troceado, embeddings,
preprocesado) no se pueden cambiar por chatbot: los documentos de todos se indexan igual.

Si se puede usar más de uno, al entrar se elige y se puede **cambiar de chatbot** en cualquier
momento; cada uno tiene su historial. Con uno solo se entra directamente. Un documento pertenece
a un solo chatbot: si hace falta en varios, se sube en cada uno. Quién puede usar cada uno, en la
[guía de despliegue](docs/despliegue.md#varios-chatbots).

### Widget para otras webs

El chat se puede incluir en otras webs de la organización con una línea, que da
*Administración → Widget*:

```html
<script src="https://chatbot.organizacion.es/widget/chatbot.js" async></script>
```

Aparece un botón flotante (con un icono configurable) que abre un panel de chat **sin historial
de conversaciones**: el mensaje inicial, las preguntas sugeridas, la respuesta con sus fuentes y
«Nueva conversación». La conversación sigue al navegar por la web y se pierde al cerrar la
pestaña. Toma los colores y la letra de la apariencia y no se ve afectado por los estilos de la
web (Shadow DOM). Es un script independiente, sin la interfaz del chat (unos 8 KB comprimido).

Cada visitante usa una sesión anónima propia, así que el widget solo funciona si se permite el
**acceso anónimo** (con LDAP) o están activadas las **sesiones privadas** (sin LDAP), en
*Mensaje inicial → Acceso al chat*. Además hay que activarlo e indicar los **orígenes
permitidos** (las webs que pueden usarlo, p. ej. `https://www.organizacion.es`): en cualquier
otra no se muestra. La página indica si funciona y, si no, por qué, y tiene una vista previa.
Sus preguntas aparecen en el cuadro de mando y la auditoría como acceso «widget». Requisitos de
la web anfitriona (CSP, HTTPS) en la [guía de despliegue](docs/despliegue.md#widget-para-otras-webs).

### Mensaje inicial y preguntas sugeridas

En *Administración → Mensaje inicial* se puede definir:

- Un **mensaje inicial** (admite Markdown) que aparece como primer mensaje del asistente en cada
  conversación. Es solo de presentación: no se guarda en la conversación ni se envía al modelo.
  Si se deja vacío, el chat muestra la portada habitual.
- Hasta **5 preguntas sugeridas**, que aparecen sobre el campo de texto al empezar una
  conversación. Al pulsar una, su texto sustituye al que hubiera en el campo y se puede editar
  antes de enviarlo.

### Formatos de documento

| Formato | Extensiones | Se cita por |
|---|---|---|
| PDF | `.pdf` | página (el enlace abre el PDF en ella) |
| Markdown | `.md`, `.markdown` | apartado (ruta de encabezados) |
| HTML | `.html`, `.htm` | apartado |
| Word / texto de OpenDocument | `.docx`, `.odt` | apartado (estilos de encabezado) |
| PowerPoint / presentación de OpenDocument | `.pptx`, `.odp` | diapositiva (con sus notas; las ocultas no se indexan) |
| Excel / hoja de cálculo de OpenDocument | `.xlsx`, `.ods` | hoja (las ocultas no se indexan) |
| Imagen (con el OCR activado) | `.png`, `.jpg`, `.jpeg`, `.tif`, `.tiff`, `.webp` | página, si tiene varias (TIFF) |

En las hojas de cálculo, la primera fila con datos se toma como cabecera y cada fila se indexa
como «Cabecera: valor; …», para que se entienda sin el resto de la tabla. Los formatos
antiguos (`.doc`, `.xls`, `.ppt`) y los documentos protegidos con contraseña no se admiten:
hay que guardarlos como `.docx`, `.xlsx` o `.pptx` sin contraseña. Los originales de Office y
OpenDocument se descargan al abrir la referencia (el navegador no los muestra).

**OCR.** Las páginas escaneadas de los PDF (sin texto, o con muy poco, como el sello de firma)
y las imágenes no tienen texto que indexar. Con el **OCR** activado (*Configuración → OCR*,
desactivado por defecto) las transcribe un **modelo con visión**: el del chat, si la tiene, u
otro compatible con la API de OpenAI (p. ej. un vLLM). Lo reconocido se indexa como el resto
(las citas indican la página) y se guarda, así que reindexar no vuelve a llamar al modelo.
*Documentos* indica en cuántas páginas se ha reconocido el texto. Sin OCR, las imágenes no se
pueden subir. Detalles, coste y qué hacer al activarlo: [OCR de los PDF
escaneados](docs/despliegue.md#ocr-de-los-pdf-escaneados).

También se puede subir un **ZIP** con varios documentos: cada fichero admitido se da de alta
por separado (con la categoría y la opción de título elegidas para la subida) y se muestra el
resultado de cada uno. Se omiten los directorios y los ficheros de sistema (`__MACOSX`,
`.DS_Store`, `Thumbs.db`, ocultos); no se admiten ZIP dentro de otro ZIP ni ficheros cifrados.
El tamaño máximo de subida se aplica a cada fichero del ZIP (se comprueba al descomprimirlo, así
que un ZIP malicioso no llena el disco); el ZIP en sí no tiene límite propio, salvo el del proxy
(`CHATBOT_MAX_BODY_SIZE`, ver la [guía de despliegue](docs/despliegue.md)). Los nombres con
acentos de los ZIP creados en Windows se leen bien aunque no estén en UTF-8.

Con **«En los ZIP, categoría según las carpetas»** (marcada por defecto), cada fichero va a la
categoría de sus carpetas, de la más cercana a la raíz a la más profunda y unidas por « - »:
`Normativa/Becas/bases.pdf` va a «Normativa - Becas». Si no existe una categoría con ese nombre
o con ese alias (sin distinguir mayúsculas ni acentos), se crea. Los ficheros sueltos en la raíz
van a la categoría elegida para la subida. Si todo el ZIP está dentro de una única carpeta (lo
habitual al comprimir una carpeta), esa carpeta no cuenta y el resultado lo avisa. Un duplicado
se queda en su categoría, y no quedan categorías vacías creadas para ficheros que no se han
subido.

### Documentos web

En *Administración → Documentos* se pueden añadir documentos por su **dirección web** (varias,
una por línea). El servidor los descarga: de las **páginas HTML** se guarda solo el contenido
principal, sin menús, cabeceras, pies ni avisos de cookies (con
[trafilatura](https://trafilatura.readthedocs.io/)), en Markdown y con sus apartados; los PDF,
Markdown y documentos de Office se guardan tal cual. El título de una página es el de sus
metadatos (`og:title`…), o su `<title>` (sin el nombre del sitio si la página lo declara en
`og:site_name` o `application-name`), o su único `<h1>`; el de los demás, el de sus metadatos. Las **referencias del chat enlazan a la dirección
original** (los PDF, a la página citada). Reindexar no vuelve a descargar.

Para darle **otro título**, escríbelo en la misma línea, tras la dirección y un espacio (o un
tabulador, para pegar dos columnas de una hoja de cálculo):

```
https://intranet.ejemplo.org/normativa.pdf Normativa interna de gastos
https://intranet.ejemplo.org/vacaciones
```

Ese título tiene prioridad sobre el del documento y sobre *Usar el nombre del fichero como
título*, y se conserva en las actualizaciones periódicas. Una dirección ya añadida no cambia de
título (se puede cambiar pulsando en él).

Por seguridad, solo se admiten direcciones `http` y `https` sin usuario ni contraseña (no hay
acceso con autenticación), la descarga tiene un tiempo y un tamaño máximos y se comprueba el
destino de cada redirección. En *Configuración → Documentos web* se fija el tiempo máximo y,
opcionalmente, los **dominios permitidos** (cada uno con sus subdominios). Ten en cuenta que el
servidor descarga desde su propia red: puede acceder a páginas internas que el administrador no
vea desde fuera.

Si las páginas, el modelo de lenguaje o los embeddings están en servidores con certificados de
una **CA propia**, su certificado se añade en *Configuración → Acceso y seguridad → Conexiones
salientes* (instalarlo en el contenedor no sirve). En el mismo grupo se elige el **proxy de
salida**: el del entorno del servidor (`HTTPS_PROXY`, por defecto), uno propio con sus
excepciones, o ninguno, y **Probar una dirección** dice si la conexión pasa por él. La **comprobación X.509 estricta** está activada por defecto y se puede
desactivar si los certificados de la organización no la superan (p. ej. les falta el *Authority
Key Identifier*); la CA, la caducidad y el nombre se siguen comprobando. Ver la
[guía de despliegue](docs/despliegue.md#certificados-de-una-ca-propia).

Los documentos web se **actualizan solos**: la API comprueba cada pocos minutos cuáles llevan más
de la frecuencia configurada sin comprobarse (24 horas por defecto) y encola su comprobación, que
hace quien atienda la cola (la propia API o los workers). Se pide la página con las cabeceras
condicionales (`If-None-Match`, `If-Modified-Since`); si ha cambiado su contenido principal (un
cambio en el menú o el pie no cuenta), se sustituye y se reindexa, conservando el documento (las
referencias y las búsquedas limitadas a él siguen valiendo) y su título. Si la página **no se
encuentra** (404 o 410) en varias comprobaciones seguidas (3 por defecto), el documento se borra;
los fallos de red o del servidor solo se anotan. La lista de documentos muestra la última
comprobación, el último cambio y el último error, y **Comprobar ahora** comprueba uno al momento.
La frecuencia y el número de comprobaciones están en *Configuración → Documentos web*.

### Orígenes sincronizados

En *Documentos → Orígenes sincronizados* se dan de alta carpetas cuyos documentos se añaden y se
revisan solos:

- **Carpeta compartida (SMB)** de Windows o Samba (`\\servidor\recurso\carpeta`), con usuario
  y contraseña (NTLM; `DOMINIO\usuario`) o como invitado. La contraseña se guarda cifrada.
- **WebDAV**: una carpeta de Nextcloud, ownCloud, SharePoint local (de servidor) u otro servidor
  WebDAV, por su dirección (`https://nube/remote.php/dav/files/usuario/Normativa`). La
  autenticación (Basic, Digest o NTLM) se elige según lo que pida el servidor. SharePoint Online
  no está incluido (#181).
- **Carpeta del servidor**: un recurso montado en el contenedor, dentro de la carpeta habilitada
  con `CHATBOT_SOURCES_LOCAL_ROOT` (ver la [guía de despliegue](docs/despliegue.md#orígenes-sincronizados)).

Cada revisión lista los ficheros y los compara con los documentos del origen. Los nuevos se dan de
alta. Los que cambian (otro tamaño o fecha, u otro ETag en WebDAV, y otro contenido) se sustituyen y se reindexan. Un
fichero movido de carpeta sigue siendo el mismo documento, con la categoría nueva. Los que ya no
están se borran tras faltar en tantas revisiones seguidas como el límite de los documentos web; si
el listado falla o sale vacío, no se borra nada. La categoría sale de las carpetas, como en los
ZIP («Normativa - Becas»), o es una fija o ninguna. **Probar conexión** muestra los primeros
ficheros antes de guardar, y **Revisar ahora** lanza una revisión al momento; si no, se revisa
cada las horas indicadas. Cada origen admite hasta 5000 ficheros de los tipos admitidos.

### Título y categorías de los documentos

Cada documento tiene un **título**, que es lo que muestran las referencias del chat y el
selector de documentos. Al subirlo se toma de sus metadatos (el título del PDF, el de la página
HTML o el primer encabezado o el `title` del front matter del Markdown), descartando los que no
son un título real («Documento1», «Microsoft Word - informe.docx»…); si no tiene uno válido, o
se marca **Usar el nombre del fichero como título**, es el nombre del fichero. Los documentos
anteriores a esta versión tienen como título su nombre de fichero. El título se puede cambiar en
*Administración → Documentos*, pulsando en él (Intro guarda, Escape cancela) o con **Editar**,
y las referencias, también las de respuestas ya dadas, muestran siempre el vigente. El fichero
original se descarga con **Descargar**.

Las **categorías** (un solo nivel y opcionales) agrupan los documentos: se crean en la misma
página, se eligen al subir (todos los ficheros de la subida van a ella) o al editar el documento,
y la lista se puede filtrar por categoría.

Con las casillas de la lista se seleccionan varios documentos (o todos los que muestra el
filtro) para **cambiar su categoría**, **reindexarlos** o **eliminarlos** de una vez. Los que ya
se están indexando no se vuelven a reindexar.

El título, el nombre del fichero (si es distinto) y la categoría se añaden al texto con el que se
calcula el vector de cada fragmento (si está activado *Añadir el título, el fichero, la categoría y la
sección del documento a cada fragmento* en la
configuración de indexación). Por eso, al cambiar el título o la categoría de un documento, o
renombrar o eliminar su categoría, queda **desactualizado**: se marca en la lista y se reindexa
con **Reindexar desactualizados**.

Si **falla la reindexación** de un documento ya indexado (p. ej. no responde el servicio de
embeddings), se sigue buscando en su versión anterior: la lista muestra el error y el documento
queda desactualizado. Solo sale del índice si ya no se puede leer el original (o si se había
vaciado con **Reindexar todo**).

### Embeddings

Los documentos se trocean y se indexan en ChromaDB (`data/chroma`) con el modelo de embeddings
configurado (valores iniciales en `CHATBOT_EMBEDDING_*`):

- `openai` (por defecto): usa el endpoint `/v1/embeddings` del proxy LiteLLM (misma URL que el
  chat salvo que se indique otra). El modelo debe coincidir con el `model_name` configurado en
  LiteLLM.
- `local`: calcula los embeddings en el propio servidor con sentence-transformers
  (`uv sync --extra local-embeddings`; descarga el modelo la primera vez).
- `fake`: simulado, sin red (tests y demos).

Si se cambia de modelo, pulsa **Reindexar todo** en *Administración → Documentos* (vacía el
índice y vuelve a indexar todos los documentos; mientras tanto, el chat responde sin ellos).

Para volúmenes grandes, el índice puede estar en **Qdrant** y la indexación repartirse entre
**workers** con una cola en **Redis** (`docker-compose.escalado.yml`, ver la
[guía de despliegue](docs/despliegue.md#escalado-qdrant-y-workers)). Los originales de los
documentos pueden guardarse en un almacenamiento compatible con S3, como RustFS
(`docker-compose.s3.yml`, ver [Originales en S3](docs/despliegue.md#originales-en-s3)).

### Respuestas con referencias

En cada pregunta se recuperan los fragmentos más parecidos (top-k) por encima de la puntuación
mínima, se añaden numerados al prompt de sistema y se pide al modelo que cite
con `[n]`. Bajo la respuesta se muestran las fuentes citadas (fichero y página o sección) con
enlace al original; los PDF se abren en la página citada y en las presentaciones se indica la
diapositiva. Si el modelo no cita, se muestran
como «Fuentes consultadas».

Las preguntas de seguimiento («¿y con cuánta antelación?») se reformulan con el historial antes
de buscar (se puede desactivar en la configuración de recuperación); la respuesta se genera con la pregunta original.

La búsqueda se puede **limitar a uno o varios documentos** (hasta 5) con el botón **«Buscar en»**
que hay sobre el campo de texto del chat, que permite filtrar la lista de documentos por nombre:
la limitación se guarda en la conversación y se aplica a sus preguntas siguientes hasta que se
quita. Bajo cada respuesta limitada se indica en qué documentos se buscó. Entonces solo se
busca en esos documentos (comparando con todos sus fragmentos) y en lugar de la puntuación
mínima general se usa la de la búsqueda limitada (*Recuperación*, 0 por defecto: basta con el
top-k), porque quien pregunta ya ha indicado dónde está la respuesta.

También se puede limitar a **categorías enteras** («Recursos humanos»), sin límite de
documentos, solas o junto con documentos sueltos: se busca en la unión de ambos. Se guarda la
categoría, no sus documentos, así que cada pregunta usa los que tenga en ese momento. Con más
de 5 documentos se vuelve a usar la puntuación mínima general. La nota de cada respuesta y la
auditoría indican las categorías.

Si la pregunta **nombra un documento**, por su código («¿qué dice el NOR-013?», también «nor
13») o por su título completo («la normativa de control de acceso lógico en DTIC»), la búsqueda
se limita a él solo para esa pregunta y sus preguntas de seguimiento (se reconoce también en la
pregunta reformulada). Si se nombran más de 5 documentos, no se limita. Se puede desactivar en
la configuración de recuperación.

Opcionalmente (*Recuperación → Buscar solo en las categorías que nombre la pregunta*,
desactivado por defecto), también se reconocen las **categorías nombradas**: «¿qué dice la
normativa de Recursos humanos sobre las vacaciones?» busca solo en los documentos de esa
categoría, igual que si se hubiera elegido en «Buscar en». Cada categoría puede tener **otros
nombres** («RRHH», «RR. HH.»), que se editan en *Administración → Documentos → Categorías*. Los
nombres de una sola palabra («Calidad») o genéricos («General») solo se reconocen tras
«categoría», «área de», «normativa de», «documentos de»…, para no confundirlos con palabras
corrientes. Si la pregunta nombra categorías y documentos, se busca en todos ellos; lo elegido
en el chat tiene prioridad.

Opcionalmente, a cada fragmento recuperado se le pueden añadir los **fragmentos vecinos** del
mismo documento (hasta 3 antes y después, dentro del máximo de contexto), unidos en un pasaje
sin repetir el solapamiento: útil cuando la respuesta queda partida entre fragmentos.

Si la búsqueda se limita a **un solo documento** y este cabe en el límite configurado, se envía
**completo** al modelo, dividido en partes citables por página o apartado («resúmeme el
NOR-013»). Está desactivado por defecto: el límite debe caber en la ventana de contexto del
modelo de chat.

Si la pregunta cita un **apartado** («¿qué dice el apartado 4.2 del NOR-013?», «el capítulo V»,
«la sección de altas de usuarios») y la búsqueda está limitada a unos documentos, se envía el
apartado completo, aunque ocupe varias páginas, además de los fragmentos más parecidos. En los
PDF, los apartados numerados se detectan al indexar, y las fuentes indican el apartado además
de la página. Ver la [guía de despliegue](docs/despliegue.md#apartados-citados-en-la-pregunta).

Si se indica la **ventana de contexto** del modelo (*Configuración → Modelo de lenguaje*), el
prompt se ajusta a ella antes de enviarlo, para que el servidor no lo recorte sin avisar: el
documento completo pasa a fragmentos y se quitan el historial antiguo y los fragmentos menos
parecidos. Los ajustes quedan en el log, la auditoría y el cuadro de mando. Ver la
[guía de despliegue](docs/despliegue.md#ventana-de-contexto-del-modelo).

Antes de indexar se limpia el texto: se quitan de los PDF los encabezados y pies que se repiten
en todas las páginas (sellos de firma electrónica, «Página 3 de 27»…), se quitan los puntos de
relleno de los índices y cada fragmento se busca con el título del documento y su sección
delante. Los fragmentos que parecen el índice del documento pesan menos en la búsqueda.
Opcionalmente (*Indexación → Resumir cada documento con el modelo de lenguaje*, desactivado
por defecto), se añade también un resumen de una o dos frases que el modelo genera para cada
documento al indexarlo (una llamada por documento; se reutiliza al reindexar sin cambios). Ver
[limpieza del texto](docs/despliegue.md#limpieza-del-texto-antes-de-indexar).

### Calibrar la búsqueda con un conjunto de evaluación

El umbral de similitud, el top-k y el tamaño de fragmento adecuados dependen del modelo de
embeddings y de los documentos. El script de evaluación los mide con preguntas reales:

```bash
cd backend
# Con los documentos de una carpeta…
uv run python -m app.evaluation --dataset eval/ejemplo/preguntas.json \
    --documents eval/ejemplo/documentos \
    --chunk-sizes 1000,2000,3000 --overlaps 200,400 --top-k 3,5,8
# …o con los documentos ya subidos a la aplicación (omitir --documents)
uv run python -m app.evaluation --dataset mis-preguntas.json --output informe.json
```

Usa los modelos configurados en `.env` (p. ej. el de embeddings de LiteLLM). El conjunto es un
JSON con preguntas y la fuente esperada (`fichero` y, opcionalmente, `pagina` o `seccion`);
las preguntas con `"esperado": []` no deberían recuperar nada, y las que tienen `historial`
prueban la reformulación con `--condensar`. Ver [`backend/eval/ejemplo`](backend/eval/ejemplo).
Los vectores se calculan igual que en la aplicación, con el título, el nombre del fichero y la
categoría de cada documento: con los documentos subidos, los suyos; con `--documents`, el
título de los metadatos de cada fichero (o su nombre) y sin categoría.

Para no escribirlo desde cero, `app.eval_export` genera un **borrador con las preguntas que se
han hecho en el chat** (las respondidas, sin repetidas ni las muy cortas, las más recientes
primero):

```bash
docker compose exec backend python -m app.eval_export --output /data/eval-preguntas.json
# Opciones: --chatbot <identificador>, --dias 90, --maximo 50
```

Como fuentes esperadas propone las que **citó** el asistente (fichero y página); si no citó
ninguna, las que consultó, y si no encontró nada, ninguna. Cada pregunta lleva una `nota` con
el principio de la respuesta y lo que conviene revisar (`app.evaluation` la ignora). **Hay que
revisarlo antes de usarlo:** si una respuesta era incorrecta, su fuente esperada también lo es,
y la evaluación daría por buena la búsqueda que falló. No se exporta quién preguntó, pero las
preguntas pueden tener datos personales: deja el fichero en el servidor y bórralo al terminar.

El informe muestra, por configuración, el acierto@k, MRR, recall, precisión y falsos positivos,
y recomienda el tamaño de fragmento, el solapamiento, el top-k y la puntuación mínima.
Tras cambiar el troceado hay que reindexar los documentos.

La evaluación aplica la misma limpieza del texto y el mismo peso de los fragmentos de índice que
la configuración; con `--sin-preprocesado` se evalúa sin ellos, para comparar el antes y el
después.

Mientras trabaja muestra el avance documento a documento (con una estimación del tiempo que
queda) en la salida de errores, así que `> informe.md` guarda solo el informe; `--sin-progreso`
lo oculta. Con muchos documentos y embeddings locales en CPU, cada tamaño de fragmento puede
tardar bastante, porque se vuelven a calcular los embeddings de todo el corpus.

### Cuadro de mando

*Administración → Cuadro de mando* (la página de entrada de la administración) muestra, para
un rango de fechas: sesiones (solo las que preguntan), usuarios, preguntas, tiempo medio y
mediano de respuesta, porcentaje de preguntas respondidas sin decir que no se tiene la
información, una gráfica diaria con su tabla equivalente y la tabla de preguntas y respuestas
con su hora y tiempo, descargable en CSV y Excel. Si en el rango hay preguntas en las que no
se pudo consultar la documentación (servicio de embeddings o índice caídos), lo avisa encima
de las cifras; la tabla diaria y las descargas las indican. No muestra quién preguntó. Las preguntas se
guardan en un registro propio que no se pierde al borrar conversaciones. Las frases que
indican «sin información» se configuran en la misma página.

### Estado de la instalación

*Administración → Estado* reúne lo que hace falta para saber si la instalación funciona:

- **Servicios**: base de datos, índice de los documentos y embeddings (como `/health`).
  **Probar todo** envía además una pregunta de prueba al modelo y, si están activados, prueba el
  OCR y el directorio LDAP (las mismas pruebas que *Configuración*).
- **Indexación**: documentos pendientes, indexándose, con error y desactualizados, de todos los
  chatbots.
- **Almacenamiento**: dónde se guardan los originales (en el servidor o en S3) y el espacio
  libre de la carpeta de datos, con un aviso si queda menos del 10 %, y si el tamaño máximo de
  un fichero supera el límite del proxy (`CHATBOT_MAX_BODY_SIZE`). **Revisar los
  originales** busca subidas que no terminaron, ficheros sin documento y documentos sin su
  original (como `python -m app.storage check`) y permite borrar los abandonados.
- **Versión** de la aplicación y si la base de datos tiene aplicada la última migración.

En *Configuración*, además de «Probar conexión» (modelo, embeddings, OCR y directorio),
*Auditoría* tiene **Enviar correo de prueba** y *Documentos web* **Probar una dirección**
(descarga una dirección y dice qué se daría de alta), los dos con los valores del formulario
antes de guardarlos.

### Auditoría

*Administración → Auditoría* reúne los avisos del proceso de revisión (posible uso malicioso,
respuestas inapropiadas e información sensible, detectados por reglas y por un modelo
revisor, y muchas preguntas sin poder consultar la documentación), las últimas revisiones y el registro completo de preguntas y respuestas con su
usuario, IP y detalles, filtrable y descargable en CSV y Excel. Cada aviso se marca como
revisado o descartado con una nota. La revisión se programa en *Configuración → Auditoría*
(cada hora o a diario), se lanza a mano desde la pantalla o con `python -m app.audit run`, y
puede avisar por correo. Con LDAP, la auditoría puede reservarse a un grupo de auditores. Más
detalles en la [guía de despliegue](docs/despliegue.md#auditoría).

### Estilos y accesibilidad

La interfaz sigue el *Manual de estilos para aplicaciones internas* (WCAG 2.1 AA). Los colores
y tipos de letra son variables CSS (tokens) definidas en `frontend/src/index.css`, con los
nombres del manual (`--color-marca`, `--color-enlace`, `--color-texto-secundario`…); los
componentes no usan colores literales (lo comprueba `src/styles.test.ts`). Cada página tiene
enlace para saltar al contenido, un único `h1`, título de pestaña propio, pie con la versión y
foco visible; por debajo de 768 px la navegación se pliega tras el botón «Menú». Los E2E pasan
axe-core en las pantallas principales (a 1280 y 320 px) y fallan con incidencias graves o
críticas (`e2e/accessibility.spec.ts`).

En *Administración → Apariencia* se configuran el nombre de la aplicación y de la
organización, el logo (SVG, PNG o WebP), la cabecera (clara o del color de marca), los colores,
los tipos de letra (de una lista de fuentes instaladas en los equipos), el pie (unidad
responsable, declaración de accesibilidad y soporte) y los avisos de acceso y de IA. Los
contrastes se comprueban según WCAG 2.1 AA en directo; uno insuficiente no impide guardar, pero
se avisa. El servidor genera con esos valores la hoja `/api/v1/appearance.css`, que se carga
antes de pintar la página. El logo se guarda en la base de datos (entra en las copias de
seguridad).

## API

Documentación interactiva en http://localhost:8000/docs. Endpoints principales:

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/api/v1/health` | Estado de la API, la BD, el índice vectorial y el servicio de embeddings (estos dos, como mucho una vez por minuto); responde 200 también con `degraded` |
| GET | `/api/v1/chatbots` | Chatbots que puede usar quien pregunta (identificador, título y descripción) |
| GET/POST | `/api/v1/conversations` | Listar (`?chatbot=`) / crear (`chatbot`) conversaciones de un chatbot; sin indicarlo, del predeterminado |
| GET/PATCH/DELETE | `/api/v1/conversations/{id}` | Ver con su chatbot / renombrar o limitar la búsqueda a unos documentos (`document_ids`) o categorías (`category_ids`) / eliminar |
| GET | `/api/v1/conversations/{id}/messages` | Mensajes de una conversación |
| GET | `/api/v1/chat/config` | Mensaje inicial y preguntas sugeridas de un chatbot (`?chatbot=`) |
| POST | `/api/v1/chat` | Envía un mensaje a un chatbot (`chatbot`; sin indicarlo, el de la conversación o el predeterminado; con `document_ids` y `category_ids`, solo se busca en esos documentos y en los de esas categorías); respuesta en streaming SSE (`conversation`, `scope`, `retrieval_failed`, `token`, `sources`, `done`, `error`; `retrieval_failed` avisa de que no se pudo consultar la documentación) |
| GET/POST/DELETE | `/api/v1/auth/session` | Sesión del usuario del chat (modo LDAP) |
| POST | `/api/v1/auth/anonymous` | Nueva sesión anónima: acceso anónimo con LDAP o sesión privada sin él (si la administración lo permite) |
| GET/POST/DELETE | `/api/v1/admin/session` | Estado / inicio / cierre de sesión de administración |
| GET/PUT | `/api/v1/admin/chat-config` | Mensaje inicial y preguntas sugeridas (admin) |
| GET | `/api/v1/appearance`, `/api/v1/appearance.css`, `/api/v1/appearance/logo` | Apariencia pública: textos, hoja de estilos y logo |
| GET | `/api/v1/admin/dashboard/summary?from&to` | Cuadro de mando: sesiones, usuarios, preguntas, tiempos y serie diaria (admin) |
| GET | `/api/v1/admin/dashboard/questions?from&to&page&size` | Preguntas y respuestas del rango, paginadas (admin) |
| GET | `/api/v1/admin/dashboard/questions.csv`, `.xlsx` | Exportación de las preguntas del rango (admin) |
| GET/PUT | `/api/v1/admin/dashboard/no-info-phrases` | Frases que indican «sin información»; al cambiarlas se reclasifica el registro (admin) |
| GET | `/api/v1/admin/audit/summary` | Avisos nuevos, revisión en curso y última revisión (auditor) |
| GET/POST | `/api/v1/admin/audit/runs` | Últimas revisiones / lanzar una revisión (409 si hay otra en curso) (auditor) |
| GET | `/api/v1/admin/audit/alerts?status&category&severity&page&size` | Avisos de la auditoría (auditor) |
| PATCH | `/api/v1/admin/audit/alerts/{id}` | Marcar un aviso como revisado, descartado o nuevo, con nota (auditor) |
| GET | `/api/v1/admin/audit/log?from&to&user&ip&page&size` | Registro completo de preguntas y respuestas (auditor) |
| GET | `/api/v1/admin/audit/log.csv`, `.xlsx` | Exportación del registro completo (auditor) |
| POST | `/api/v1/admin/audit/test-email` | Envía un correo de prueba con la configuración SMTP (auditor) |
| GET/PUT/DELETE | `/api/v1/admin/appearance` | Apariencia: consultar, guardar (con avisos de contraste) y restablecer (admin) |
| PUT/DELETE | `/api/v1/admin/appearance/logo` | Subir o quitar el logo (admin) |
| GET/PUT | `/api/v1/admin/access` | Acceso anónimo (con LDAP) o sesiones privadas (sin LDAP) (admin) |
| GET | `/api/v1/admin/config` | Configuración de la aplicación por grupos, sin secretos (admin) |
| PUT | `/api/v1/admin/config/{grupo}` | Cambia un grupo (`llm`, `embeddings`, `indexing`, `rag`, `chat`, `limits`, `users`, `audit`, `web`, `tls`); avisa si hay que reindexar (admin) |
| POST | `/api/v1/admin/config/{llm,embeddings}/test` | Prueba la conexión con los valores enviados, sin guardarlos (admin) |
| GET/POST | `/api/v1/admin/chatbots` | Chatbots, con sus documentos y conversaciones / crear uno (admin). Prompt, documentos, categorías, mensaje inicial, acceso y widget admiten `?chatbot=` (sin él, el predeterminado); el cuadro de mando y la auditoría también, como filtro (sin él, todos) |
| PATCH/DELETE | `/api/v1/admin/chatbots/{slug}` | Cambiar título, descripción, grupo o activarlo / eliminarlo si no tiene documentos ni conversaciones (admin) |
| GET/PUT | `/api/v1/admin/prompt` | Prompt de sistema vigente / guardar nueva versión (admin) |
| GET | `/api/v1/admin/prompt/versions` | Historial de versiones (admin) |
| POST | `/api/v1/admin/prompt/versions/{id}/restore` | Restaurar una versión (admin) |
| GET/POST | `/api/v1/admin/documents` | Listar / subir documentos (multipart, varios ficheros o ZIP; `category_id`, `use_filename` y `folder_categories` opcionales) (admin) |
| GET | `/api/v1/admin/documents/stats` | Nº de documentos, fragmentos, desactualizados y modelo de embeddings (admin) |
| POST | `/api/v1/admin/documents/reindex` | Reindexar todos los del chatbot (con `?all_chatbots=true`, los de todos) (admin) |
| POST | `/api/v1/admin/documents/reindex-outdated` | Reindexar los desactualizados (admin) |
| POST | `/api/v1/admin/documents/{id}/refresh` | Comprobar ahora si ha cambiado un documento web; devuelve el documento actualizado (404 si se borra por no encontrarse) (admin) |
| POST | `/api/v1/admin/documents/urls` | Descargar y dar de alta documentos por su dirección web (`urls`, hasta 50: cada una, la dirección o `{url, title}` con el título que tendrá el documento; `category_id` y `use_filename` opcionales, y un título indicado gana a `use_filename`); un resultado por dirección (admin) |
| GET/PATCH/DELETE | `/api/v1/admin/documents/{id}` | Detalle / cambiar título o categoría / eliminar (admin) |
| POST | `/api/v1/admin/documents/{id}/reindex` | Reindexar uno (admin) |
| GET | `/api/v1/admin/documents/{id}/file` | Descargar el original (admin) |
| GET/POST | `/api/v1/admin/categories` | Categorías con su nº de documentos / crear una (admin) |
| PATCH/DELETE | `/api/v1/admin/categories/{id}` | Renombrar / eliminar (sus documentos quedan sin categoría) (admin) |
| GET/POST | `/api/v1/admin/sources` | Orígenes sincronizados con su última revisión / crear uno (admin) |
| PATCH/DELETE | `/api/v1/admin/sources/{id}` | Cambiar / eliminar (`delete_documents=true` borra también sus documentos) (admin) |
| POST | `/api/v1/admin/sources/test` | Listar los primeros ficheros con los valores del formulario (admin) |
| POST | `/api/v1/admin/sources/{id}/sync` | Revisar ahora (202; 409 si ya hay una revisión en curso) (admin) |
| GET | `/api/v1/documents` | Documentos indexados de un chatbot (`?chatbot=`; id, título, fichero, tipo y categoría con su id), para limitar la búsqueda del chat |
| GET | `/api/v1/documents/{id}/file` | Ver el original desde una referencia del chat, si se tiene acceso a su chatbot (PDF en línea, Markdown como texto, HTML en sandbox; Office y OpenDocument se descargan) |
| GET | `/api/v1/widget/config` | Widget: textos, colores, icono, mensaje inicial y preguntas sugeridas (solo desde un origen permitido). Las rutas del widget admiten `?chatbot=` |
| POST | `/api/v1/widget/session` | Widget: token de una sesión anónima nueva, ligado al origen |
| POST | `/api/v1/widget/chat` | Widget: como `/chat` (SSE) con `Authorization: Bearer <token>`; las fuentes llevan `file_url` firmado |
| GET | `/api/v1/widget/icon`, `/api/v1/widget/documents/{id}/file?t=` | Widget: icono / original de una fuente con enlace firmado |
| GET/PUT | `/api/v1/admin/widget` | Widget: activar, orígenes permitidos, título, texto del botón y posición; indica si está disponible y por qué no (admin) |
| PUT/DELETE | `/api/v1/admin/widget/icon` | Subir o quitar el icono del widget (admin) |

## Calidad y tests

| | Backend (`backend/`) | Frontend (`frontend/`) |
|---|---|---|
| Formato | `uv run ruff format .` | `npm run format` |
| Lint | `uv run ruff check .` | `npm run lint` |
| Tipos | `uv run mypy app tests` | `npm run typecheck` |
| Tests unitarios | `uv run pytest` (cobertura ≥ 85 %) | `npm test` (cobertura ≥ 80 %) |
| Tests de interfaz | — | `npm run test:e2e` (Playwright) |
| Tests con PostgreSQL | `CHATBOT_TEST_DATABASE_URL=… uv run pytest --no-cov` (ver abajo) | |
| Despliegue | `scripts/docker-smoke.sh`, `ldap-smoke.sh`, `escalado-smoke.sh`, `https-smoke.sh` y `postgres-smoke.sh` (desde la raíz; requieren Docker) | |

Los tests E2E levantan automáticamente backend (puerto 8001, con modelo simulado) y frontend
(puerto 5174) con una carpeta de datos temporal. La primera vez instala el navegador con
`npx playwright install chromium`. Los tests que cambian la configuración global del chat se
ejecutan en un proyecto aparte, después del resto. Los del widget usan además una web
anfitriona de prueba en otro origen (puertos 5199 y 5198, `e2e/widget-host-server.mjs`). Si en un equipo lento fallan por tiempo de
espera al ejecutarse en paralelo, prueba con `npm run test:e2e -- --workers=1`.

Los tests del backend usan un SQLite temporal por test. Con `CHATBOT_TEST_DATABASE_URL` usan
en su lugar esa base de datos PostgreSQL, que **vacían antes de cada test** (usa una exclusiva
para los tests) y omiten los que dependen de SQLite:

```bash
docker run -d --name chatbot-pg-test -p 127.0.0.1:55432:5432 -e POSTGRES_USER=chatbot \
  -e POSTGRES_PASSWORD=chatbot -e POSTGRES_DB=chatbot_test postgres:18-alpine
CHATBOT_TEST_DATABASE_URL=postgresql+asyncpg://chatbot:chatbot@127.0.0.1:55432/chatbot_test \
  uv run pytest --no-cov
```

El CI de GitHub Actions ejecuta todo lo anterior en cada pull request.

El backend registra cada petición con un `X-Request-ID` (`CHATBOT_LOG_FORMAT=json` para logs
estructurados) y limita las peticiones por IP al chat y al inicio de sesión (configurable en la
administración).

> **Windows:** ejecuta Vitest desde una ruta con la letra de unidad en mayúscula
> (`F:\...`). Si el terminal se abre en `f:\...`, Vitest carga los módulos dos veces y
> falla con *"Vitest failed to find the current suite"*.
