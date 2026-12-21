import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type {
  AppConfig,
  ConfigChanges,
  ConfigGroup,
  ConfigGroupName,
  ConfigSaveResult,
} from '../../api/config'
import { health, jsonResponse, mockApi, renderApp } from '../../test/utils'

const group = (values: ConfigGroup['values'], patch: Partial<ConfigGroup> = {}): ConfigGroup => ({
  values,
  secret_fields: Object.entries(values)
    .filter(([, v]) => typeof v === 'object' && v !== null)
    .map(([k]) => k),
  reindex_fields: [],
  updated_by: 'env',
  updated_at: '2026-11-20T10:00:00Z',
  ...patch,
})

function appConfig(): AppConfig {
  return {
    groups: {
      general: group({ timezone: 'Europe/Madrid', log_level: 'INFO' }),
      llm: group({
        provider: 'openai',
        base_url: 'http://ia:4000/v1',
        api_key: { configured: true, unreadable: false },
        model: 'llama3.1',
        temperature: 0.2,
        timeout_seconds: 120,
        max_retries: 2,
        context_window_tokens: 0,
        response_reserve_tokens: 1024,
        chars_per_token: 0,
        token_counter: 'estimate',
        tokenizer_url: null,
      }),
      embeddings: group(
        {
          provider: 'openai',
          base_url: null,
          api_key: { configured: false, unreadable: false },
          model: 'bge-m3',
          batch_size: 32,
        },
        { reindex_fields: ['provider', 'model', 'base_url'] },
      ),
      indexing: group(
        {
          upload_max_mb: 50,
          chunk_size_chars: 3000,
          chunk_overlap_chars: 400,
          strip_repeated_lines: true,
          repeated_line_min_ratio: 0.5,
          clean_toc_leaders: true,
          context_prefix: true,
          pdf_headings: true,
          document_summary: false,
          summary_llm_model: null,
        },
        {
          reindex_fields: [
            'chunk_size_chars',
            'chunk_overlap_chars',
            'strip_repeated_lines',
            'repeated_line_min_ratio',
            'clean_toc_leaders',
            'context_prefix',
            'pdf_headings',
            'document_summary',
            'summary_llm_model',
          ],
        },
      ),
      ocr: group({
        enabled: false,
        model: null,
        base_url: null,
        api_key: { configured: false, unreadable: false },
        min_chars: 100,
        max_pages: 200,
        dpi: 150,
      }),
      rag: group(
        {
          enabled: true,
          top_k: 5,
          min_score: 0.3,
          max_context_chars: 12000,
          condense_question: true,
          condense_history_messages: 6,
          toc_score_factor: 0.8,
          scoped_min_score: 0,
          detect_document_names: true,
          detect_category_names: false,
          neighbor_chunks: 0,
          full_document_max_chars: 0,
          locate_sections: true,
          on_retrieval_failure: 'answer',
          no_sources_note: true,
        },
        { updated_by: 'ana', updated_at: '2026-11-20T12:30:00Z' },
      ),
      chat: group({
        history_max_messages: 20,
        max_message_length: 8000,
        welcome_max_length: 2000,
        suggested_question_max_length: 300,
        system_prompt_max_length: 20000,
      }),
      limits: group({ chat_per_minute: 20, login_per_minute: 5 }),
      users: group({
        auth_mode: 'none',
        session_max_age_seconds: 28800,
        ldap_url: 'ldap://localhost:389',
        ldap_start_tls: false,
        ldap_ca_cert: null,
        ldap_timeout_seconds: 10,
        ldap_bind_dn: null,
        ldap_bind_password: { configured: false, unreadable: false },
        ldap_user_base_dn: '',
        ldap_user_filter: '(uid={username})',
        ldap_user_id_attribute: 'uid',
        ldap_display_name_attribute: 'cn',
        ldap_admin_group_dn: null,
        ldap_auditor_group_dn: null,
        ldap_nested_groups: false,
      }),
      audit: group({
        enabled: true,
        schedule: 'daily',
        daily_time: '02:00',
        use_llm: true,
        llm_model: null,
        max_per_run: 500,
        llm_history_days: 7,
        retention_days: 365,
        retrieval_failure_threshold: 10,
        notify_enabled: false,
        notify_min_severity: 'medium',
        notify_to: null,
        smtp_host: null,
        smtp_port: 587,
        smtp_security: 'starttls',
        smtp_username: null,
        smtp_password: { configured: false, unreadable: false },
        smtp_from: null,
      }),
      web: group({
        timeout_seconds: 30,
        allowed_domains: null,
        refresh_enabled: true,
        refresh_interval_hours: 24,
        not_found_limit: 3,
      }),
      tls: group({
        ca_certs: null,
        strict_x509: true,
        proxy_mode: 'environment',
        proxy_url: null,
        proxy_username: null,
        proxy_password: { configured: false, unreadable: false },
        no_proxy: '',
      }),
    },
    providers: { llm: ['openai', 'fake'], embeddings: ['openai', 'local', 'fake'] },
  }
}

interface Sent {
  group: string
  body: ConfigChanges
}

function configApi(overrides: Parameters<typeof mockApi>[0] = {}) {
  const config = appConfig()
  const sent: Sent[] = []
  const api = mockApi({
    'GET /health': health,
    'GET /admin/session': () =>
      jsonResponse({ authenticated: true, username: 'admin', enabled: true }),
    'GET /admin/config': () => jsonResponse(config),
    'PUT /admin/config/*': (init, url) => {
      const name = url.split('/').pop() as ConfigGroupName
      const body = JSON.parse(init!.body as string) as ConfigChanges
      sent.push({ group: name, body })
      const values = { ...config.groups[name].values }
      for (const [key, value] of Object.entries(body)) {
        if (key !== 'clear_secrets' && !config.groups[name].secret_fields.includes(key)) {
          values[key] = value as string | number | boolean | null
        }
      }
      const result: ConfigSaveResult = {
        group: name,
        config: { ...config.groups[name], values, updated_by: 'admin' },
        requires_reindex: false,
        warnings: [],
      }
      return jsonResponse(result)
    },
    ...overrides,
  })
  return { api, sent, config }
}

/** Apartado de la configuración en el que está cada grupo (#160). */
const SECTION_OF: Record<string, string> = {
  'Modelo de lenguaje': 'Inteligencia artificial',
  Embeddings: 'Inteligencia artificial',
  OCR: 'Inteligencia artificial',
  Indexación: 'Documentos',
  'Documentos web': 'Documentos',
  Recuperación: 'Búsqueda y conversación',
  Conversación: 'Búsqueda y conversación',
  Usuarios: 'Acceso y seguridad',
  'Límites de peticiones': 'Acceso y seguridad',
  'Conexiones salientes': 'Acceso y seguridad',
  Auditoría: 'Auditoría',
}

