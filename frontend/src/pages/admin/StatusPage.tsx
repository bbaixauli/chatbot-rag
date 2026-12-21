import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, CheckCircle2 } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { Link } from 'react-router'
import { ApiError } from '../../api/client'
import {
  APP_CONFIG_KEY,
  checkConnection,
  getAppConfig,
  type ConnectionCheck,
} from '../../api/config'
import {
  STATUS_KEY,
  checkUploads,
  cleanUploads,
  getStatus,
  type InstallationStatus,
  type ServiceStatus,
} from '../../api/status'
import { usePageTitle } from '../../hooks/usePageTitle'
import { t } from '../../i18n/es'
import { formatBytes } from '../../utils/format'

const texts = t.status

/** Pruebas de conexión que lanza «Probar todo» (las de la configuración). */
type Testable = 'llm' | 'embeddings' | 'ocr' | 'users'

/** Estado de la instalación (#162): servicios, indexación, almacenamiento y versión. */
export function StatusPage() {
  usePageTitle(texts.title)
  const queryClient = useQueryClient()
  const [refresh, setRefresh] = useState(false)
  const status = useQuery({
    queryKey: [...STATUS_KEY, refresh],
    queryFn: () => getStatus(refresh),
  })
  // Qué pruebas tienen sentido: el OCR y el directorio, solo si están activados.
  const config = useQuery({ queryKey: APP_CONFIG_KEY, queryFn: getAppConfig })
  const testable: Testable[] = [
    'llm',
    'embeddings',
    ...(config.data?.groups.ocr?.values.enabled === true ? (['ocr'] as const) : []),
    ...(config.data?.groups.users?.values.auth_mode === 'ldap' ? (['users'] as const) : []),
  ]
  const tests = useMutation({
    mutationFn: async () => {
      const results: Partial<Record<Testable, ConnectionCheck>> = {}
      for (const group of testable) {
        try {
          results[group] = await checkConnection(group, {})
        } catch (error) {
          const detail =
            error instanceof ApiError && error.detail ? error.detail : texts.actionError
          results[group] = { ok: false, detail }
        }
      }
      return results
    },
  })

  async function recheck() {
    setRefresh(true)
    await queryClient.invalidateQueries({ queryKey: STATUS_KEY })
  }

  return (
    <div className="mx-auto flex max-w-4xl flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold">{texts.title}</h1>
        <p className="text-sm text-texto-secundario">{texts.description}</p>
      </div>
      {status.isPending ? (
        <p className="text-texto-secundario">{t.common.loading}</p>
      ) : status.isError ? (
        <p role="alert" className="text-error">
          {texts.loadError}
        </p>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-3">
            <p
              role="status"
              className={`flex items-center gap-2 font-medium ${status.data.ok ? 'text-exito' : 'text-aviso'}`}
            >
              {status.data.ok ? (
                <CheckCircle2 aria-hidden size={20} />
              ) : (
                <AlertTriangle aria-hidden size={20} />
              )}
              {status.data.ok ? texts.ok : texts.problems}
            </p>
            <button
              type="button"
              onClick={() => void recheck()}
              disabled={status.isFetching}
              className="btn btn-secundario ml-auto"
            >
              {status.isFetching ? texts.checking : texts.refresh}
            </button>
          </div>
          <Services
            status={status.data}
            testable={testable}
            results={tests.data}
            testing={tests.isPending}
            onTest={() => tests.mutate()}
          />
          <Indexing status={status.data} />
          <Storage status={status.data} />
          <Version status={status.data} />
        </>
      )}
    </div>
  )
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section
      aria-label={title}
      className="flex flex-col gap-3 rounded-lg border border-borde bg-fondo p-4 md:p-6"
    >
      <h2 className="text-lg font-bold">{title}</h2>
      {children}
    </section>
  )
}

