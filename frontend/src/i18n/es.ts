import type { PromptTrim, SearchedIn } from '../api/audit'

// Textos de la interfaz centralizados para facilitar una futura traducción.
export const t = {
  appName: 'Chatbot RAG',
  a11y: {
    skipToContent: 'Saltar al contenido principal',
  },
  footer: {
    version: (version: string) => `versión ${version}`,
    accessibility: 'Declaración de accesibilidad',
    support: 'Soporte',
  },
  health: {
    checking: 'Comprobando conexión…',
    ok: 'Servicio disponible',
    degraded: 'Servicio degradado',
    // Fallan el índice o los embeddings, pero no la base de datos (#98).
    documentation: 'Documentación no disponible',
    offline: 'Sin conexión con el servidor',
  },
  nav: {
    admin: 'Administración',
    menu: 'Menú',
    backToChat: 'Volver al chat',
    chatbots: 'Chatbots',
    prompt: 'Prompt de sistema',
    documents: 'Documentos',
    chatStart: 'Mensaje inicial',
    appearance: 'Apariencia',
    dashboard: 'Cuadro de mando',
    audit: 'Auditoría',
    config: 'Configuración',
    widget: 'Widget',
    status: 'Estado',
    groups: {
      supervision: 'Supervisión',
      chatbot: 'Chatbot',
      application: 'Aplicación',
    },
    logout: 'Cerrar sesión',
    anonymousSession:
      'Acceso anónimo: al cerrar sesión no podrás volver a ver estas conversaciones.',
    privateSession: 'Sesión privada',
    privateSessionHint:
      'Solo tú ves estas conversaciones. Al terminar la sesión no podrás volver a verlas.',
    endPrivateSession: 'Terminar sesión',
    confirmEndPrivateSession:
      '¿Terminar la sesión privada? Empezarás una nueva y no podrás volver a ver estas conversaciones.',
    endPrivateSessionError: 'No se pudo terminar la sesión. Inténtalo de nuevo.',
  },
  privateSession: {
    starting: 'Preparando tu sesión privada…',
    error: 'No se pudo iniciar la sesión privada.',
    retry: 'Reintentar',
  },
  login: {
    title: 'Acceso de administración',
    username: 'Usuario',
    password: 'Contraseña',
    submit: 'Entrar',
    invalid: 'Usuario o contraseña incorrectos.',
    error: 'No se pudo iniciar sesión. Inténtalo de nuevo.',
    tooManyAttempts: 'Demasiados intentos. Espera un minuto antes de volver a intentarlo.',
    forbidden: 'Tu usuario no tiene permisos de administración.',
    unavailable: 'No se puede validar el usuario en este momento. Inténtalo más tarde.',
    adminLdapHint: 'Usa tu usuario corporativo (debe pertenecer al grupo de administración).',
    disabled:
      'La administración no está configurada. Define CHATBOT_ADMIN_PASSWORD en el servidor.',
  },
  userLogin: {
    title: 'Iniciar sesión',
    hint: 'Accede con tu usuario y contraseña corporativos.',
    anonymous: 'Acceder de forma anónima',
    anonymousHint: 'Sin cuenta: tus conversaciones solo estarán disponibles durante esta sesión.',
    anonymousError: 'No se pudo acceder de forma anónima. Inténtalo de nuevo.',
  },
  chooseChatbot: {
    title: 'Elige un chatbot',
    hint: 'Cada chatbot responde con sus propios documentos y tiene su historial.',
    change: 'Cambiar de chatbot',
    unavailableTitle: 'Chatbot no disponible',
    unavailable: 'Este chatbot no existe o no tienes acceso a él.',
    none: 'No hay ningún chatbot disponible para ti.',
  },
  chatbots: {
    title: 'Chatbots',
    description:
      'Cada chatbot tiene su prompt, documentos, categorías, mensaje inicial, acceso, widget e historial. El modelo, la indexación, los límites y la apariencia son comunes; la búsqueda y la temperatura, también, salvo los ajustes propios de cada chatbot.',
    loadError: 'No se pudieron cargar los chatbots.',
    select: 'Chatbot',
    selectAdministered: 'Chatbot que se administra',
    all: 'Todos',
    disabledOption: (title: string) => `${title} (desactivado)`,
    defaultBadge: 'Predeterminado',
    disabledBadge: 'Desactivado',
    anonymousBadge: 'Acceso anónimo',
    slug: 'Identificador',
    slugHint:
      'Se usa en las direcciones y en el widget, y no se puede cambiar: minúsculas sin acentos, números y guiones.',
    titleLabel: 'Título',
    descriptionLabel: 'Descripción',
    group: 'Grupo de LDAP (opcional)',
    groupHint:
      'DN del grupo cuyos miembros pueden usarlo; vacío, cualquier usuario con cuenta. Los cambios en los miembros se aplican al volver a iniciar sesión. Sin LDAP, un chatbot con grupo solo lo ven los administradores.',
    enabled: 'Activado',
    usage: (documents: number, conversations: number) =>
      `${documents.toLocaleString('es-ES')} ${documents === 1 ? 'documento' : 'documentos'} · ${conversations.toLocaleString('es-ES')} ${conversations === 1 ? 'conversación' : 'conversaciones'}`,
    sections: (title: string) => `Secciones de ${title}`,
    edit: 'Editar',
    editing: (title: string) => `Editar ${title}`,
    overridesBadge: 'Ajustes propios',
    overrides: {
      legend: 'Ajustes propios de búsqueda y del modelo (opcional)',
      hint: 'Sustituyen a los de Configuración solo en las preguntas de este chatbot. Vacío: se usa el valor global, que aparece de ejemplo.',
      inherit: (value: string) => `Como la configuración global (${value})`,
      yes: 'Sí',
      no: 'No',
      globalValue: (value: string) => `${value} (global)`,
      invalid: (label: string) => `Revisa «${label}»: el valor no es válido.`,
    },
    cancel: 'Cancelar',
    save: 'Guardar',
    saving: 'Guardando…',
    saved: 'Chatbot guardado.',
    createTitle: 'Nuevo chatbot',
    create: 'Crear chatbot',
    created: (title: string) => `Chatbot «${title}» creado.`,
    remove: 'Eliminar',
    removed: 'Chatbot eliminado.',
    confirmRemove: (title: string) =>
      `¿Eliminar el chatbot «${title}»? Se borran también su prompt y sus categorías.`,
    removeHint: 'Solo se puede eliminar un chatbot sin documentos ni conversaciones.',
    error: 'No se pudo completar la operación. Inténtalo de nuevo.',
  },
  prompt: {
    title: 'Prompt de sistema',
    description:
      'Instrucciones que recibe el modelo al inicio de cada conversación. Los cambios se aplican a los mensajes nuevos.',
    label: 'Prompt de sistema',
    usingDefault: 'Se está usando el prompt predeterminado del servidor.',
    characters: (n: number) => `${n.toLocaleString('es-ES')} caracteres`,
    save: 'Guardar',
    saving: 'Guardando…',
    saved: 'Prompt guardado.',
    saveError: 'No se pudo guardar el prompt.',
    loadError: 'No se pudo cargar el prompt.',
    history: 'Historial de versiones',
    noHistory: 'Todavía no hay versiones guardadas.',
    current: 'Vigente',
    restore: 'Restaurar',
    restored: 'Versión restaurada.',
    confirmRestore: (id: number) => `¿Restaurar la versión ${id}? Se creará una nueva versión.`,
    by: (author: string, date: string) => `${author} · ${date}`,
  },
  chatStart: {
    title: 'Mensaje inicial del chat',
    description:
      'Personaliza el comienzo de las conversaciones. Se aplica a todos los usuarios y no se envía al modelo.',
    welcomeLabel: 'Mensaje inicial',
    welcomeHint:
      'Si se define, aparece como primer mensaje del asistente en cada conversación. Admite Markdown.',
    questionsTitle: 'Preguntas sugeridas',
    questionsHint:
      'Hasta 5 preguntas que se muestran sobre el campo de texto al empezar una conversación. Al pulsar una, se copia en el campo para poder editarla antes de enviarla.',
    questionLabel: (n: number) => `Pregunta sugerida ${n}`,
    save: 'Guardar',
    saving: 'Guardando…',
    saved: 'Configuración guardada.',
    saveError: 'No se pudo guardar la configuración.',
    loadError: 'No se pudo cargar la configuración.',
    characters: (n: number, max: number) =>
      `${n.toLocaleString('es-ES')} / ${max.toLocaleString('es-ES')} caracteres`,
    accessTitle: 'Acceso al chat',
    anonymousLabel: 'Permitir el acceso anónimo',
    anonymousHint:
      'Muestra «Acceder de forma anónima» en la pantalla de inicio de sesión. Cada acceso anónimo solo ve sus propias conversaciones y deja de verlas al cerrar sesión; se conservan en el servidor para auditoría.',
    anonymousWarning:
      'Cualquiera que llegue a la aplicación podrá usar el chat y abrir los documentos citados en las respuestas. Al desactivarlo, las sesiones anónimas abiertas se cierran.',
    accessSaved: 'Acceso actualizado.',
    accessSaveError: 'No se pudo cambiar el acceso.',
    accessLoadError: 'No se pudo cargar la configuración de acceso.',
    privateSessionsLabel: 'Sesiones privadas y temporales',
    privateSessionsHint:
      'Cada visitante tiene su propia sesión: solo ve sus conversaciones y deja de verlas al terminarla. Mientras esté activado, el historial compartido no se muestra (no se borra). Las conversaciones se conservan en el servidor para auditoría. Se aplica a todos los chatbots.',
    privateSessionsWarning:
      'Al desactivarlo se vuelve al historial compartido y las sesiones privadas abiertas se cierran.',
  },
  widget: {
    title: 'Widget para otras webs',
    description:
      'Permite incluir el chat en otras webs de la organización con una línea de código. Se abre desde un botón flotante, sin historial de conversaciones, y cada visitante usa una sesión anónima propia.',
    loadError: 'No se pudo cargar la configuración del widget.',
    available: 'El widget está activo: funciona en las webs de los orígenes permitidos.',
    unavailable: (reason: string) =>
      `El widget no funciona ahora mismo: ${reason.charAt(0).toLowerCase()}${reason.slice(1)}.`,
    accessLink: 'Configurar el acceso al chat',
    accessRequiredLdap:
      'El widget usa sesiones anónimas: necesita que esté permitido el acceso anónimo (Mensaje inicial → Acceso al chat).',
    accessRequiredPrivate:
      'El widget usa sesiones anónimas: necesita que estén activadas las sesiones privadas (Mensaje inicial → Acceso al chat).',
    settingsTitle: 'Configuración',
    enabledLabel: 'Activar el widget',
    originsLabel: 'Orígenes permitidos',
    originsHint:
      'Webs que pueden incluir el widget, una por línea: con http:// o https:// y sin ruta (p. ej. https://www.organizacion.es). En cualquier otra web no se muestra.',
    titleLabel: 'Título del panel',
    buttonLabel: 'Texto del botón',
    buttonHint:
      'No se ve, pero lo leen los lectores de pantalla y aparece al pasar el ratón por el botón.',
    positionLegend: 'Posición',
    positionRight: 'Abajo a la derecha',
    positionLeft: 'Abajo a la izquierda',
    save: 'Guardar',
    saving: 'Guardando…',
    saved: 'Configuración guardada.',
    saveError: 'No se pudo guardar la configuración.',
    iconTitle: 'Icono del botón',
    iconHint:
      'SVG, PNG o WebP de hasta 512 KB, mejor cuadrado y de un solo color sobre fondo transparente.',
    currentIcon: 'Icono actual',
    defaultIcon: 'Se usa el icono por defecto.',
    uploadIcon: 'Subir un icono',
    deleteIcon: 'Usar el icono por defecto',
    confirmDeleteIcon: '¿Quitar el icono y volver al icono por defecto?',
    iconSaved: 'Icono actualizado.',
    iconError: 'No se pudo cambiar el icono.',
    snippetTitle: 'Código para incluir el widget',
    snippetHint:
      'Pégalo en las páginas de la web, antes de </body>. Usa la dirección con la que has entrado en la administración: si la web debe usar otra, cámbiala.',
    snippetCsp:
      'Si la web tiene una política de seguridad de contenidos (CSP), debe permitir esta dirección en script-src, connect-src e img-src. Si la web usa HTTPS, el chatbot también debe usarlo.',
    copy: 'Copiar el código',
    copied: 'Código copiado.',
    copyError: 'No se pudo copiar: selecciona el código y cópialo.',
    previewTitle: 'Vista previa',
    previewHint:
      'Muestra el widget en esta página con la configuración guardada. Las preguntas que hagas quedan registradas como del widget.',
    previewUnavailable: 'La vista previa está disponible cuando el widget está activo.',
    showPreview: 'Mostrar el widget en esta página',
    hidePreview: 'Quitar el widget de esta página',
    previewError: 'No se pudo mostrar el widget.',
  },
  status: {
    title: 'Estado de la instalación',
    description:
      'Si funcionan los servicios de los que depende el asistente, cómo va la indexación y dónde se guardan los documentos.',
    loadError: 'No se pudo cargar el estado de la instalación.',
    ok: 'Todo funciona correctamente.',
    problems: 'Hay aspectos que revisar (abajo).',
    refresh: 'Volver a comprobar',
    checking: 'Comprobando…',
    testAll: 'Probar todo',
    testing: 'Probando…',
    working: 'Funciona',
    failing: 'No responde',
    services: {
      title: 'Servicios',
      database: 'Base de datos',
      vector_store: 'Índice de los documentos',
      embeddings: 'Embeddings',
      llm: 'Modelo de lenguaje',
      ocr: 'OCR',
      users: 'Directorio LDAP',
      hint: '«Probar todo» envía una pregunta de prueba al modelo y, si están activados, prueba el OCR y el directorio: tarda unos segundos.',
    },
    indexing: {
      title: 'Indexación',
      documents: 'Documentos',
      pending: 'Pendientes',
      processing: 'Indexándose',
      error: 'Con error',
      outdated: 'Desactualizados',
      allChatbots: 'De todos los chatbots.',
      goToDocuments: 'Ir a Documentos',
    },
    storage: {
      title: 'Almacenamiento',
      originals: 'Originales de los documentos',
      local: (path: string) => `En el servidor: ${path}`,
      s3: (location: string) => `S3: ${location}`,
      free: 'Espacio libre en la carpeta de datos',
      freeValue: (free: string, total: string) => `${free} de ${total}`,
      unknown: 'No disponible',
      lowDisk: 'Queda poco espacio: la base de datos, el índice o las subidas pueden fallar.',
      uploadLimit: 'Tamaño máximo de un fichero',
      uploadLimitValue: (upload: string, proxy: string) => `${upload} (límite del proxy: ${proxy})`,
      uploadLimitUnknown: (upload: string) =>
        `${upload} (no se conoce el límite del proxy: CHATBOT_MAX_BODY_SIZE)`,
      uploadExceedsProxy:
        'Supera el límite del proxy: las subidas más grandes fallarán con un error 413. Sube CHATBOT_MAX_BODY_SIZE o reduce el tamaño máximo en Configuración → Documentos.',
      check: 'Revisar los originales',
      checkHint:
        'Busca subidas que no terminaron, ficheros que no son de ningún documento y documentos sin su original. Con S3 tiene que listar todo el bucket.',
      checkOk: 'Los originales están bien.',
      staleTemps: (n: number) =>
        n === 1 ? '1 subida que no terminó' : `${n} subidas que no terminaron`,
      orphans: (n: number) => (n === 1 ? '1 fichero sin documento' : `${n} ficheros sin documento`),
      missing: (n: number) =>
        n === 1 ? '1 documento sin su original' : `${n} documentos sin su original`,
      missingHint: 'Hay que volver a subirlos o eliminarlos en Documentos:',
      clean: (n: number) =>
        n === 1 ? 'Borrar 1 fichero abandonado' : `Borrar ${n} ficheros abandonados`,
      confirmClean: (n: number) =>
        n === 1
          ? '¿Borrar el fichero abandonado? No es de ningún documento.'
          : `¿Borrar los ${n} ficheros abandonados? No son de ningún documento.`,
      cleaned: (n: number) => (n === 1 ? '1 fichero borrado.' : `${n} ficheros borrados.`),
    },
    version: {
      title: 'Versión',
      app: 'Aplicación',
      database: 'Migración de la base de datos',
      upToDate: (revision: string) => `${revision} (al día)`,
      behind: (current: string, head: string) =>
        `${current}, pero esta versión necesita ${head}: aplica las migraciones (alembic upgrade head) y reinicia.`,
      unknown: 'No se sabe qué migración tiene aplicada (¿se creó la base de datos sin Alembic?).',
    },
    actionError: 'No se pudo completar la acción.',
  },
  config: {
    title: 'Configuración',
    description:
      'Modelos de IA, indexación de documentos, recuperación y límites. Los cambios se aplican al guardar, sin reiniciar.',
    loadError: 'No se pudo cargar la configuración.',
    sectionsLabel: 'Apartados de la configuración',
    sections: {
      ia: 'Inteligencia artificial',
      documentos: 'Documentos',
      busqueda: 'Búsqueda y conversación',
      acceso: 'Acceso y seguridad',
      auditoria: 'Auditoría',
      general: 'General',
    },
    localPassword: {
      title: 'Contraseña de la cuenta local',
      description:
        'La de la cuenta de administración de rescate (CHATBOT_ADMIN_USERNAME). La inicial es la del fichero .env; al cambiarla aquí, esa deja de valer. Si se pierde, se restablece en el servidor con «python -m app.admin_password».',
      current: 'Contraseña actual',
      new: 'Contraseña nueva',
      repeat: 'Repite la contraseña nueva',
      hint: 'Al menos 12 caracteres.',
      mismatch: 'Las contraseñas nuevas no coinciden.',
      save: 'Cambiar la contraseña',
      saving: 'Cambiando…',
      saved: 'Contraseña cambiada. Úsala la próxima vez que inicies sesión.',
      error: 'No se pudo cambiar la contraseña.',
    },
    unsavedChanges: (groups: string) =>
      `Hay cambios sin guardar en ${groups}. ¿Cambiar de apartado y descartarlos?`,
    save: 'Guardar',
    saving: 'Guardando…',
    saved: 'Cambios guardados.',
    noChanges: 'No había cambios que guardar.',
    saveError: 'No se pudo guardar.',
    test: 'Probar conexión',
    testing: 'Probando…',
    testError: 'No se pudo hacer la prueba.',
    models: {
      refresh: 'Actualizar la lista',
      loading: 'Cargando…',
      default: 'El mismo que el chat',
      other: 'Otro (escribir el nombre)…',
      fromList: 'Elegir de la lista',
      missing: (name: string) => `${name} (no está en el servidor)`,
      missingNote: (name: string) =>
        `«${name}» no está en la lista del servidor: comprueba el nombre.`,
      count: (n: number) => `${n} ${n === 1 ? 'modelo' : 'modelos'} en el servidor.`,
      unavailable: (detail: string) =>
        `No se ha podido obtener la lista de modelos: ${detail} Escribe el nombre a mano.`,
      error: 'No se ha podido obtener la lista de modelos. Escribe el nombre a mano.',
    },
    fromEnv: 'Valores iniciales tomados del fichero .env.',
    updated: (by: string, at: string) =>
      `Guardado por ${by} el ${new Date(at).toLocaleString('es-ES', {
        dateStyle: 'short',
        timeStyle: 'short',
      })}.`,
    reindexNote: 'Si cambias estos campos tendrás que reindexar los documentos.',
    reindexNow: 'Reindexar todo ahora',
    reindexing: 'Reindexando…',
    reindexStarted: (n: number) =>
      `Reindexación iniciada (${n} ${n === 1 ? 'documento' : 'documentos'}). Sigue el progreso en Documentos.`,
    reindexError: 'No se pudo iniciar la reindexación.',
    history: {
      show: 'Historial',
      hide: 'Ocultar el historial',
      title: 'Historial de cambios',
      hint: 'Las últimas 50 versiones guardadas, con lo que cambió en cada una. Las claves y contraseñas no se guardan en el historial: al restaurar se conservan las actuales.',
      loadError: 'No se pudo cargar el historial.',
      empty: 'Aún no hay versiones guardadas.',
      by: (by: string, at: string) =>
        `${by === 'env' ? 'Fichero .env' : by}, ${new Date(at).toLocaleString('es-ES', {
          dateStyle: 'short',
          timeStyle: 'short',
        })}`,
      current: 'Vigente',
      initial: 'Primera versión guardada.',
      noVisibleChanges: 'Sin cambios en los valores (solo en claves o contraseñas).',
      restore: 'Restaurar',
      restoring: 'Restaurando…',
      confirmRestore: (group: string) =>
        `¿Volver «${group}» a esta versión? Se guarda como un cambio más y se aplica de inmediato.`,
      confirmRestoreDirty: (group: string) =>
        `«${group}» tiene cambios sin guardar que se perderán. ¿Volver a esta versión? Se guarda como un cambio más y se aplica de inmediato.`,
      restoreError: 'No se pudo restaurar la versión.',
    },
    values: {
      empty: '(vacío)',
      yes: 'Sí',
      no: 'No',
    },
    transfer: {
      title: 'Exportar e importar',
      description:
        'Copia la configuración de esta instalación a otra: un fichero JSON con todos los apartados, sin claves ni contraseñas. Al importar se ven las diferencias y se eligen los apartados que se aplican; las claves actuales se conservan.',
      includeAppearance: 'Incluir la apariencia y el logo',
      export: 'Exportar la configuración',
      importLabel: 'Fichero que se importa',
      reading: 'Leyendo el fichero…',
      notJson: 'El fichero no es un JSON válido.',
      previewError: 'El fichero no es una exportación de la configuración de esta aplicación.',
      differences: 'Diferencias con la configuración actual',
      noChanges: 'Sin cambios.',
      unchangedList: (names: string) => `Sin cambios: ${names}.`,
      identical: 'El fichero coincide con la configuración actual: no hay nada que importar.',
      invalidGroup: (detail: string) => `No se puede importar: ${detail}`,
      ignored: (fields: string) =>
        `Se ignoran: ${fields} (claves o campos que esta versión no usa).`,
      reindex: 'Habrá que reindexar los documentos.',
      unknownGroups: (groups: string) =>
        `Apartados del fichero que esta versión no conoce: ${groups}.`,
      appearance: 'Apariencia',
      logo: 'Logo',
      logoStatus: {
        unchanged: 'Sin cambios.',
        changed: 'Se sustituye por el del fichero.',
        removed: 'Se quita (el fichero no tiene logo).',
        added: 'Se añade el del fichero.',
      },
      apply: 'Importar lo marcado',
      applying: 'Importando…',
      applyError: 'No se pudo importar.',
      done: 'Importación terminada.',
      itemOk: 'Importado.',
      itemFailed: (detail: string) => `No importado: ${detail}`,
      cancel: 'Descartar',
    },
    invalid: 'Revisa los campos marcados.',
    required: 'Obligatorio.',
    range: (min?: number, max?: number) =>
      min !== undefined && max !== undefined
        ? `Debe estar entre ${min} y ${max}.`
        : min !== undefined
          ? `Debe ser como mínimo ${min}.`
          : `Debe ser como máximo ${max}.`,
    integer: 'Debe ser un número entero.',
    secret: {
      configured: 'Hay una clave guardada. Escribe otra para cambiarla.',
      empty: 'No hay ninguna clave guardada.',
      unreadable:
        'La clave guardada no se puede descifrar (ha cambiado CHATBOT_SESSION_SECRET): se usa la del fichero .env. Vuelve a introducirla.',
      clear: 'Quitar la clave guardada',
    },
    testEmail: 'Enviar correo de prueba',
    testEmailHint:
      'Envía un correo a los destinatarios con los valores del formulario, sin guardarlos.',
    testUrl: {
      legend: 'Probar una dirección',
      hint: 'Descarga la dirección con los valores del formulario y dice qué se daría de alta, sin guardar nada.',
      label: 'Dirección que se prueba',
      button: 'Probar la dirección',
    },
    testConnection: {
      legend: 'Probar una dirección',
      hint: 'Conecta con la dirección con los certificados y el proxy del formulario, sin guardarlos, y dice si pasa por el proxy, con qué servidor y, si falla el certificado, quién lo emite.',
      label: 'Dirección que se prueba',
      button: 'Probar la conexión',
    },
    testUser: {
      legend: 'Probar con un usuario (opcional)',
      hint: 'Al probar la conexión, comprueba también que este usuario puede iniciar sesión y si es administrador. No se guarda.',
      username: 'Usuario de prueba',
      password: 'Contraseña de prueba',
    },
    options: {
      none: 'Sin inicio de sesión (chat anónimo)',
      ldap: 'Usuarios del directorio (LDAP o Active Directory)',
      hourly: 'Cada hora',
      daily: 'A diario',
      low: 'Baja o superior',
      medium: 'Media o superior',
      high: 'Solo alta',
      starttls: 'STARTTLS (puerto 587)',
      ssl: 'SSL/TLS (puerto 465)',
      plain: 'Sin cifrar (solo en la red interna)',
      estimate: 'Estimarlo por caracteres',
      vllm: 'Contarlo con el tokenizador de vLLM',
      answer: 'Responder sin documentación, con un aviso',
      refuse: 'No responder y mostrar un error',
    } as Record<string, string>,
    providers: {
      openai: 'Servidor compatible con la API de OpenAI',
      local: 'Local (sentence-transformers en este servidor)',
      fake: 'Simulado (solo pruebas)',
    } as Record<string, string>,
    groups: {
      llm: {
        title: 'Modelo de lenguaje',
        description: 'Servidor de IA que genera las respuestas (LiteLLM, vLLM, Ollama…).',
        fields: {
          provider: 'Proveedor',
          base_url: 'URL del servidor',
          api_key: 'Clave de la API',
          model: 'Modelo',
          temperature: 'Temperatura',
          timeout_seconds: 'Tiempo máximo de espera (segundos)',
          max_retries: 'Reintentos',
          context_window_tokens: 'Ventana de contexto (tokens)',
          response_reserve_tokens: 'Reserva para la respuesta (tokens)',
          chars_per_token: 'Caracteres por token (0 = automático)',
          token_counter: 'Tamaño del prompt',
          tokenizer_url: 'URL del servidor vLLM (tokenizador)',
        },
        hints: {
          base_url: 'Por ejemplo, http://servidor-ia:4000/v1',
          temperature: 'De 0 (respuestas más previsibles) a 2 (más creativas).',
          context_window_tokens:
            'La configurada en el servidor del modelo: num_ctx en Ollama, --max-model-len en vLLM, max_input_tokens en LiteLLM. Si el prompt no cabe, se ajusta antes de enviarlo (el documento completo pasa a fragmentos y se quitan el historial antiguo y los fragmentos menos parecidos). 0: no se comprueba, y algunos servidores recortan el prompt sin avisar.',
          response_reserve_tokens: 'Parte de la ventana que se deja libre para la respuesta.',
          chars_per_token:
            'Para estimar el tamaño del prompt sin el tokenizador del modelo, en texto corriente (los dígitos y signos cuentan el doble). Con 0 se calibra para cada modelo con lo que cuenta el servidor (3,5 hasta tener 30 preguntas de los últimos 30 días). Un valor fijo, entre 1 y 8, lo sustituye: «python -m app.diagnose tokens» muestra cuál cubriría el 95 % de los prompts.',
          token_counter:
            'Con vLLM, el prompt se cuenta con su tokenizador antes de enviarlo (una petición más por pregunta) y se ajusta con el recuento exacto. Si el tokenizador no responde, se usa la estimación.',
          tokenizer_url:
            'La del propio vLLM, sin /v1 (por ejemplo, http://vllm:8000). Vacía: la URL del servidor sin /v1. Si delante hay un proxy como LiteLLM, hay que indicarla.',
        },
      },
      embeddings: {
        title: 'Embeddings',
        description: 'Modelo que convierte documentos y preguntas en vectores para buscarlos.',
        fields: {
          provider: 'Proveedor',
          base_url: 'URL del servidor',
          api_key: 'Clave de la API',
          model: 'Modelo',
          batch_size: 'Fragmentos por petición',
        },
        hints: {
          base_url: 'Vacía: la del modelo de lenguaje.',
          api_key: 'Sin clave propia se usa la del modelo de lenguaje.',
          model: 'Con LiteLLM, el model_name de su configuración.',
          batch_size: 'Si el servidor da resultados distintos en lotes, bájalo.',
        },
      },
      indexing: {
        title: 'Indexación',
        description:
          'Subida de documentos, tamaño de los fragmentos en que se dividen y limpieza del texto antes de indexarlo.',
        fields: {
          upload_max_mb: 'Tamaño máximo de un fichero (MB)',
          chunk_size_chars: 'Tamaño de fragmento (caracteres)',
          chunk_overlap_chars: 'Solapamiento entre fragmentos (caracteres)',
          strip_repeated_lines: 'Quitar encabezados y pies repetidos en las páginas de los PDF',
          repeated_line_min_ratio: 'Proporción de páginas en que se repiten (0-1)',
          clean_toc_leaders: 'Quitar los puntos de relleno de los índices',
          context_prefix:
            'Añadir el título, el fichero, la categoría y la sección del documento a cada fragmento',
          pdf_headings: 'Detectar los apartados numerados de los PDF',
          document_summary: 'Resumir cada documento con el modelo de lenguaje',
          summary_llm_model: 'Modelo para los resúmenes',
        },
        hints: {
          upload_max_mb: 'El proxy (CHATBOT_MAX_BODY_SIZE) debe admitir peticiones mayores.',
          strip_repeated_lines:
            'Sellos de firma electrónica, cabeceras, «Página 3 de 27»… Restan precisión a la búsqueda.',
          repeated_line_min_ratio:
            'Se quitan las líneas que aparecen en al menos esa parte de las páginas (mínimo 3).',
          context_prefix:
            'Solo para buscar: ayuda con preguntas que nombran el documento. El texto mostrado no cambia.',
          pdf_headings:
            'Encabezados como «4.2 Altas de usuarios»: las fuentes indican el apartado y se puede preguntar por él. Cambiarlo solo obliga a reindexar los PDF.',
          document_summary:
            'Una llamada al modelo por documento al indexarlo. El resumen se añade al título y la sección para buscar: ayuda con fragmentos que no nombran el tema. Si el modelo falla, el documento se indexa sin él y queda desactualizado.',
          summary_llm_model: 'En el mismo servidor que el chat. Vacío: el modelo del chat.',
        },
      },
      ocr: {
        title: 'OCR',
        description:
          'Reconocimiento del texto de los PDF escaneados y de las imágenes con un modelo con visión.',
        fields: {
          enabled: 'Reconocer el texto de las páginas escaneadas y de las imágenes',
          model: 'Modelo con visión',
          base_url: 'URL del servidor',
          api_key: 'Clave de la API',
          min_chars: 'Páginas con menos caracteres de texto que',
          max_pages: 'Máximo de páginas por documento',
          dpi: 'Resolución de las páginas (ppp)',
        },
        hints: {
          enabled:
            'Una llamada al modelo por página al indexarla; lo reconocido se guarda y no se vuelve a pedir al reindexar. Sin activarlo, no se pueden subir imágenes. Al activarlo, pulsa «Reindexar desactualizados» en Documentos.',
          model: 'Debe admitir imágenes. Vacío: el modelo del chat.',
          base_url: 'Compatible con OpenAI (vLLM, LiteLLM…). Vacío: la del chat.',
          api_key: 'Vacía: la del chat.',
          min_chars:
            'Se reconocen las páginas de los PDF con menos texto: las escaneadas y las que solo tienen el sello de firma. 0: ninguna.',
          max_pages: 'Un escaneado más largo se indexa con las primeras páginas reconocidas.',
          dpi: 'Más resolución lee mejor la letra pequeña, pero la imagen ocupa más.',
        },
      },
      rag: {
        title: 'Recuperación',
        description: 'Cómo se buscan los fragmentos que se envían al modelo con cada pregunta.',
        fields: {
          enabled: 'Usar los documentos para responder',
          top_k: 'Fragmentos por pregunta (top-k)',
          min_score: 'Puntuación mínima (0-1)',
          max_context_chars: 'Máximo de contexto (caracteres)',
          neighbor_chunks: 'Fragmentos vecinos que se añaden (0-3)',
          full_document_max_chars: 'Documento completo hasta (caracteres)',
          condense_question: 'Reformular las preguntas de seguimiento antes de buscar',
          condense_history_messages: 'Mensajes previos para reformular',
          toc_score_factor: 'Peso de los fragmentos de índice (0-1)',
          detect_document_names: 'Buscar solo en los documentos que nombre la pregunta',
          detect_category_names: 'Buscar solo en las categorías que nombre la pregunta',
          scoped_min_score: 'Puntuación mínima al buscar en documentos concretos (0-1)',
          locate_sections: 'Añadir el apartado que cite la pregunta',
          on_retrieval_failure: 'Si no se puede consultar la documentación',
          no_sources_note: 'Avisar al modelo si no encuentra documentación',
        },
        hints: {
          min_score: 'Similitud mínima para usar un fragmento; depende del modelo de embeddings.',
          max_context_chars: 'Protege la ventana de contexto del modelo.',
          full_document_max_chars:
            'Si se busca en un solo documento y cabe, se envía entero (0 = nunca). Debe caber en la ventana de contexto del modelo (unos 3,5 caracteres por token); si no cabe, se envían sus fragmentos.',
          neighbor_chunks:
            'Anteriores y posteriores a cada fragmento recuperado, dentro del máximo de contexto. Útil si la respuesta queda partida entre fragmentos.',
          condense_question: 'Cuesta una llamada extra al modelo cuando hay historial.',
          toc_score_factor:
            'Multiplica su puntuación para que no desplacen al contenido; 1 = sin cambios.',
          detect_document_names:
            'Por su código («NOR-013») o su título completo. El chat indica en qué documentos busca.',
          detect_category_names:
            'Por su nombre u otros nombres (Documentos → Categorías). Los nombres de una palabra («Calidad») solo tras «categoría», «área de», «normativa de», «documentos de»… Si nombra documentos y categorías, se busca en todos.',
          scoped_min_score:
            'Cuando se limita la búsqueda a unos documentos; con 0 basta con el top-k.',
          locate_sections:
            '«El apartado 4.2», «el capítulo V», «la sección de altas»: si se busca en unos documentos concretos, se envía el apartado completo.',
          on_retrieval_failure:
            'Cuando fallan el servicio de embeddings o el índice. Sin documentación, el modelo responde con lo que sabe por su cuenta.',
          no_sources_note:
            'Si ningún fragmento es pertinente, se pide al modelo que diga que no tiene la información en lugar de suponerla. Desactívalo si el prompt de sistema ya lo indica.',
        },
      },
      chat: {
        title: 'Conversación',
        description: 'Historial que se envía al modelo y longitud máxima de los textos.',
        fields: {
          history_max_messages: 'Mensajes de historial enviados al modelo',
          max_message_length: 'Longitud máxima de una pregunta',
          welcome_max_length: 'Longitud máxima del mensaje inicial',
          suggested_question_max_length: 'Longitud máxima de una pregunta sugerida',
          system_prompt_max_length: 'Longitud máxima del prompt de sistema',
        },
        hints: {},
      },
      limits: {
        title: 'Límites de peticiones',
        description: 'Peticiones por IP y minuto (0 = sin límite).',
        fields: {
          chat_per_minute: 'Preguntas al chat por minuto',
          login_per_minute: 'Inicios de sesión por minuto',
        },
        hints: {},
      },
      general: {
        title: 'General',
        description: 'Zona horaria y nivel de detalle del registro. Se aplican sin reiniciar.',
        fields: {
          timezone: 'Zona horaria',
          log_level: 'Nivel de log',
        },
        hints: {
          timezone:
            'Para la hora de la revisión diaria de la auditoría y las fechas del cuadro de mando y de la auditoría. Nombre IANA, p. ej. Europe/Madrid o Atlantic/Canary.',
          log_level:
            'DEBUG registra mucho más (útil un rato para diagnosticar). Los workers de indexación lo aplican en su siguiente trabajo.',
        },
        options: {
          DEBUG: 'DEBUG (todo)',
          INFO: 'INFO (normal)',
          WARNING: 'WARNING (solo avisos y errores)',
          ERROR: 'ERROR (solo errores)',
        },
      },
      users: {
        title: 'Usuarios',
        description:
          'Cómo se accede al chat y cuánto dura la sesión. La cuenta local de administración (CHATBOT_ADMIN_USERNAME) sigue funcionando siempre.',
        fields: {
          auth_mode: 'Acceso al chat',
          session_max_age_seconds: 'Cerrar la sesión tras este tiempo sin actividad (segundos)',
          ldap_url: 'URL del directorio',
          ldap_start_tls: 'Cifrar con StartTLS',
          ldap_ca_cert: 'Certificado de la CA (PEM)',
          ldap_timeout_seconds: 'Tiempo máximo de espera (segundos)',
          ldap_bind_dn: 'Cuenta de servicio (DN)',
          ldap_bind_password: 'Contraseña de la cuenta de servicio',
          ldap_user_base_dn: 'Base de búsqueda de usuarios',
          ldap_user_filter: 'Filtro de usuarios',
          ldap_user_id_attribute: 'Atributo del identificador',
          ldap_display_name_attribute: 'Atributo del nombre visible',
          ldap_admin_group_dn: 'Grupo de administración (DN)',
          ldap_auditor_group_dn: 'Grupo de auditores (DN)',
          ldap_nested_groups: 'Tener en cuenta grupos anidados (solo Active Directory)',
        },
        hints: {
          auth_mode:
            'Al guardar, se comprueba que el directorio responde. Las sesiones abiertas del modo anterior se cierran.',
          session_max_age_seconds:
            'Del chat y de la administración; se aplica también a las sesiones abiertas. 28800 = 8 horas; como mucho, 30 días (2592000).',
          ldap_url: 'ldaps://servidor:636, o ldap://servidor:389 con StartTLS.',
          ldap_ca_cert:
            'Solo si la CA del directorio no está en el almacén del sistema ni en el fichero de CHATBOT_LDAP_CA_CERT_FILE. Tiene prioridad sobre ese fichero.',
          ldap_bind_dn: 'Vacía: búsqueda anónima.',
          ldap_user_filter:
            '{username} se sustituye por el usuario. Active Directory: (sAMAccountName={username})',
          ldap_user_id_attribute: 'OpenLDAP: uid. Active Directory: sAMAccountName.',
          ldap_admin_group_dn:
            'Sus miembros administran la aplicación. Vacío: solo la cuenta local.',
          ldap_auditor_group_dn:
            'Sus miembros ven la auditoría (y solo ellos, ni la cuenta local). Vacío: la ven los administradores.',
        },
      },
      audit: {
        title: 'Auditoría',
        description:
          'Revisión periódica de preguntas y respuestas en busca de usos maliciosos, respuestas inapropiadas o información sensible.',
        fields: {
          enabled: 'Revisión programada',
          schedule: 'Frecuencia',
          daily_time: 'Hora de la revisión diaria (hh:mm)',
          max_per_run: 'Preguntas por revisión',
          use_llm: 'Revisar también con el modelo',
          llm_model: 'Modelo revisor',
          llm_history_days: 'Antigüedad máxima para el modelo (días)',
          retention_days: 'Anonimizar pasados (días)',
          retrieval_failure_threshold: 'Alerta por preguntas sin documentación',
          notify_enabled: 'Avisar por correo',
          notify_min_severity: 'Gravedad mínima para avisar',
          notify_to: 'Destinatarios',
          smtp_host: 'Servidor SMTP',
          smtp_port: 'Puerto',
          smtp_security: 'Seguridad de la conexión',
          smtp_username: 'Usuario SMTP',
          smtp_password: 'Contraseña SMTP',
          smtp_from: 'Remitente',
        },
        hints: {
          enabled:
            'Las reglas (datos sensibles, intentos de manipulación) se aplican siempre; también se puede revisar a mano desde Auditoría.',
          daily_time: 'Hora de Madrid, por ejemplo 02:00.',
          use_llm: 'Además de las reglas, el modelo clasifica cada pregunta y respuesta.',
          llm_model:
            'Vacío: el modelo del chat. Con LiteLLM puede ser otro, por ejemplo uno específico de seguridad.',
          llm_history_days:
            'Lo más antiguo solo pasa las reglas (evita miles de llamadas en la primera revisión).',
          retention_days:
            'El usuario pasa a un seudónimo y se borran la IP, el navegador y el nombre; los textos se conservan. 0: nunca.',
          notify_to: 'Una o varias direcciones separadas por comas.',
          retrieval_failure_threshold:
            'Si en una revisión hay al menos estas preguntas en las que no se pudo consultar la documentación (embeddings o índice caídos), se crea una alerta. 0: nunca.',
        },
      },
      web: {
        title: 'Documentos web',
        description:
          'Descarga de los documentos que se añaden por su dirección web y su actualización periódica.',
        fields: {
          timeout_seconds: 'Tiempo máximo de cada descarga (segundos)',
          allowed_domains: 'Dominios permitidos',
          refresh_enabled: 'Comprobar periódicamente si han cambiado',
          refresh_interval_hours: 'Cada cuántas horas',
          not_found_limit: 'Borrar tras no encontrarse (comprobaciones seguidas)',
        },
        hints: {
          refresh_enabled:
            'Si la página o el documento han cambiado, se actualiza y se reindexa. Solo se vuelve a indexar si cambia el contenido principal.',
          not_found_limit:
            'Solo cuentan las respuestas «no encontrado» (404 o 410): un fallo de red o del servidor no borra nada.',
          allowed_domains:
            'Separados por comas; cada uno admite también sus subdominios (empresa.es incluye intranet.empresa.es). Vacío: cualquiera.',
        },
      },
      tls: {
        title: 'Conexiones salientes',
        description:
          'Certificados y proxy de las conexiones con los servidores de los documentos web, del modelo de lenguaje, de los embeddings, del OCR y del tokenizador. El directorio LDAP tiene su propio certificado en Usuarios.',
        fields: {
          ca_certs: 'Certificados de confianza (PEM)',
          strict_x509: 'Comprobación X.509 estricta',
          proxy_mode: 'Proxy de salida',
          proxy_url: 'Dirección del proxy',
          proxy_username: 'Usuario del proxy',
          proxy_password: 'Contraseña del proxy',
          no_proxy: 'Sin proxy para',
        },
        options: {
          environment: 'El del entorno del servidor (HTTPS_PROXY y NO_PROXY)',
          manual: 'Este proxy',
          none: 'Sin proxy',
        },
        hints: {
          ca_certs:
            'Certificados de las CA propias de la organización (uno o varios, con sus líneas BEGIN y END CERTIFICATE). Se suman a las CA públicas.',
          strict_x509:
            'Exige que los certificados cumplan el RFC 5280. Desactívala si los de la organización no la superan (p. ej. les falta el Authority Key Identifier): se siguen comprobando la CA, la caducidad y el nombre del servidor.',
          proxy_mode:
            'Se aplica sin reiniciar. Si el proxy inspecciona TLS, añade su CA a los certificados de confianza o excluye los servidores internos.',
          proxy_url: 'Con el puerto, p. ej. http://proxy.ejemplo.org:3128.',
          proxy_username: 'Vacío si el proxy no pide usuario.',
          no_proxy:
            'Servidores o dominios separados por comas que se conectan directamente (un dominio incluye sus subdominios), p. ej. el modelo y la intranet: vllm.ejemplo.org, intranet.ejemplo.org.',
        },
      },
    },
  },
  documents: {
    title: 'Documentos',
    description:
      'Ficheros que el asistente consulta para responder. Se admiten PDF, Markdown, HTML, Word, PowerPoint, Excel y sus equivalentes de OpenDocument (LibreOffice), sueltos o en un ZIP, y, con el OCR activado, imágenes (PNG, JPG, TIFF y WebP).',
    stats: (documents: number, chunks: number) =>
      `${documents} ${documents === 1 ? 'documento' : 'documentos'} · ${chunks} ${
        chunks === 1 ? 'fragmento indexado' : 'fragmentos indexados'
      }`,
    model: (name: string) => `Modelo de embeddings: ${name}`,
    outdated: (n: number) =>
      n === 1
        ? '1 documento está desactualizado (se indexó con otro modelo de embeddings, otro troceado u otro título o categoría): pulsa «Reindexar desactualizados».'
        : `${n} documentos están desactualizados (se indexaron con otro modelo de embeddings, otro troceado u otro título o categoría): pulsa «Reindexar desactualizados».`,
    outdatedBadge: 'Desactualizado: hay que reindexarlo',
    ocrRecognized: (n: number) =>
      n === 1 ? 'Texto reconocido por OCR en 1 página' : `Texto reconocido por OCR en ${n} páginas`,
    ocrError: (error: string) => `OCR incompleto: ${error}`,
    reindexOutdated: 'Reindexar desactualizados',
    reindexAll: 'Reindexar todo',
    confirmReindexAll:
      '¿Reindexar todos los documentos? Es necesario si ha cambiado el modelo de embeddings. ' +
      'Hasta que termine, el chat responderá sin ellos.',
    dropzone:
      'Arrastra aquí ficheros PDF, Markdown, HTML, Word, PowerPoint, Excel, OpenDocument o imágenes, o un ZIP con varios',
    or: 'o',
    select: 'Seleccionar ficheros',
    uploads: 'Subidas',
    uploading: 'Subiendo…',
    uploaded: 'Subido',
    archiveSummary: (uploaded: number, failed: number) =>
      `ZIP: ${uploaded} ${uploaded === 1 ? 'fichero subido' : 'ficheros subidos'}` +
      (failed ? `, ${failed} con errores` : ''),
    duplicate: 'Ya existía',
    uploadFailed: 'No se pudo subir',
    unsupported:
      'Tipo de fichero no admitido (los formatos antiguos .doc, .xls y .ppt hay que guardarlos como .docx, .xlsx o .pptx)',
    uploadOptions: 'Opciones de la subida',
    uploadCategory: 'Categoría de los documentos que subas',
    useFilename: 'Usar el nombre del fichero como título',
    folderCategories: 'En los ZIP, categoría según las carpetas',
    folderCategoriesHint:
      'Cada fichero va a la categoría de sus carpetas (Normativa/Becas → «Normativa - Becas»), que se crea si no existe; los que están sueltos, a la categoría elegida.',
    inCategory: (name: string, created: boolean) =>
      created ? `en «${name}» (categoría nueva)` : `en «${name}»`,
    newCategories: (names: string[]) =>
      `${names.length === 1 ? 'Categoría nueva' : 'Categorías nuevas'}: ${names.join(', ')}.`,
    skippedRoot: (root: string) =>
      `Todo el ZIP estaba dentro de la carpeta «${root}»: no cuenta para las categorías.`,
    titleHint:
      'Si no, el título se toma de los metadatos del fichero (o del título de la página o el primer encabezado); si no tiene uno válido, se usa el nombre del fichero.',
    noCategory: 'Sin categoría',
    filter: 'Categoría',
    allCategories: 'Todas',
    empty: 'Todavía no hay documentos.',
    emptyFilter: 'No hay documentos en esta categoría.',
    tableCaption: 'Documentos subidos',
    loadError: 'No se pudieron cargar los documentos.',
    columns: {
      name: 'Título',
      category: 'Categoría',
      kind: 'Tipo',
      size: 'Tamaño',
      status: 'Estado',
      chunks: 'Fragmentos',
      uploaded: 'Subido',
      actions: 'Acciones',
    },
    kinds: {
      pdf: 'PDF',
      markdown: 'Markdown',
      html: 'HTML',
      docx: 'Word',
      pptx: 'PowerPoint',
      xlsx: 'Excel',
      odt: 'Texto OpenDocument',
      odp: 'Presentación OpenDocument',
      ods: 'Hoja de cálculo OpenDocument',
      web: 'Página web',
      image: 'Imagen',
    },
    status: {
      pending: 'Pendiente',
      processing: 'Procesando…',
      ready: 'Indexado',
      error: 'Error',
    },
    download: (name: string) => `Descargar ${name}`,
    downloadShort: 'Descargar',
    editTitle: (name: string) => `Cambiar el título: ${name}`,
    newTitle: (name: string) => `Nuevo título de «${name}»`,
    titleEditHint: 'Intro para guardar, Escape para cancelar.',
    selectDocument: (name: string) => `Seleccionar «${name}»`,
    selectAll: 'Seleccionar todos los documentos de la lista',
    selection: {
      label: 'Acciones sobre los documentos seleccionados',
      count: (n: number) =>
        n === 1 ? '1 documento seleccionado' : `${n} documentos seleccionados`,
      category: 'Nueva categoría',
      applyCategory: 'Cambiar categoría',
      reindex: 'Reindexar',
      delete: 'Eliminar',
      clear: 'Quitar selección',
      confirmDelete: (n: number) =>
        n === 1
          ? '¿Eliminar el documento seleccionado? El asistente dejará de usarlo en sus respuestas.'
          : `¿Eliminar los ${n} documentos seleccionados? El asistente dejará de usarlos en sus respuestas.`,
      categoryDone: (n: number) =>
        n === 1
          ? 'Categoría cambiada en 1 documento: reindéxalo para que la búsqueda la tenga en cuenta.'
          : `Categoría cambiada en ${n} documentos: reindéxalos para que la búsqueda la tenga en cuenta.`,
      reindexDone: (n: number, skipped: number) =>
        `${n === 1 ? '1 documento enviado' : `${n} documentos enviados`} a reindexar` +
        (skipped
          ? ` (${skipped === 1 ? '1 ya se estaba indexando' : `${skipped} ya se estaban indexando`}).`
          : '.'),
      deleteDone: (n: number) =>
        n === 1 ? '1 documento eliminado.' : `${n} documentos eliminados.`,
    },
    openUrl: (url: string) => `Abrir ${url} (en otra pestaña)`,
    refresh: 'Comprobar ahora',
    checked: (at: string) => `Comprobado: ${at}`,
    changed: (at: string) => `Cambiado: ${at}`,
    notFound: (n: number) =>
      n === 1
        ? 'No encontrado en la última comprobación'
        : `No encontrado en las ${n} últimas comprobaciones`,
    urls: {
      label: 'Direcciones web (una por línea)',
      hint: 'Para darle un título, escríbelo en la misma línea, tras la dirección y un espacio; si no, se toma el del documento. De las páginas web se guarda su contenido principal (sin menús ni pies); los PDF y documentos de Office, tal cual. Las referencias del chat enlazan a la dirección original.',
      add: 'Añadir direcciones',
      adding: 'Descargando…',
      tooMany: (max: number) => `Como mucho ${max} direcciones de una vez.`,
      titleTooLong: (url: string, max: number) =>
        `El título de ${url} tiene más de ${max} caracteres.`,
      placeholder: 'https://intranet.ejemplo.org/normativa.pdf Normativa interna',
    },
    edit: 'Editar',
    editing: (name: string) => `Editar «${name}»`,
    titleLabel: 'Título',
    summaryLabel: 'Resumen generado',
    summaryError: (error: string) => `No se pudo generar el resumen: ${error}`,
    fileLabel: (name: string) => `Fichero: ${name}`,
    titleFromFilename: 'Usar el nombre del fichero',
    categoryLabel: 'Categoría',
    save: 'Guardar',
    cancel: 'Cancelar',
    editHint:
      'El título se muestra en las referencias del chat. El título y la categoría ayudan a encontrar el documento: al cambiarlos, hay que reindexarlo.',
    reindex: 'Reindexar',
    delete: 'Eliminar',
    confirmDelete: (name: string) =>
      `¿Eliminar «${name}»? El asistente dejará de usarlo en sus respuestas.`,
    actionError: 'No se pudo completar la acción.',
  },
  sources: {
    title: 'Orígenes sincronizados',
    description:
      'Carpetas compartidas de la red, de WebDAV o del servidor cuyos documentos se añaden y se revisan periódicamente: los nuevos se dan de alta, los que cambian se reindexan y los que desaparecen se borran tras faltar en varias revisiones seguidas.',
    add: 'Añadir un origen',
    empty: 'Todavía no hay orígenes.',
    kinds: {
      smb: 'Carpeta compartida (SMB)',
      webdav: 'WebDAV (Nextcloud, SharePoint local…)',
      local: 'Carpeta del servidor',
    } as Record<string, string>,
    fields: {
      name: 'Nombre',
      kind: 'Tipo',
      location: 'Carpeta',
      username: 'Usuario',
      password: 'Contraseña',
      recursive: 'Incluir las subcarpetas',
      categoryMode: 'Categoría de los documentos',
      category: 'Categoría',
      rootCategory: 'Categoría de los ficheros sueltos',
      useFilename: 'Usar el nombre del fichero como título',
      interval: 'Revisar cada (horas)',
      enabled: 'Revisar periódicamente',
    },
    hints: {
      smb: 'Por ejemplo \\\\servidor\\documentos\\normativa. Si el servidor usa otro puerto: \\\\servidor:1445\\documentos.',
      webdav:
        'Dirección completa de la carpeta, por ejemplo https://nube.example/remote.php/dav/files/usuario/Normativa o https://sharepoint.example/sitios/rrhh/Documentos. Usa el certificado y el proxy de Conexiones salientes.',
      local:
        'Ruta dentro de la carpeta habilitada en el servidor (CHATBOT_SOURCES_LOCAL_ROOT), por ejemplo normativa.',
      username: 'DOMINIO\\usuario o usuario. Vacío: sin autenticación (como invitado en SMB).',
      passwordSaved: 'Hay una contraseña guardada: déjalo vacío para conservarla.',
      clearPassword: 'Quitar la contraseña guardada',
      folders: 'Como en los ZIP: Normativa/Becas → «Normativa - Becas», que se crea si no existe.',
    },
    modes: {
      folders: 'Según las carpetas',
      fixed: 'Una categoría para todos',
      none: 'Sin categoría',
    } as Record<string, string>,
    test: 'Probar conexión',
    testing: 'Probando…',
    testMore: (n: number) => `… y ${n} más.`,
    save: 'Guardar',
    saving: 'Guardando…',
    cancel: 'Cancelar',
    edit: (name: string) => `Editar «${name}»`,
    editShort: 'Editar',
    sync: 'Revisar ahora',
    syncing: 'Revisando…',
    remove: 'Eliminar',
    confirmRemove: (name: string, documents: number) =>
      documents
        ? `¿Eliminar el origen «${name}»? Tiene ${documents} ${documents === 1 ? 'documento' : 'documentos'}.`
        : `¿Eliminar el origen «${name}»?`,
    removeWithDocuments: 'Eliminar también sus documentos',
    removeKeepDocuments: 'Conservar los documentos',
    documents: (n: number) => `${n} ${n === 1 ? 'documento' : 'documentos'}`,
    disabled: 'Revisión periódica desactivada',
    never: 'Todavía no se ha revisado.',
    lastSync: (date: string) => `Revisado el ${date}`,
    stats: (s: {
      files: number
      added: number
      updated: number
      moved: number
      removed: number
      missing: number
      duplicates: number
    }) =>
      [
        `${s.files} ${s.files === 1 ? 'fichero' : 'ficheros'}`,
        s.added && `${s.added} ${s.added === 1 ? 'nuevo' : 'nuevos'}`,
        s.updated && `${s.updated} ${s.updated === 1 ? 'cambiado' : 'cambiados'}`,
        s.moved && `${s.moved} ${s.moved === 1 ? 'movido' : 'movidos'}`,
        s.removed && `${s.removed} ${s.removed === 1 ? 'borrado' : 'borrados'}`,
        s.missing && `${s.missing} sin encontrar`,
        s.duplicates && `${s.duplicates} ${s.duplicates === 1 ? 'duplicado' : 'duplicados'}`,
      ]
        .filter(Boolean)
        .join(', ') + '.',
    fileErrors: (n: number) =>
      `${n} ${n === 1 ? 'fichero no se ha podido' : 'ficheros no se han podido'} añadir:`,
    error: 'No se pudo completar la acción.',
    origin: (name: string) => `Origen «${name}»`,
  },
  categories: {
    title: 'Categorías',
    description:
      'Agrupan los documentos. Al renombrar o eliminar una categoría, sus documentos quedan desactualizados hasta que se reindexen. Los otros nombres («RRHH» para «Recursos humanos») sirven para reconocerla cuando una pregunta la nombra.',
    newName: 'Nueva categoría',
    add: 'Añadir',
    empty: 'Todavía no hay categorías.',
    documents: (n: number) => (n === 1 ? '1 documento' : `${n} documentos`),
    edit: (name: string) => `Editar la categoría «${name}»`,
    editShort: 'Editar',
    name: (name: string) => `Nombre de la categoría «${name}»`,
    aliases: (name: string) => `Otros nombres de la categoría «${name}»`,
    aliasesHint: 'Separados por comas (por ejemplo, RRHH, RR. HH.).',
    aliasesList: (aliases: string[]) => `también: ${aliases.join(', ')}`,
    delete: (name: string) => `Eliminar la categoría «${name}»`,
    deleteShort: 'Eliminar',
    confirmDelete: (name: string) =>
      `¿Eliminar la categoría «${name}»? Sus documentos se conservan, sin categoría.`,
    save: 'Guardar',
    cancel: 'Cancelar',
    error: 'No se pudo guardar la categoría.',
  },
  audit: {
    title: 'Auditoría',
    description:
      'Avisos de posibles usos maliciosos, respuestas inapropiadas o información sensible, y registro completo de preguntas y respuestas.',
    views: 'Secciones de la auditoría',
    viewLabels: { alerts: 'Avisos', runs: 'Revisiones', log: 'Registro completo' },
    newAlertsBadge: (n: number) => (n === 1 ? 'aviso nuevo' : 'avisos nuevos'),
    running: (since: string) => `Revisión en curso desde ${since}…`,
    lastRun: (at: string) => `Última revisión: ${at} ·`,
    runAlerts: (n: number) => (n === 1 ? '1 aviso' : `${n} avisos`),
    neverRun: 'Todavía no se ha hecho ninguna revisión.',
    runNow: 'Revisar ahora',
    alreadyRunning: 'Ya hay una revisión en curso. Espera a que termine.',
    runError: 'No se pudo lanzar la revisión.',
    testEmail: 'Enviar correo de prueba',
    testEmailSent: 'Correo de prueba enviado.',
    testEmailNotConfigured:
      'Configura el servidor SMTP, el remitente y los destinatarios en Configuración → Auditoría.',
    testEmailError: 'No se pudo enviar el correo de prueba. Revisa la configuración SMTP.',
    runStatus: {
      running: 'en curso',
      ok: 'correcta',
      partial: 'con errores del modelo',
      failed: 'fallida',
    } as Record<string, string>,
    trigger: { scheduled: 'Programada', manual: 'Manual', cli: 'Línea de comandos' } as Record<
      string,
      string
    >,
    severity: { low: 'Baja', medium: 'Media', high: 'Alta' } as Record<string, string>,
    category: {
      malicious_user: 'Posible uso malicioso',
      inappropriate_response: 'Respuesta inapropiada',
      sensitive_information: 'Información sensible',
      retrieval_failure: 'Preguntas sin documentación',
    } as Record<string, string>,
    source: { rule: 'Regla', model: 'Modelo revisor' } as Record<string, string>,
    alertStatus: { new: 'Nuevo', reviewed: 'Revisado', dismissed: 'Descartado' } as Record<
      string,
      string
    >,
    entryStatus: { ok: 'Respondida', error: 'Error', cancelled: 'Cancelada' } as Record<
      string,
      string
    >,
    all: 'Todos',
    filters: {
      status: 'Estado',
      category: 'Categoría',
      severity: 'Gravedad',
      user: 'Usuario (identificador o nombre)',
      ip: 'IP (o su comienzo)',
    },
    alertsTitle: 'Avisos',
    alertsPagination: 'Paginación de los avisos',
    noAlerts: 'No hay avisos con estos filtros.',
    loadError: 'No se pudo cargar la auditoría. Inténtalo de nuevo.',
    alertDate: (at: string) => `detectado el ${at}`,
    unknownUser: 'Usuario sin nombre',
    ip: (ip: string) => `IP ${ip}`,
    showConversation: 'Ver la pregunta y la respuesta',
    question: 'Pregunta',
    answer: 'Respuesta',
    statusLine: (status: string) => `Estado: ${status}`,
    reviewedBy: (who: string, when: string) => `por ${who} el ${when}`,
    note: 'Nota',
    markReviewed: 'Marcar como revisado',
    dismiss: 'Descartar',
    reopen: 'Volver a marcar como nuevo',
    updateError: 'No se pudo actualizar el aviso.',
    runsTitle: 'Últimas revisiones',
    runColumns: {
      startedAt: 'Inicio',
      trigger: 'Origen',
      status: 'Resultado',
      reviewed: 'Preguntas revisadas',
      alerts: 'Avisos',
      anonymized: 'Anonimizadas',
    },
    byModel: (n: string, model: string) => `${n} con el modelo ${model}`,
    modelErrors: (n: number) => (n === 1 ? '1 sin poder revisar' : `${n} sin poder revisar`),
    emailFailed: (error: string) => `No se pudo avisar por correo: ${error}`,
    logTitle: 'Registro completo',
    logHint:
      'Cada pregunta con su respuesta, usuario, IP y datos de la respuesta. Pasado el plazo de anonimización, el usuario aparece como seudónimo y sin IP.',
    logPagination: 'Paginación del registro',
    search: 'Buscar',
    noEntries: 'No hay preguntas con estos filtros.',
    logColumns: {
      askedAt: 'Fecha y hora',
      user: 'Usuario',
      ip: 'IP',
      question: 'Pregunta',
      details: 'Respuesta y detalles',
      status: 'Resultado',
      time: 'Tiempo',
    },
    details: 'Ver',
    meta: {
      model: 'Modelo',
      promptVersion: 'Versión del prompt',
      defaultPrompt: 'Predeterminado',
      searchQuery: 'Consulta de búsqueda',
      documents: 'Documentos mostrados',
      userAgent: 'Navegador',
      error: 'Motivo del error',
      promptSize: 'Tamaño del prompt',
      promptTrim: 'Recortes del prompt',
      retrievalFailed: 'Documentación',
      searchedIn: 'Búsqueda limitada a',
    },
    retrievalFailed: 'No se pudo consultar (falló la búsqueda)',
    everywhere: 'Todos los documentos',
    searchedIn: (where: SearchedIn) =>
      (where.categories.length
        ? `${where.categories.join(', ')} (${where.document_count} ${where.document_count === 1 ? 'documento' : 'documentos'})`
        : where.documents.join(', ')) +
      (where.source === 'detected' ? ' (nombrados en la pregunta)' : ''),
    promptTokens: (
      estimated: number,
      counted: number | null | undefined,
      tokenizer?: number | null,
    ) =>
      (tokenizer == null
        ? `unos ${estimated} tokens`
        : `${tokenizer} tokens según el tokenizador`) +
      (counted == null ? '' : ` (el servidor contó ${counted})`),
    trim: (trim: PromptTrim) =>
      [
        trim.full_document ? 'documento completo sustituido por fragmentos' : '',
        trim.sources ? `${trim.sources} ${trim.sources === 1 ? 'fragmento' : 'fragmentos'}` : '',
        trim.history
          ? `${trim.history} ${trim.history === 1 ? 'mensaje' : 'mensajes'} del historial`
          : '',
        trim.server ? 'recortado por el servidor' : '',
        trim.underestimated ? 'estimación por debajo del real' : '',
      ]
        .filter(Boolean)
        .join('; '),
  },
  dashboard: {
    title: 'Cuadro de mando',
    description:
      'Uso del asistente en el rango de fechas elegido. Las fechas y los días están en la hora de Madrid.',
    loadError: 'No se pudieron cargar las estadísticas. Inténtalo de nuevo.',
    range: 'Rango de fechas',
    presets: {
      today: 'Hoy',
      last7: 'Últimos 7 días',
      last30: 'Últimos 30 días',
      month: 'Este mes',
    },
    from: 'Desde',
    to: 'Hasta',
    apply: 'Aplicar rango',
    invalidRange: 'La fecha «Desde» debe ser anterior o igual a «Hasta».',
    figures: (from: string, to: string) => `Cifras del ${from} al ${to}`,
    sessions: 'Sesiones',
    users: 'Usuarios',
    usersHint: 'Cada acceso anónimo cuenta como un usuario; el historial compartido, como uno.',
    questions: 'Preguntas',
    avgResponse: 'Tiempo medio de respuesta',
    responseDetail: (median: string, firstToken: string) =>
      `Mediana ${median} · primer fragmento ${firstToken}`,
    answered: 'Respondidas',
    answeredDetail: (noInfo: string, errors: string, withoutSources: string, trimmed: string) =>
      `${noInfo} sin información · ${errors} con error · ${withoutSources} sin documentación encontrada` +
      (trimmed === '0' ? '' : ` · ${trimmed} con el prompt recortado`),
    activity: 'Actividad diaria',
    activityTable: 'Actividad diaria por día',
    showTable: 'Ver como tabla',
    showChart: 'Ver como gráfica',
    emptyActivity: 'No hay preguntas en este rango. Prueba con otro rango de fechas.',
    legend: 'Leyenda',
    series: { questions: 'Preguntas', sessions: 'Sesiones', users: 'Usuarios' },
    unit: (key: 'questions' | 'sessions' | 'users', n: number) =>
      ({
        questions: n === 1 ? 'pregunta' : 'preguntas',
        sessions: n === 1 ? 'sesión' : 'sesiones',
        users: n === 1 ? 'usuario' : 'usuarios',
      })[key],
    chartLabel: 'Gráfica de preguntas, sesiones y usuarios por día',
    chartHelp:
      'Usa las flechas izquierda y derecha para recorrer los días. Los mismos datos están en «Ver como tabla».',
    day: 'Día',
    retrievalFailedColumn: 'Sin documentación por un fallo',
    retrievalFailed: (n: string) =>
      `En ${n} ${n === '1' ? 'pregunta' : 'preguntas'} no se pudo consultar la documentación: falló el servicio de embeddings o el índice vectorial, y se respondieron sin ella o no se respondieron. Revisa el estado del servicio y el log.`,
    questionsTitle: 'Preguntas y respuestas',
    questionsHint: 'De la más reciente a la más antigua. Pulsa una respuesta para verla completa.',
    questionsError: 'No se pudieron cargar las preguntas.',
    emptyQuestions: 'No hay preguntas en este rango. Prueba con otro rango de fechas.',
    exportCsv: 'Descargar CSV',
    exportXlsx: 'Descargar Excel',
    columns: {
      askedAt: 'Fecha y hora',
      question: 'Pregunta',
      answer: 'Respuesta',
      time: 'Tiempo de respuesta',
      result: 'Resultado',
      sources: 'Fuentes citadas',
    },
    results: {
      answered: 'Respondida',
      no_info: 'Sin información',
      error: 'Error',
      cancelled: 'Cancelada',
    },
    pagination: 'Paginación de las preguntas',
    showing: (first: string, last: string, total: string) =>
      `Mostrando ${first}–${last} de ${total}`,
    pageSize: 'Filas por página',
    previous: 'Anterior',
    next: 'Siguiente',
    noInfoTitle: 'Detección de respuestas sin información',
    noInfoHint:
      'Una respuesta cuenta como «sin información» si contiene alguna de estas frases (sin distinguir mayúsculas ni tildes). Al guardar se vuelven a clasificar todas las preguntas, también las anteriores.',
    noInfoLabel: 'Frases (una por línea)',
    noInfoSave: 'Guardar frases',
    noInfoDefaults: 'Restaurar las frases por defecto',
    noInfoSaved: 'Frases guardadas y preguntas reclasificadas.',
    noInfoSaveError: 'No se pudieron guardar las frases.',
    noInfoInvalid: 'Revisa las frases: como máximo 50, de hasta 200 caracteres cada una.',
    noInfoLoadError: 'No se pudieron cargar las frases.',
  },
  appearance: {
    title: 'Apariencia',
    description:
      'Colores, tipos de letra, logo y textos de la aplicación. Los cambios se aplican a todas las pantallas al guardar.',
    loadError: 'No se pudo cargar la apariencia.',
    identity: 'Identidad',
    appName: 'Nombre de la aplicación',
    organization: 'Organización',
    organizationHint: 'Se añade al título de las pestañas: «Página – Aplicación – Organización».',
    logoAlt: 'Texto alternativo del logo',
    logoAltHint:
      'Describe el logo para los lectores de pantalla (por ejemplo, «Escudo del Ayuntamiento»). Déjalo vacío si el logo es decorativo.',
    headerStyle: 'Cabecera',
    headerStyles: {
      clara: 'Clara (fondo y texto de la página)',
      marca: 'Del color de marca (texto sobre la marca)',
    },
    logo: 'Logo',
    logoHint:
      'Se muestra en la cabecera y en las pantallas de acceso, con 40 px de alto. Usa el fichero oficial, sin deformarlo ni recolorearlo. SVG, PNG o WebP; máximo 512 KB.',
    currentLogo: 'Logo actual',
    noLogo: 'No hay logo: se muestra solo el nombre de la aplicación.',
    uploadLogo: 'Subir un logo nuevo',
    deleteLogo: 'Quitar el logo',
    confirmDeleteLogo: '¿Quitar el logo? Se mostrará solo el nombre de la aplicación.',
    logoSaved: 'Logo actualizado.',
    logoError: 'No se pudo subir el logo.',
    colorsTitle: 'Colores',
    colorsHint:
      'Formato hexadecimal (#RRGGBB). Los contrastes se comprueban según WCAG 2.1 AA: 4,5:1 para texto y 3:1 para bordes de controles y foco.',
    groups: {
      brand: 'Marca',
      base: 'Texto, fondos y controles',
      states: 'Estados',
    },
    colors: {
      marca: 'Color de marca',
      'marca-oscuro': 'Marca oscuro (botón al pasar el ratón)',
      'sobre-marca': 'Texto sobre la marca',
      'marca-suave': 'Marca suave (opción activa)',
      enlace: 'Enlaces',
      texto: 'Texto',
      'texto-secundario': 'Texto secundario',
      fondo: 'Fondo',
      'fondo-alt': 'Fondo alternativo',
      'borde-control': 'Borde de campos y botones',
      borde: 'Separadores',
      foco: 'Anillo de foco',
      error: 'Error',
      'error-suave': 'Fondo de error',
      exito: 'Éxito',
      'exito-suave': 'Fondo de éxito',
      aviso: 'Aviso',
      'aviso-suave': 'Fondo de aviso',
      info: 'Información',
      'info-suave': 'Fondo de información',
      'cabecera (texto)': 'Texto de la cabecera',
      'cabecera (fondo)': 'Fondo de la cabecera',
    } as Record<string, string>,
    colorPicker: (name: string) => `Selector de color: ${name}`,
    colorFormat: 'Usa el formato #RRGGBB, por ejemplo #980046.',
    contrastOk: 'Todos los contrastes cumplen WCAG 2.1 AA.',
    contrastWarningsTitle: (n: number) =>
      n === 1
        ? 'Hay 1 combinación con contraste insuficiente (se puede guardar igualmente):'
        : `Hay ${n} combinaciones con contraste insuficiente (se puede guardar igualmente):`,
    contrastWarning: (fg: string, bg: string, ratio: number, required: number) =>
      `${fg} sobre ${bg}: ${ratio.toLocaleString('es-ES')}:1 (mínimo ${required.toLocaleString('es-ES')}:1)`,
    fonts: 'Tipos de letra',
    fontSans: 'Tipo de letra principal',
    fontMono: 'Tipo de letra monoespaciado (código)',
    fontSample: 'Así se verá el texto: Ayuntamiento, expedientes, 12.450,75 €',
    sansFonts: {
      sistema: 'Del sistema',
      trebuchet: 'Trebuchet MS',
      segoe: 'Segoe UI',
      arial: 'Arial',
      verdana: 'Verdana',
      georgia: 'Georgia (con serifa)',
    } as Record<string, string>,
    monoFonts: {
      sistema: 'Del sistema',
      consolas: 'Consolas',
      courier: 'Courier New',
    } as Record<string, string>,
    texts: 'Pie y avisos',
    footerUnit: 'Unidad responsable',
    footerAccessibility: 'Enlace a la declaración de accesibilidad',
    footerSupportText: 'Texto del canal de soporte',
    footerSupportUrl: 'Enlace del canal de soporte',
    urlHint: 'Dirección completa que empiece por https://',
    loginNotice: 'Aviso en las pantallas de acceso',
    loginNoticeHint:
      'Por ejemplo: «Sistema de uso exclusivo para fines municipales. La actividad queda registrada.»',
    aiNotice: 'Aviso de inteligencia artificial',
    aiNoticeHint: 'Se muestra bajo el campo de mensaje. Vacío: se usa el texto por defecto.',
    preview: 'Vista previa',
    previewText: 'Texto principal de la aplicación con un',
    previewLink: 'enlace',
    previewSecondary: 'Texto secundario: ayudas y metadatos.',
    previewPrimary: 'Guardar',
    previewSecondaryButton: 'Cancelar',
    previewDanger: 'Eliminar',
    previewActive: 'Opción activa',
    previewStates: {
      error: 'Error: no se pudo guardar.',
      exito: 'Guardado correctamente.',
      aviso: 'Aviso: revisa los datos.',
      info: 'Información de ayuda.',
    },
    save: 'Guardar apariencia',
    saving: 'Guardando…',
    saved: 'Apariencia guardada.',
    savedWithWarnings: (n: number) =>
      `Apariencia guardada con ${n === 1 ? '1 aviso' : `${n} avisos`} de contraste.`,
    saveError: 'No se pudo guardar la apariencia.',
    invalidColors: (names: string) => `Corrige el formato de estos colores: ${names}.`,
    reset: 'Restablecer valores por defecto',
    confirmReset:
      '¿Restablecer los valores por defecto? Se perderán los colores, tipos de letra y textos configurados (el logo se conserva).',
  },
  common: {
    loading: 'Cargando…',
  },
  sidebar: {
    label: 'Historial de conversaciones',
    newChat: 'Nueva conversación',
    empty: 'Aún no hay conversaciones.',
    loadError: 'No se pudo cargar el historial.',
    rename: 'Renombrar',
    renameInput: 'Nuevo título',
    delete: 'Eliminar',
    confirmDelete: (title: string) => `¿Eliminar la conversación «${title}»?`,
  },
  chat: {
    newConversation: 'Nueva conversación',
    conversation: 'Conversación',
    aiNotice:
      'Las respuestas las genera un sistema de inteligencia artificial y pueden contener errores. Comprueba la información importante en las fuentes citadas.',
    emptyTitle: '¿En qué puedo ayudarte?',
    emptyHint: 'Escribe una pregunta para empezar una conversación.',
    messages: 'Mensajes',
    you: 'Tú',
    assistant: 'Asistente',
    inputLabel: 'Escribe tu mensaje',
    inputPlaceholder: 'Escribe tu mensaje… (Mayús+Intro para nueva línea)',
    send: 'Enviar',
    suggestions: 'Preguntas sugeridas',
    scope: {
      label: 'Buscar en',
      all: 'Todos los documentos',
      some: (categories: number, documents: number) =>
        [
          categories && (categories === 1 ? '1 categoría' : `${categories} categorías`),
          documents && (documents === 1 ? '1 documento' : `${documents} documentos`),
        ]
          .filter(Boolean)
          .join(' y '),
      documentCount: (count: number) => (count === 1 ? '1 documento' : `${count} documentos`),
      categories: 'Categorías',
      documents: 'Documentos',
      categoriesHint: 'Las categorías no tienen límite: se busca en todos sus documentos.',
      choose: 'Elegir en qué documentos buscar',
      filter: 'Filtrar documentos',
      max: (max: number) => `Puedes elegir hasta ${max} documentos.`,
      clear: 'Buscar en todos',
      close: 'Cerrar',
      remove: (name: string) => `Buscar también fuera de ${name}`,
      selected: 'Se busca solo en',
      loading: 'Cargando documentos…',
      loadError: 'No se pudo cargar la lista de documentos.',
      empty: 'No hay documentos que coincidan.',
      none: 'Todavía no hay documentos.',
      saveError: 'No se pudo guardar en qué documentos buscar.',
      searchedIn: 'Buscado solo en',
      detected: '(nombrado en la pregunta)',
    },
    thinking: 'Pensando…',
    loadError: 'No se pudieron cargar los mensajes.',
    sendError: 'No se pudo enviar el mensaje. Inténtalo de nuevo.',
    rateLimited: 'Has enviado muchos mensajes seguidos. Espera un momento antes de continuar.',
    notFound: 'La conversación no existe.',
    sources: 'Fuentes',
    consultedSources: 'Fuentes consultadas',
    retrievalFailed:
      'No se ha podido consultar la documentación: esta respuesta puede no basarse en los documentos.',
    page: (n: number) => `pág. ${n}`,
    slide: (n: number) => `diap. ${n}`,
    deletedDocument: 'documento eliminado',
    openSource: (label: string) => `Abrir fuente: ${label}`,
  },
} as const