/** Abre el apartado del grupo y devuelve su formulario. */
async function section(title: string) {
  const sections = await screen.findByRole('navigation', { name: 'Apartados de la configuración' })
  await userEvent.click(within(sections).getByRole('link', { name: SECTION_OF[title] }))
  return within(await screen.findByRole('region', { name: title }))
}

describe('ConfigPage', () => {
  it('muestra los grupos por apartados, cada uno con su dirección (#160)', async () => {
    configApi()
    renderApp('/admin/config')

    // Sin apartado, el primero.
    const sections = await screen.findByRole('navigation', {
      name: 'Apartados de la configuración',
    })
    expect(within(sections).getByRole('link', { name: 'Inteligencia artificial' })).toHaveAttribute(
      'aria-current',
      'page',
    )
    expect(await screen.findByRole('region', { name: 'Modelo de lenguaje' })).toBeVisible()
    expect(screen.getByRole('region', { name: 'OCR' })).toBeVisible()
    expect(screen.queryByRole('region', { name: 'Auditoría' })).toBeNull()
    expect(document.title).toMatch(/^Inteligencia artificial · Configuración/)

    await userEvent.click(within(sections).getByRole('link', { name: 'Acceso y seguridad' }))
    expect(await screen.findByRole('region', { name: 'Usuarios' })).toBeVisible()
    expect(screen.getByRole('region', { name: 'Límites de peticiones' })).toBeVisible()
    expect(screen.getByRole('region', { name: 'Conexiones salientes' })).toBeVisible()
    expect(screen.queryByRole('region', { name: 'Modelo de lenguaje' })).toBeNull()
    expect(within(sections).getByRole('link', { name: 'Acceso y seguridad' })).toHaveAttribute(
      'href',
      '/admin/config/acceso',
    )
  })

  it('abre un apartado por su dirección y corrige una que no existe (#160)', async () => {
    configApi()
    const view = renderApp('/admin/config/auditoria')
    expect(await screen.findByRole('region', { name: 'Auditoría' })).toBeVisible()
    expect(screen.queryByRole('region', { name: 'Modelo de lenguaje' })).toBeNull()
    view.unmount()

    renderApp('/admin/config/no-existe')
    expect(await screen.findByRole('region', { name: 'Modelo de lenguaje' })).toBeVisible()
  })

  it('avisa de los cambios sin guardar al cambiar de apartado (#160)', async () => {
    configApi()
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true)
    renderApp('/admin/config')
    const llm = within(await screen.findByRole('region', { name: 'Modelo de lenguaje' }))
    await userEvent.clear(llm.getByLabelText('Modelo'))
    await userEvent.type(llm.getByLabelText('Modelo'), 'otro')
    const sections = screen.getByRole('navigation', { name: 'Apartados de la configuración' })

    // Se queda: el cambio sigue ahí.
    await userEvent.click(within(sections).getByRole('link', { name: 'Documentos' }))
    expect(confirm).toHaveBeenCalledWith(
      'Hay cambios sin guardar en «Modelo de lenguaje». ¿Cambiar de apartado y descartarlos?',
    )
    expect(llm.getByLabelText('Modelo')).toHaveValue('otro')

    // Sale: se descarta.
    await userEvent.click(within(sections).getByRole('link', { name: 'Documentos' }))
    expect(await screen.findByRole('region', { name: 'Indexación' })).toBeVisible()
    await userEvent.click(within(sections).getByRole('link', { name: 'Inteligencia artificial' }))
    const again = within(await screen.findByRole('region', { name: 'Modelo de lenguaje' }))
    expect(again.getByLabelText('Modelo')).toHaveValue('llama3.1')
    // Sin cambios, no se pregunta.
    await userEvent.click(within(sections).getByRole('link', { name: 'Auditoría' }))
    expect(await screen.findByRole('region', { name: 'Auditoría' })).toBeVisible()
    expect(confirm).toHaveBeenCalledTimes(2)
  })

  it('se accede desde la navegación y muestra los grupos', async () => {
    configApi()
    renderApp('/admin/prompt')
    await userEvent.click(await screen.findByRole('link', { name: 'Configuración' }))

    const llm = await section('Modelo de lenguaje')
    expect(llm.getByLabelText('Modelo')).toHaveValue('llama3.1')
    expect(llm.getByLabelText('Temperatura')).toHaveValue(0.2)
    expect(llm.getByLabelText('Proveedor')).toHaveValue('openai')
    // El secreto no se muestra: solo si hay uno guardado.
    expect(llm.getByLabelText('Clave de la API')).toHaveValue('')
    expect(llm.getByText(/Hay una clave guardada/)).toBeInTheDocument()
    expect(llm.getByText('Valores iniciales tomados del fichero .env.')).toBeInTheDocument()
    const rag = await section('Recuperación')
    expect(rag.getByLabelText('Usar los documentos para responder')).toBeChecked()
    expect(rag.getByText(/Guardado por ana/)).toBeInTheDocument()
    expect((await section('Indexación')).getAllByText(/tendrás que reindexar/).length).toBe(8)
    expect(document.title).toMatch(/^Indexación|^Documentos · Configuración/)
  })

  it('muestra el umbral de líneas repetidas solo si se quitan', async () => {
    configApi()
    renderApp('/admin/config')

    const indexing = await section('Indexación')
    const ratio = 'Proporción de páginas en que se repiten (0-1)'
    expect(indexing.getByLabelText(ratio)).toHaveValue(0.5)
    await userEvent.click(
      indexing.getByLabelText('Quitar encabezados y pies repetidos en las páginas de los PDF'),
    )
    expect(indexing.queryByLabelText(ratio)).not.toBeInTheDocument()
  })

  it('guarda solo el grupo editado', async () => {
    const { sent } = configApi()
    renderApp('/admin/config')
    const rag = await section('Recuperación')
    const save = rag.getByRole('button', { name: 'Guardar' })
    expect(save).toBeDisabled()

    await userEvent.clear(rag.getByLabelText('Fragmentos por pregunta (top-k)'))
    await userEvent.type(rag.getByLabelText('Fragmentos por pregunta (top-k)'), '8')
    await userEvent.click(rag.getByLabelText(/Reformular las preguntas/))
    await userEvent.click(save)

    expect(await rag.findByText('Cambios guardados.')).toBeInTheDocument()
    expect(sent).toEqual([
      {
        group: 'rag',
        body: {
          enabled: true,
          top_k: 8,
          min_score: 0.3,
          max_context_chars: 12000,
          condense_question: false,
          condense_history_messages: 6,
          toc_score_factor: 0.8,
          scoped_min_score: 0,
          detect_document_names: true,
          detect_category_names: false,
          neighbor_chunks: 0,
          full_document_max_chars: 0,
          locate_sections: true,
          on_retrieval_failure: 'answer',
          no_sources_note: true,
        },
      },
    ])
    expect(rag.getByLabelText('Fragmentos por pregunta (top-k)')).toHaveValue(8)
    expect(save).toBeDisabled()
  })

  it('elige qué hacer si no se puede consultar la documentación', async () => {
    const { sent } = configApi()
    renderApp('/admin/config')
    const rag = await section('Recuperación')
    const policy = rag.getByLabelText('Si no se puede consultar la documentación')
    expect(policy).toHaveValue('answer')
    expect(
      rag.getByRole('option', { name: 'Responder sin documentación, con un aviso' }),
    ).toBeInTheDocument()

    await userEvent.selectOptions(policy, 'refuse')
    await userEvent.click(rag.getByRole('button', { name: 'Guardar' }))

    expect(await rag.findByText('Cambios guardados.')).toBeInTheDocument()
    expect(sent[0].body.on_retrieval_failure).toBe('refuse')
  })

  it('guarda los certificados de confianza y la comprobación estricta', async () => {
    const { sent } = configApi()
    renderApp('/admin/config')
    const tls = await section('Conexiones salientes')
    const strict = tls.getByLabelText('Comprobación X.509 estricta')
    expect(strict).toBeChecked()
    expect(tls.getByText(/Authority Key Identifier/)).toBeInTheDocument()

    const pem = '-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----'
    await userEvent.type(tls.getByLabelText('Certificados de confianza (PEM)'), pem)
    await userEvent.click(strict)
    await userEvent.click(tls.getByRole('button', { name: 'Guardar' }))

    expect(await tls.findByText('Cambios guardados.')).toBeInTheDocument()
    expect(sent).toEqual([
      { group: 'tls', body: { ca_certs: pem, strict_x509: false, proxy_mode: 'environment' } },
    ])
  })

  it('resume cada documento con el modelo, con el contexto activado (#64)', async () => {
    const { sent } = configApi()
    renderApp('/admin/config')
    const indexing = await section('Indexación')
    const summary = indexing.getByLabelText('Resumir cada documento con el modelo de lenguaje')
    const model = 'Modelo para los resúmenes'
    expect(summary).not.toBeChecked()
    expect(indexing.queryByLabelText(model)).toBeNull()

    await userEvent.click(summary)
    await userEvent.type(indexing.getByLabelText(model), 'qwen-mini')
    await userEvent.click(indexing.getByRole('button', { name: 'Guardar' }))
    expect(sent[0].body).toMatchObject({ document_summary: true, summary_llm_model: 'qwen-mini' })

    // Sin el contexto en los vectores, el resumen no se usa: no se muestra.
    await userEvent.click(
      indexing.getByLabelText(/Añadir el título, el fichero, la categoría y la sección/),
    )
    expect(indexing.queryByLabelText('Resumir cada documento con el modelo de lenguaje')).toBeNull()
  })

  it('caracteres por token, automáticos o fijos, con la ventana configurada', async () => {
    const { sent } = configApi()
    renderApp('/admin/config')
    const llm = await section('Modelo de lenguaje')
    const label = 'Caracteres por token (0 = automático)'
    expect(llm.queryByLabelText(label)).toBeNull()

    await userEvent.clear(llm.getByLabelText('Ventana de contexto (tokens)'))
    await userEvent.type(llm.getByLabelText('Ventana de contexto (tokens)'), '8192')
    const chars = llm.getByLabelText(label)
    expect(chars).toHaveValue(0)
    await userEvent.clear(chars)
    await userEvent.type(chars, '2.8')
    await userEvent.click(llm.getByRole('button', { name: 'Guardar' }))

    expect(await llm.findByText('Cambios guardados.')).toBeInTheDocument()
    expect(sent[0].body).toMatchObject({ context_window_tokens: 8192, chars_per_token: 2.8 })
  })

  it('cuenta el prompt con el tokenizador de vLLM (#104)', async () => {
    const { sent } = configApi()
    renderApp('/admin/config')
    const llm = await section('Modelo de lenguaje')
    const url = 'URL del servidor vLLM (tokenizador)'
    expect(llm.queryByLabelText('Tamaño del prompt')).toBeNull()

    await userEvent.clear(llm.getByLabelText('Ventana de contexto (tokens)'))
    await userEvent.type(llm.getByLabelText('Ventana de contexto (tokens)'), '8192')
    const counter = llm.getByLabelText('Tamaño del prompt')
    expect(counter).toHaveValue('estimate')
    expect(llm.queryByLabelText(url)).toBeNull()
    await userEvent.selectOptions(counter, 'vllm')
    await userEvent.type(llm.getByLabelText(url), 'http://vllm:8000')
    await userEvent.click(llm.getByRole('button', { name: 'Guardar' }))

    expect(await llm.findByText('Cambios guardados.')).toBeInTheDocument()
    expect(sent[0].body).toMatchObject({
      token_counter: 'vllm',
      tokenizer_url: 'http://vllm:8000',
    })
  })

  it('valida los campos antes de enviar', async () => {
    const { sent } = configApi()
    renderApp('/admin/config')
    const rag = await section('Recuperación')
    const minScore = rag.getByLabelText('Puntuación mínima (0-1)')

    await userEvent.clear(minScore)
    await userEvent.type(minScore, '1.5')
    await userEvent.click(rag.getByRole('button', { name: 'Guardar' }))

    expect(await rag.findByText('Debe estar entre 0 y 1.')).toBeInTheDocument()
    expect(minScore).toHaveAttribute('aria-invalid', 'true')
    expect(rag.getByRole('alert')).toHaveTextContent('Revisa los campos marcados.')
    const topK = rag.getByLabelText('Fragmentos por pregunta (top-k)')
    await userEvent.clear(topK)
    expect(await rag.findByText('Obligatorio.')).toBeInTheDocument()
    await userEvent.type(topK, '2.5')
    expect(await rag.findByText('Debe ser un número entero.')).toBeInTheDocument()
    expect(sent).toEqual([])
  })

  it('cambia, conserva o quita los secretos', async () => {
    const { sent } = configApi()
    renderApp('/admin/config')
    const llm = await section('Modelo de lenguaje')

    await userEvent.type(llm.getByLabelText('Clave de la API'), 'sk-nueva')
    await userEvent.click(llm.getByRole('button', { name: 'Guardar' }))
    await llm.findByText('Cambios guardados.')
    expect(sent[0].body.api_key).toBe('sk-nueva')
    expect(llm.getByLabelText('Clave de la API')).toHaveValue('')

    await userEvent.clear(llm.getByLabelText('Modelo'))
    await userEvent.type(llm.getByLabelText('Modelo'), 'otro')
    await userEvent.click(llm.getByRole('button', { name: 'Guardar' }))
    await waitFor(() => expect(sent).toHaveLength(2))
    expect(sent[1].body).not.toHaveProperty('api_key')

    await userEvent.click(llm.getByLabelText('Quitar la clave guardada'))
    expect(llm.getByLabelText('Clave de la API')).toBeDisabled()
    await userEvent.click(llm.getByRole('button', { name: 'Guardar' }))
    await waitFor(() => expect(sent).toHaveLength(3))
    expect(sent[2].body.clear_secrets).toEqual(['api_key'])
  })

  it('oculta la URL y la clave con proveedores sin servidor', async () => {
    const { sent } = configApi()
    renderApp('/admin/config')
    const embeddings = await section('Embeddings')
    expect(embeddings.getByLabelText('URL del servidor')).toHaveValue('')
    expect(embeddings.getByText(/Sin clave propia se usa la del modelo/)).toBeInTheDocument()

    await userEvent.selectOptions(embeddings.getByLabelText('Proveedor'), 'local')
    expect(embeddings.queryByLabelText('URL del servidor')).toBeNull()
    expect(embeddings.queryByLabelText('Clave de la API')).toBeNull()
    await userEvent.click(embeddings.getByRole('button', { name: 'Guardar' }))

    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0].body).toEqual({ provider: 'local', model: 'bge-m3', batch_size: 32 })
  })

  it('ofrece reindexar si el cambio lo requiere', async () => {
    let reindexed = false
    configApi({
      'PUT /admin/config/indexing': () =>
        jsonResponse({
          group: 'indexing',
          config: appConfig().groups.indexing,
          requires_reindex: true,
          warnings: ['Los documentos se indexaron con la configuración anterior.'],
        }),
      'POST /admin/documents/reindex?all_chatbots=true': () => {
        reindexed = true
        return jsonResponse({ scheduled: 3 }, 202)
      },
    })
    renderApp('/admin/config')
    const indexing = await section('Indexación')

    await userEvent.clear(indexing.getByLabelText('Tamaño de fragmento (caracteres)'))
    await userEvent.type(indexing.getByLabelText('Tamaño de fragmento (caracteres)'), '1500')
    await userEvent.click(indexing.getByRole('button', { name: 'Guardar' }))

    expect(
      await indexing.findByText('Los documentos se indexaron con la configuración anterior.'),
    ).toBeInTheDocument()
    await userEvent.click(indexing.getByRole('button', { name: 'Reindexar todo ahora' }))
    expect(await indexing.findByText(/Reindexación iniciada \(3 documentos\)/)).toBeInTheDocument()
    expect(reindexed).toBe(true)
  })

  it('muestra el motivo de un error al guardar', async () => {
    configApi({
      'PUT /admin/config/embeddings': () =>
        jsonResponse({ detail: 'Hay 2 documentos pendientes de indexar' }, 409),
    })
    renderApp('/admin/config')
    const embeddings = await section('Embeddings')

    await userEvent.clear(embeddings.getByLabelText('Modelo'))
    await userEvent.type(embeddings.getByLabelText('Modelo'), 'otro')
    await userEvent.click(embeddings.getByRole('button', { name: 'Guardar' }))

    expect(await embeddings.findByRole('alert')).toHaveTextContent(
      'Hay 2 documentos pendientes de indexar',
    )
  })

  it('prueba la conexión con los valores del formulario', async () => {
    const tested: ConfigChanges[] = []
    configApi({
      'POST /admin/config/llm/test': (init) => {
        tested.push(JSON.parse(init!.body as string) as ConfigChanges)
        return jsonResponse({ ok: false, detail: 'No se pudo conectar con el modelo.' })
      },
      'POST /admin/config/embeddings/test': () =>
        jsonResponse({ ok: true, detail: 'Vectores de 1024 dimensiones' }),
    })
    renderApp('/admin/config')
    const llm = await section('Modelo de lenguaje')

    await userEvent.clear(llm.getByLabelText('URL del servidor'))
    await userEvent.type(llm.getByLabelText('URL del servidor'), 'http://otro/v1')
    await userEvent.click(llm.getByRole('button', { name: 'Probar conexión' }))

    expect(await llm.findByText('No se pudo conectar con el modelo.')).toHaveClass('text-error')
    expect(tested[0].base_url).toBe('http://otro/v1')
    const embeddings = await section('Embeddings')
    await userEvent.click(embeddings.getByRole('button', { name: 'Probar conexión' }))
    expect(await embeddings.findByText('Vectores de 1024 dimensiones')).toHaveClass('text-exito')
    // La URL del modelo sigue editada: se confirma que se descarta al cambiar de apartado.
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const indexing = await section('Indexación')
    expect(indexing.queryByRole('button', { name: 'Probar conexión' })).toBeNull()
  })

  it('activa el OCR, prueba el modelo y guarda (#142)', async () => {
    const tested: ConfigChanges[] = []
    const { sent } = configApi({
      'POST /admin/config/ocr/test': (init) => {
        tested.push(JSON.parse(init!.body as string) as ConfigChanges)
        return jsonResponse({
          ok: true,
          detail: 'El modelo «qwen-vl» reconoce en la página de prueba: «Prueba de OCR»',
        })
      },
    })
    renderApp('/admin/config')
    const ocr = await section('OCR')

    // Sin activar, solo se ve la casilla.
    const enabled = ocr.getByLabelText(
      'Reconocer el texto de las páginas escaneadas y de las imágenes',
    )
    expect(enabled).not.toBeChecked()
    expect(ocr.queryByLabelText('Modelo con visión')).toBeNull()
    await userEvent.click(enabled)
    // Sin lista de modelos (no hay servidor en la prueba), se escribe el nombre.
    expect(ocr.getByLabelText('Modelo con visión')).toHaveAccessibleDescription(
      /Debe admitir imágenes\. Vacío: el modelo del chat\.$/,
    )
    expect(ocr.getByLabelText('Páginas con menos caracteres de texto que')).toHaveValue(100)
    await userEvent.type(ocr.getByLabelText('Modelo con visión'), 'qwen-vl')
    await userEvent.clear(ocr.getByLabelText('Resolución de las páginas (ppp)'))
    await userEvent.type(ocr.getByLabelText('Resolución de las páginas (ppp)'), '200')

    await userEvent.click(ocr.getByRole('button', { name: 'Probar conexión' }))
    expect(await ocr.findByText(/reconoce en la página de prueba/)).toHaveClass('text-exito')
    expect(tested[0]).toMatchObject({ enabled: true, model: 'qwen-vl', dpi: 200 })

    await userEvent.click(ocr.getByRole('button', { name: 'Guardar' }))
    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0]).toMatchObject({
      group: 'ocr',
      body: { enabled: true, model: 'qwen-vl', dpi: 200 },
    })
  })

  it('envía un correo de prueba con los valores del formulario (#162)', async () => {
    const tested: ConfigChanges[] = []
    const { sent } = configApi({
      'POST /admin/config/audit/test': (init) => {
        tested.push(JSON.parse(init!.body as string) as ConfigChanges)
        return jsonResponse({ ok: true, detail: 'Correo de prueba enviado a a@ejemplo.org.' })
      },
    })
    renderApp('/admin/config')
    const audit = await section('Auditoría')

    expect(audit.queryByRole('button', { name: 'Probar conexión' })).toBeNull()
    await userEvent.click(audit.getByRole('button', { name: 'Enviar correo de prueba' }))

    expect(await audit.findByText('Correo de prueba enviado a a@ejemplo.org.')).toHaveClass(
      'text-exito',
    )
    expect(tested[0]).toMatchObject({ enabled: true })
    expect(sent).toHaveLength(0) // probar no guarda
  })

  it('prueba una dirección con los valores del formulario (#162)', async () => {
    const tested: Record<string, unknown>[] = []
    configApi({
      'POST /admin/config/web/test': (init) => {
        tested.push(JSON.parse(init!.body as string) as Record<string, unknown>)
        return jsonResponse({
          ok: false,
          detail: 'El dominio intranet.ejemplo.org no está entre los permitidos',
        })
      },
    })
    renderApp('/admin/config')
    const web = await section('Documentos web')
    const button = web.getByRole('button', { name: 'Probar la dirección' })
    expect(button).toBeDisabled()
    expect(web.queryByRole('button', { name: 'Probar conexión' })).toBeNull()

    const url = web.getByRole('textbox', { name: 'Dirección que se prueba' })
    expect(url).toHaveAccessibleDescription(/sin guardar nada/)
    await userEvent.type(url, ' https://intranet.ejemplo.org/normas ')
    await userEvent.click(button)

    expect(
      await web.findByText('El dominio intranet.ejemplo.org no está entre los permitidos'),
    ).toHaveClass('text-error')
    expect(tested[0]).toMatchObject({ test_url: 'https://intranet.ejemplo.org/normas' })
  })

  it('configura el proxy de salida y prueba una conexión (#161)', async () => {
    const tested: Record<string, unknown>[] = []
    const { sent } = configApi({
      'POST /admin/config/tls/test': (init) => {
        tested.push(JSON.parse(init!.body as string) as Record<string, unknown>)
        return jsonResponse({
          ok: true,
          detail: 'Conectado con intranet:443 a través del proxy http://proxy:3128',
        })
      },
    })
    renderApp('/admin/config')
    const tls = await section('Conexiones salientes')

    // Del entorno (por defecto): sin campos del proxy.
    const mode = tls.getByRole('combobox', { name: 'Proxy de salida' })
    expect(mode).toHaveValue('environment')
    expect(within(mode).getByRole('option', { name: 'Sin proxy' })).toBeInTheDocument()
    expect(tls.queryByLabelText('Dirección del proxy')).toBeNull()
    await userEvent.selectOptions(mode, 'manual')
    await userEvent.type(tls.getByLabelText('Dirección del proxy'), 'http://proxy:3128')
    await userEvent.type(tls.getByLabelText('Usuario del proxy'), 'chatbot')
    await userEvent.type(tls.getByLabelText('Contraseña del proxy'), 'secreto')
    await userEvent.type(tls.getByLabelText('Sin proxy para'), 'vllm.ejemplo.org')

    await userEvent.type(
      tls.getByRole('textbox', { name: 'Dirección que se prueba' }),
      'https://intranet/',
    )
    await userEvent.click(tls.getByRole('button', { name: 'Probar la conexión' }))
    expect(await tls.findByText(/a través del proxy http:\/\/proxy:3128/)).toHaveClass('text-exito')
    expect(tested[0]).toMatchObject({
      test_url: 'https://intranet/',
      proxy_mode: 'manual',
      proxy_url: 'http://proxy:3128',
      proxy_username: 'chatbot',
      proxy_password: 'secreto',
      no_proxy: 'vllm.ejemplo.org',
    })

    await userEvent.click(tls.getByRole('button', { name: 'Guardar' }))
    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0].body).toMatchObject({ proxy_mode: 'manual', proxy_url: 'http://proxy:3128' })
  })

  it('Intro en un campo de prueba prueba, sin guardar ni perder lo escrito', async () => {
    const tested: Record<string, unknown>[] = []
    const { sent } = configApi({
      'POST /admin/config/users/test': (init) => {
        tested.push(JSON.parse(init!.body as string) as Record<string, unknown>)
        return jsonResponse({ ok: false, detail: 'No se puede conectar con el directorio' })
      },
      'POST /admin/config/web/test': (init) => {
        tested.push(JSON.parse(init!.body as string) as Record<string, unknown>)
        return jsonResponse({ ok: true, detail: 'Se puede añadir: página web «A»' })
      },
    })
    renderApp('/admin/config')

    // Usuarios: con la contraseña de la cuenta de servicio recién escrita.
    const users = await section('Usuarios')
    await userEvent.selectOptions(users.getByLabelText('Acceso al chat'), 'ldap')
    await userEvent.clear(users.getByLabelText('URL del directorio'))
    await userEvent.type(users.getByLabelText('URL del directorio'), 'ldaps://dc:636')
    await userEvent.type(users.getByLabelText('Base de búsqueda de usuarios'), 'ou=people,dc=x')
    await userEvent.type(users.getByLabelText('Contraseña de la cuenta de servicio'), 'clave')
    await userEvent.type(users.getByLabelText('Usuario de prueba'), 'ana')
    await userEvent.type(users.getByLabelText('Contraseña de prueba'), 'secreta{Enter}')

    expect(await users.findByText('No se puede conectar con el directorio')).toBeVisible()
    expect(tested[0]).toMatchObject({
      auth_mode: 'ldap',
      ldap_bind_password: 'clave',
      test_username: 'ana',
      test_password: 'secreta',
    })
    expect(sent).toHaveLength(0)
    expect(users.getByLabelText('Contraseña de la cuenta de servicio')).toHaveValue('clave')
    expect(users.getByLabelText('Base de búsqueda de usuarios')).toHaveValue('ou=people,dc=x')
    expect(users.getByLabelText('Contraseña de prueba')).toHaveValue('secreta')

    // Documentos web: Intro en la dirección.
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const web = await section('Documentos web')
    await userEvent.type(
      web.getByRole('textbox', { name: 'Dirección que se prueba' }),
      'https://intranet/a{Enter}',
    )
    expect(await web.findByText('Se puede añadir: página web «A»')).toBeVisible()
    expect(tested[1]).toMatchObject({ test_url: 'https://intranet/a' })
    expect(sent).toHaveLength(0)
    // Sin dirección, Intro no hace nada.
    await userEvent.clear(web.getByRole('textbox', { name: 'Dirección que se prueba' }))
    await userEvent.type(web.getByRole('textbox', { name: 'Dirección que se prueba' }), '{Enter}')
    expect(tested).toHaveLength(2)
    expect(sent).toHaveLength(0)
  })

  it('zona horaria y nivel de log en «General» (#164)', async () => {
    const { sent } = configApi()
    renderApp('/admin/config/general')
    const general = within(await screen.findByRole('region', { name: 'General' }))

    expect(general.getByLabelText('Zona horaria')).toHaveValue('Europe/Madrid')
    const level = general.getByRole('combobox', { name: 'Nivel de log' })
    expect(within(level).getByRole('option', { name: 'DEBUG (todo)' })).toBeInTheDocument()
    await userEvent.clear(general.getByLabelText('Zona horaria'))
    await userEvent.type(general.getByLabelText('Zona horaria'), 'Atlantic/Canary')
    await userEvent.selectOptions(level, 'DEBUG')
    await userEvent.click(general.getByRole('button', { name: 'Guardar' }))

    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0]).toEqual({
      group: 'general',
      body: { timezone: 'Atlantic/Canary', log_level: 'DEBUG' },
    })
  })

  it('la cuenta local cambia su contraseña (#164)', async () => {
    let body: unknown
    configApi({
      'GET /admin/session': () =>
        jsonResponse({ authenticated: true, username: 'admin', enabled: true, is_local: true }),
      'PUT /admin/password': (init) => {
        body = JSON.parse(init!.body as string)
        return jsonResponse(null, 204)
      },
    })
    renderApp('/admin/config/acceso')
    const form = within(
      await screen.findByRole('region', { name: 'Contraseña de la cuenta local' }),
    )
    expect(form.getByLabelText('Contraseña nueva')).toHaveAccessibleDescription(
      'Al menos 12 caracteres.',
    )

    await userEvent.type(form.getByLabelText('Contraseña actual'), 'secreto')
    await userEvent.type(form.getByLabelText('Contraseña nueva'), 'nueva-contraseña-1')
    await userEvent.type(form.getByLabelText('Repite la contraseña nueva'), 'otra-cosa')
    await userEvent.click(form.getByRole('button', { name: 'Cambiar la contraseña' }))
    expect(form.getByRole('alert')).toHaveTextContent('Las contraseñas nuevas no coinciden.')
    expect(body).toBeUndefined()

    await userEvent.clear(form.getByLabelText('Repite la contraseña nueva'))
    await userEvent.type(form.getByLabelText('Repite la contraseña nueva'), 'nueva-contraseña-1')
    await userEvent.click(form.getByRole('button', { name: 'Cambiar la contraseña' }))
    expect(await form.findByText(/Contraseña cambiada/)).toBeVisible()
    expect(body).toEqual({ current_password: 'secreto', new_password: 'nueva-contraseña-1' })
    expect(form.getByLabelText('Contraseña actual')).toHaveValue('')
  })

  it('el cambio de contraseña muestra el error y no aparece sin cuenta local', async () => {
    configApi({
      'GET /admin/session': () =>
        jsonResponse({ authenticated: true, username: 'admin', enabled: true, is_local: true }),
      'PUT /admin/password': () =>
        jsonResponse({ detail: 'La contraseña actual no es correcta' }, 403),
    })
    const view = renderApp('/admin/config/acceso')
    const form = within(
      await screen.findByRole('region', { name: 'Contraseña de la cuenta local' }),
    )
    await userEvent.type(form.getByLabelText('Contraseña actual'), 'mal')
    await userEvent.type(form.getByLabelText('Contraseña nueva'), 'nueva-contraseña-1')
    await userEvent.type(form.getByLabelText('Repite la contraseña nueva'), 'nueva-contraseña-1')
    await userEvent.click(form.getByRole('button', { name: 'Cambiar la contraseña' }))
    expect(await form.findByRole('alert')).toHaveTextContent('La contraseña actual no es correcta')
    view.unmount()

    configApi()
    renderApp('/admin/config/acceso')
    expect(await screen.findByRole('region', { name: 'Usuarios' })).toBeVisible()
    expect(screen.queryByRole('region', { name: 'Contraseña de la cuenta local' })).toBeNull()
  })

  it('avisa si un secreto guardado no se puede descifrar', async () => {
    const config = appConfig()
    config.groups.llm.values.api_key = { configured: true, unreadable: true }
    configApi({ 'GET /admin/config': () => jsonResponse(config) })
    renderApp('/admin/config')

    expect(
      (await section('Modelo de lenguaje')).getByText(/no se puede descifrar/),
    ).toBeInTheDocument()
  })

  it('muestra los proveedores disponibles y conserva el guardado', async () => {
    const config = appConfig()
    config.groups.llm.values.provider = 'fake'
    config.providers.llm = ['openai']
    configApi({ 'GET /admin/config': () => jsonResponse(config) })
    renderApp('/admin/config')
    const select = (await section('Modelo de lenguaje')).getByLabelText('Proveedor')

    expect(select).toHaveValue('fake')
    expect(
      within(select)
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['Simulado (solo pruebas)', 'Servidor compatible con la API de OpenAI'])
  })

  it('configura el acceso con LDAP', async () => {
    const tested: ConfigChanges[] = []
    const { sent } = configApi({
      'POST /admin/config/users/test': (init) => {
        tested.push(JSON.parse(init!.body as string) as ConfigChanges)
        return jsonResponse({ ok: true, detail: 'Usuario «ana» válido; es administrador' })
      },
    })
    renderApp('/admin/config')
    const users = await section('Usuarios')
    // Sin LDAP solo se elige el modo.
    expect(users.queryByLabelText('URL del directorio')).toBeNull()
    expect(users.queryByText('Probar con un usuario (opcional)')).toBeNull()

    await userEvent.selectOptions(users.getByLabelText('Acceso al chat'), 'ldap')
    await userEvent.clear(users.getByLabelText('URL del directorio'))
    await userEvent.type(users.getByLabelText('URL del directorio'), 'ldaps://dc:636')
    await userEvent.click(users.getByRole('button', { name: 'Guardar' }))
    expect(await users.findByText('Obligatorio.')).toBeInTheDocument()
    expect(sent).toEqual([])

    await userEvent.type(users.getByLabelText('Base de búsqueda de usuarios'), 'ou=people,dc=x')
    await userEvent.type(users.getByLabelText('Contraseña de la cuenta de servicio'), 'clave')
    await userEvent.type(users.getByLabelText('Usuario de prueba'), 'ana')
    await userEvent.type(users.getByLabelText('Contraseña de prueba'), 'secreta')
    await userEvent.click(users.getByRole('button', { name: 'Probar conexión' }))
    expect(await users.findByText('Usuario «ana» válido; es administrador')).toBeInTheDocument()
    expect(tested[0]).toMatchObject({
      auth_mode: 'ldap',
      ldap_url: 'ldaps://dc:636',
      ldap_bind_password: 'clave',
      test_username: 'ana',
      test_password: 'secreta',
    })

    await userEvent.click(users.getByRole('button', { name: 'Guardar' }))
    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0].body).toMatchObject({
      auth_mode: 'ldap',
      ldap_user_base_dn: 'ou=people,dc=x',
      ldap_ca_cert: null,
      ldap_bind_dn: null,
      ldap_nested_groups: false,
    })
    expect(sent[0].body).not.toHaveProperty('test_username')
  })

  it('configura el umbral de la alerta por preguntas sin documentación', async () => {
    const { sent } = configApi()
    renderApp('/admin/config')
    const audit = await section('Auditoría')
    const threshold = audit.getByLabelText('Alerta por preguntas sin documentación')
    expect(threshold).toHaveValue(10)

    await userEvent.clear(threshold)
    await userEvent.type(threshold, '0')
    await userEvent.click(audit.getByRole('button', { name: 'Guardar' }))

    expect(await audit.findByText('Cambios guardados.')).toBeInTheDocument()
    expect(sent[0].body.retrieval_failure_threshold).toBe(0)
  })

  it('muestra un error si no se puede cargar', async () => {
    configApi({ 'GET /admin/config': () => jsonResponse({ detail: 'x' }, 500) })
    renderApp('/admin/config')

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'No se pudo cargar la configuración.',
    )
  })
})