function Badge({ status }: { status: ServiceStatus }) {
  const ok = status === 'ok'
  return (
    <span
      className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-xs ${
        ok ? 'border-exito bg-exito-suave text-exito' : 'border-error bg-error-suave text-error'
      }`}
    >
      {ok ? <CheckCircle2 aria-hidden size={14} /> : <AlertTriangle aria-hidden size={14} />}
      {ok ? texts.working : texts.failing}
    </span>
  )
}

function Services(props: {
  status: InstallationStatus
  testable: Testable[]
  results?: Partial<Record<Testable, ConnectionCheck>>
  testing: boolean
  onTest: () => void
}) {
  const { services } = props.status
  const rows: { name: string; status?: ServiceStatus; detail?: string }[] = [
    { name: texts.services.database, status: services.database },
    { name: texts.services.vector_store, status: services.vector_store },
    {
      name: texts.services.embeddings,
      status:
        props.results?.embeddings === undefined
          ? services.embeddings
          : props.results.embeddings.ok
            ? 'ok'
            : 'error',
      detail: props.results?.embeddings?.detail,
    },
    ...props.testable
      .filter((group) => group !== 'embeddings')
      .map((group) => {
        const result = props.results?.[group]
        return {
          name: texts.services[group],
          status:
            result === undefined ? undefined : result.ok ? ('ok' as const) : ('error' as const),
          detail: result?.detail,
        }
      }),
  ]
  return (
    <Section title={texts.services.title}>
      <ul className="flex flex-col divide-y divide-borde">
        {rows.map((row) => (
          <li key={row.name} className="flex flex-col gap-1 py-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-medium">{row.name}</span>
              {row.status ? <Badge status={row.status} /> : <span className="text-sm">—</span>}
            </div>
            {row.detail && (
              <p className="text-sm break-words text-texto-secundario">{row.detail}</p>
            )}
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          onClick={props.onTest}
          disabled={props.testing}
          className="btn btn-primario"
        >
          {props.testing ? texts.testing : texts.testAll}
        </button>
        <p className="text-xs text-texto-secundario">{texts.services.hint}</p>
      </div>
    </Section>
  )
}

function Indexing({ status }: { status: InstallationStatus }) {
  const { indexing } = status
  const counts: { label: string; value: number; warn?: boolean }[] = [
    { label: texts.indexing.documents, value: indexing.documents },
    { label: texts.indexing.pending, value: indexing.pending },
    { label: texts.indexing.processing, value: indexing.processing },
    { label: texts.indexing.error, value: indexing.error, warn: indexing.error > 0 },
    { label: texts.indexing.outdated, value: indexing.outdated, warn: indexing.outdated > 0 },
  ]
  return (
    <Section title={texts.indexing.title}>
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-5">
        {counts.map((count) => (
          <div key={count.label} className="flex flex-col">
            <dt className="text-sm text-texto-secundario">{count.label}</dt>
            <dd className={`text-2xl font-bold ${count.warn ? 'text-aviso' : ''}`}>
              {count.value}
            </dd>
          </div>
        ))}
      </dl>
      <p className="text-sm text-texto-secundario">
        {texts.indexing.allChatbots}{' '}
        <Link to="/admin/documents">{texts.indexing.goToDocuments}</Link>
      </p>
    </Section>
  )
}

function Storage({ status }: { status: InstallationStatus }) {
  const { storage } = status
  const queryClient = useQueryClient()
  const check = useMutation({ mutationFn: checkUploads })
  const clean = useMutation({
    mutationFn: cleanUploads,
    onSuccess: () => {
      check.reset()
      void queryClient.invalidateQueries({ queryKey: STATUS_KEY })
    },
  })
  const report = check.data
  const failed = check.isError || clean.isError
  return (
    <Section title={texts.storage.title}>
      <dl className="flex flex-col gap-2 text-sm">
        <div>
          <dt className="font-medium">{texts.storage.originals}</dt>
          <dd className="break-all text-texto-secundario">
            {storage.kind === 's3'
              ? texts.storage.s3(storage.location)
              : texts.storage.local(storage.location)}
          </dd>
        </div>
        <div>
          <dt className="font-medium">{texts.storage.free}</dt>
          <dd className={storage.low_disk ? 'text-aviso' : 'text-texto-secundario'}>
            {storage.free_bytes !== null && storage.total_bytes !== null
              ? texts.storage.freeValue(
                  formatBytes(storage.free_bytes),
                  formatBytes(storage.total_bytes),
                )
              : texts.storage.unknown}
            {storage.low_disk && <span className="block">{texts.storage.lowDisk}</span>}
          </dd>
        </div>
        <div>
          <dt className="font-medium">{texts.storage.uploadLimit}</dt>
          <dd className={storage.upload_exceeds_proxy ? 'text-aviso' : 'text-texto-secundario'}>
            {storage.proxy_limit_bytes === null
              ? texts.storage.uploadLimitUnknown(`${storage.upload_max_mb} MB`)
              : texts.storage.uploadLimitValue(
                  `${storage.upload_max_mb} MB`,
                  formatBytes(storage.proxy_limit_bytes),
                )}
            {storage.upload_exceeds_proxy && (
              <span className="block">{texts.storage.uploadExceedsProxy}</span>
            )}
          </dd>
        </div>
      </dl>
      <div className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={() => {
              clean.reset()
              check.mutate()
            }}
            disabled={check.isPending}
            className="btn btn-secundario"
          >
            {check.isPending ? texts.checking : texts.storage.check}
          </button>
          <p className="text-xs text-texto-secundario">{texts.storage.checkHint}</p>
        </div>
        <div aria-live="polite" className="flex flex-col gap-2 text-sm">
          {clean.data && <p>{texts.storage.cleaned(clean.data.removed)}</p>}
          {report &&
            (report.removable === 0 && report.missing_count === 0 ? (
              <p className="text-exito">{texts.storage.checkOk}</p>
            ) : (
              <>
                <ul className="list-disc pl-5">
                  {report.stale_temps > 0 && (
                    <li>{texts.storage.staleTemps(report.stale_temps)}</li>
                  )}
                  {report.orphans > 0 && <li>{texts.storage.orphans(report.orphans)}</li>}
                  {report.missing_count > 0 && (
                    <li>
                      {texts.storage.missing(report.missing_count)}. {texts.storage.missingHint}{' '}
                      {report.missing.map((d) => d.filename).join(', ')}
                    </li>
                  )}
                </ul>
                {report.removable > 0 && (
                  <button
                    type="button"
                    onClick={() => {
                      if (window.confirm(texts.storage.confirmClean(report.removable))) {
                        clean.mutate()
                      }
                    }}
                    disabled={clean.isPending}
                    className="btn btn-peligro self-start"
                  >
                    {texts.storage.clean(report.removable)}
                  </button>
                )}
              </>
            ))}
          {failed && (
            <p role="alert" className="text-error">
              {texts.actionError}
            </p>
          )}
        </div>
      </div>
    </Section>
  )
}

function Version({ status }: { status: InstallationStatus }) {
  const { version } = status
  return (
    <Section title={texts.version.title}>
      <dl className="flex flex-col gap-2 text-sm">
        <div>
          <dt className="font-medium">{texts.version.app}</dt>
          <dd className="text-texto-secundario">{version.app}</dd>
        </div>
        <div>
          <dt className="font-medium">{texts.version.database}</dt>
          <dd className={version.up_to_date ? 'text-texto-secundario' : 'text-aviso'}>
            {version.database_revision === null
              ? texts.version.unknown
              : version.up_to_date
                ? texts.version.upToDate(version.database_revision)
                : texts.version.behind(version.database_revision, version.head_revision ?? '—')}
          </dd>
        </div>
      </dl>
    </Section>
  )
}