describe('Selector de modelos', () => {
  const models = (names: string[], detail: string | null = null) =>
    jsonResponse({ models: names, server: 'http://ia:4000/v1', detail })

  it('elige el modelo entre los del servidor o escribe otro', async () => {
    const asked: ConfigChanges[] = []
    const { sent } = configApi({
      'POST /admin/config/llm/models': (init) => {
        asked.push(JSON.parse(init!.body as string) as ConfigChanges)
        return models(['llama3.1', 'qwen3', 'bge-m3'])
      },
      'POST /admin/config/embeddings/models': () => models(['bge-m3']),
      'POST /admin/config/ocr/models': () => models(['bge-m3']),
    })
    renderApp('/admin/config')
    const llm = await section('Modelo de lenguaje')

    const select = await llm.findByRole('combobox', { name: 'Modelo' })
    expect(select).toHaveValue('llama3.1')
    expect(select).toHaveAccessibleDescription(/3 modelos en el servidor\./)
    expect(
      within(select)
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['llama3.1', 'qwen3', 'bge-m3', 'Otro (escribir el nombre)…'])
    await userEvent.selectOptions(select, 'qwen3')

    // «Otro»: un campo de texto con el foco, y se puede volver a la lista.
    await userEvent.selectOptions(select, 'Otro (escribir el nombre)…')
    const input = llm.getByRole('textbox', { name: 'Modelo' })
    expect(input).toHaveFocus()
    expect(input).toHaveValue('qwen3')
    await userEvent.clear(input)
    await userEvent.type(input, 'mistral')
    await userEvent.click(llm.getByRole('button', { name: 'Elegir de la lista' }))
    const back = llm.getByRole('combobox', { name: 'Modelo' })
    expect(back).toHaveValue('mistral')
    expect(within(back).getByRole('option', { name: 'mistral (no está en el servidor)' })).toBe(
      within(back).getAllByRole('option')[0],
    )
    expect(back).toHaveAccessibleDescription(/«mistral» no está en la lista del servidor/)

    // La lista se vuelve a pedir con la URL escrita, sin guardarla.
    await userEvent.clear(llm.getByLabelText('URL del servidor'))
    await userEvent.type(llm.getByLabelText('URL del servidor'), 'http://otro/v1')
    await userEvent.click(llm.getByRole('button', { name: 'Actualizar la lista' }))
    await waitFor(() => expect(asked).toHaveLength(2))
    expect(asked[1].base_url).toBe('http://otro/v1')
    expect(sent).toEqual([])

    await userEvent.click(llm.getByRole('button', { name: 'Guardar' }))
    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0].body.model).toBe('mistral')
  })

  it('los modelos opcionales pueden quedar en el del chat', async () => {
    const { sent } = configApi({
      'POST /admin/config/*': (_init, url) =>
        url.endsWith('/models') ? models(['llama3.1', 'qwen2.5-vl']) : jsonResponse({}, 404),
    })
    renderApp('/admin/config')
    const ocr = await section('OCR')
    await userEvent.click(
      ocr.getByLabelText('Reconocer el texto de las páginas escaneadas y de las imágenes'),
    )

    const select = await ocr.findByRole('combobox', { name: 'Modelo con visión' })
    expect(select).toHaveValue('')
    expect(within(select).getAllByRole('option')[0]).toHaveTextContent('El mismo que el chat')
    await userEvent.selectOptions(select, 'qwen2.5-vl')
    await userEvent.click(ocr.getByRole('button', { name: 'Guardar' }))
    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0].body.model).toBe('qwen2.5-vl')
  })

  it('sin lista, se escribe el nombre y se explica por qué', async () => {
    configApi({
      'POST /admin/config/llm/models': () => models([], 'El servidor responde 401.'),
    })
    renderApp('/admin/config')
    const llm = await section('Modelo de lenguaje')

    const input = await llm.findByRole('textbox', { name: 'Modelo' })
    await waitFor(() =>
      expect(input).toHaveAccessibleDescription(
        /No se ha podido obtener la lista de modelos: El servidor responde 401\. Escribe/,
      ),
    )
    expect(input).toHaveValue('llama3.1')
  })
})

describe('Historial, exportar e importar (#165)', () => {
  const versions = [
    {
      id: 3,
      created_by: 'ana',
      created_at: '2026-12-20T10:00:00Z',
      values: { model: 'llama3.1', temperature: 0.2 },
    },
    {
      id: 2,
      created_by: 'admin',
      created_at: '2026-12-19T10:00:00Z',
      values: { model: 'llama3', temperature: 0.2 },
    },
    {
      id: 1,
      created_by: 'env',
      created_at: '2026-12-18T10:00:00Z',
      values: { model: 'llama3', temperature: 0.7 },
    },
  ]

  it('muestra qué cambió en cada versión y restaura una', async () => {
    const restored: string[] = []
    const { config } = configApi({
      'GET /admin/config/llm/history': () => jsonResponse(versions),
      'POST /admin/config/llm/history/2/restore': (_init, url) => {
        restored.push(url)
        const result: ConfigSaveResult = {
          group: 'llm',
          config: {
            ...config.groups.llm,
            values: { ...config.groups.llm.values, model: 'llama3' },
          },
          requires_reindex: false,
          warnings: [],
        }
        return jsonResponse(result)
      },
    })
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
    renderApp('/admin/config')
    const form = await section('Modelo de lenguaje')

    await userEvent.click(form.getByRole('button', { name: 'Historial' }))

    const history = within(await form.findByRole('region', { name: 'Historial de cambios' }))
    const items = await history.findAllByRole('listitem')
    expect(history.getByText('Vigente')).toBeVisible()
    expect(history.getByText('Primera versión guardada.')).toBeVisible()
    // Cada versión, comparada con la anterior.
    expect(items[0]).toHaveTextContent('Modelo: llama3 → llama3.1')
    expect(items[0]).not.toHaveTextContent('Temperatura')
    expect(history.getByText(/Temperatura/).closest('li')).toHaveTextContent('0.7 → 0.2')
    // La vigente no se restaura.
    expect(history.getAllByRole('button', { name: 'Restaurar' })).toHaveLength(2)

    await userEvent.click(history.getAllByRole('button', { name: 'Restaurar' })[0])

    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('¿Volver «Modelo de lenguaje»'))
    await waitFor(() => expect(restored).toHaveLength(1))
    expect(await form.findByText('Cambios guardados.')).toBeVisible()
    expect(form.getByLabelText('Modelo')).toHaveValue('llama3')
  })

  it('exporta con o sin la apariencia', async () => {
    configApi()
    renderApp('/admin/config/general')
    const transfer = within(await screen.findByRole('region', { name: 'Exportar e importar' }))
    const link = transfer.getByRole('link', { name: 'Exportar la configuración' })

    expect(link).toHaveAttribute('href', '/api/v1/admin/config/export?appearance=true&logo=true')
    await userEvent.click(transfer.getByLabelText('Incluir la apariencia y el logo'))
    expect(link).toHaveAttribute('href', '/api/v1/admin/config/export?appearance=false&logo=false')
  })

  it('importa los apartados elegidos tras ver las diferencias', async () => {
    const file = { format: 'chatbot-rag-config', format_version: 1, groups: {} }
    const imported: unknown[] = []
    configApi({
      'POST /admin/config/import/preview': () =>
        jsonResponse({
          groups: {
            llm: {
              changes: [{ field: 'model', current: 'llama3.1', new: 'qwen3' }],
              ignored: ['api_key'],
              requires_reindex: false,
              error: null,
            },
            embeddings: {
              changes: [{ field: 'model', current: 'bge-m3', new: 'e5' }],
              ignored: [],
              requires_reindex: true,
              error: null,
            },
            rag: {
              changes: [],
              ignored: [],
              requires_reindex: false,
              error: 'top_k: debe ser como máximo 50',
            },
            chat: { changes: [], ignored: [], requires_reindex: false, error: null },
          },
          unknown_groups: ['futuro'],
          appearance: {
            changes: [{ field: 'app_name', current: 'Chatbot', new: 'Asistente' }],
            ignored: [],
            requires_reindex: false,
            error: null,
          },
          logo: 'unchanged',
          logo_error: null,
        }),
      'POST /admin/config/import': (init) => {
        imported.push(JSON.parse(init!.body as string))
        return jsonResponse({
          groups: {
            llm: { ok: true, detail: '', warnings: [], requires_reindex: false },
          },
          appearance: { ok: true, detail: '', warnings: [], requires_reindex: false },
          logo: null,
        })
      },
    })
    renderApp('/admin/config/general')
    const transfer = within(await screen.findByRole('region', { name: 'Exportar e importar' }))

    await userEvent.upload(
      transfer.getByLabelText('Fichero que se importa'),
      new File([JSON.stringify(file)], 'configuracion.json', { type: 'application/json' }),
    )

    const llm = await transfer.findByRole('checkbox', { name: 'Modelo de lenguaje' })
    expect(llm).toBeChecked()
    expect(transfer.getByText(/qwen3/)).toBeVisible()
    expect(transfer.getByText(/Se ignoran: api_key/)).toBeVisible()
    expect(transfer.getByText('Habrá que reindexar los documentos.')).toBeVisible()
    expect(transfer.getByRole('checkbox', { name: 'Recuperación' })).toBeDisabled()
    expect(transfer.getByText(/No se puede importar: top_k/)).toBeVisible()
    // Los que no cambian, en una línea.
    expect(transfer.getByText('Sin cambios: Conversación, Logo.')).toBeVisible()
    expect(transfer.queryByRole('checkbox', { name: 'Conversación' })).toBeNull()
    expect(transfer.getByText(/no conoce: futuro/)).toBeVisible()

    // Los embeddings no se importan.
    await userEvent.click(transfer.getByRole('checkbox', { name: 'Embeddings' }))
    await userEvent.click(transfer.getByRole('button', { name: 'Importar lo marcado' }))

    expect(await transfer.findByText('Importación terminada.')).toBeVisible()
    expect(imported).toEqual([{ file, groups: ['llm'], appearance: true, logo: false }])
  })

  it('avisa si el fichero no es un JSON', async () => {
    configApi()
    renderApp('/admin/config/general')
    const transfer = within(await screen.findByRole('region', { name: 'Exportar e importar' }))

    await userEvent.upload(
      transfer.getByLabelText('Fichero que se importa'),
      new File(['no es json'], 'configuracion.json', { type: 'application/json' }),
    )

    expect(await transfer.findByRole('alert')).toHaveTextContent('El fichero no es un JSON válido.')
  })
})
