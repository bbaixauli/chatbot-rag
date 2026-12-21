import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId } from 'react'

import { ApiError } from '../../api/client'
import {
  getConfigHistory,
  restoreConfigVersion,
  type ConfigGroupName,
  type ConfigSaveResult,
  type ConfigVersion,
} from '../../api/config'
import { t } from '../../i18n/es'
import { configHistoryKey, fieldLabel, formatValue } from './configValues'

/** Lista «campo: antes → después». */
export function ChangeList(props: {
  changes: { field: string; label: string; before: unknown; after: unknown }[]
}) {
  return (
    <ul className="flex flex-col gap-1 text-sm">
      {props.changes.map((change) => (
        <li key={change.field} className="break-words">
          <span className="font-medium">{change.label}</span>:{' '}
          <del className="text-texto-secundario">{formatValue(change.before)}</del>
          {' → '}
          <ins className="no-underline">{formatValue(change.after)}</ins>
        </li>
      ))}
    </ul>
  )
}

function differences(group: ConfigGroupName, version: ConfigVersion, previous: ConfigVersion) {
  const fields = [...new Set([...Object.keys(previous.values), ...Object.keys(version.values)])]
  return fields
    .filter(
      (field) => JSON.stringify(previous.values[field]) !== JSON.stringify(version.values[field]),
    )
    .map((field) => ({
      field,
      label: fieldLabel(group, field),
      before: previous.values[field],
      after: version.values[field],
    }))
}

/** Versiones guardadas de un grupo, con lo que cambió en cada una y «Restaurar» (#165). */
export function ConfigHistory(props: {
  group: ConfigGroupName
  dirty: boolean
  onRestored: (result: ConfigSaveResult) => void
}) {
  const { group } = props
  const headingId = useId()
  const queryClient = useQueryClient()
  const history = useQuery({
    queryKey: configHistoryKey(group),
    queryFn: () => getConfigHistory(group),
  })
  const restore = useMutation({
    mutationFn: (id: number) => restoreConfigVersion(group, id),
    onSuccess: (data) => {
      props.onRestored(data)
      void queryClient.invalidateQueries({ queryKey: configHistoryKey(group) })
    },
  })
  const title = t.config.groups[group].title

  function confirmRestore(id: number) {
    const message = props.dirty
      ? t.config.history.confirmRestoreDirty(title)
      : t.config.history.confirmRestore(title)
    if (window.confirm(message)) restore.mutate(id)
  }

  return (
    <section
      aria-labelledby={headingId}
      className="flex flex-col gap-3 rounded border border-borde p-3"
    >
      <div>
        <h3 id={headingId} className="font-medium">
          {t.config.history.title}
        </h3>
        <p className="text-xs text-texto-secundario">{t.config.history.hint}</p>
      </div>
      {restore.isError && (
        <p role="alert" className="text-sm text-error">
          {restore.error instanceof ApiError && restore.error.detail
            ? restore.error.detail
            : t.config.history.restoreError}
        </p>
      )}
      {history.isPending ? (
        <p className="text-sm text-texto-secundario">{t.common.loading}</p>
      ) : history.isError ? (
        <p role="alert" className="text-sm text-error">
          {t.config.history.loadError}
        </p>
      ) : history.data.length === 0 ? (
        <p className="text-sm text-texto-secundario">{t.config.history.empty}</p>
      ) : (
        <ol className="flex flex-col divide-y divide-borde">
          {history.data.map((version, index) => {
            const previous = history.data[index + 1]
            const changes = previous ? differences(group, version, previous) : []
            return (
              <li key={version.id} className="flex flex-wrap items-start gap-3 py-2">
                <div className="flex min-w-0 grow flex-col gap-1">
                  <p className="text-sm">
                    <span className="font-medium">
                      {t.config.history.by(version.created_by, version.created_at)}
                    </span>
                    {index === 0 && (
                      <span className="ml-2 rounded bg-info-suave px-1.5 py-0.5 text-xs">
                        {t.config.history.current}
                      </span>
                    )}
                  </p>
                  {!previous ? (
                    <p className="text-sm text-texto-secundario">{t.config.history.initial}</p>
                  ) : changes.length ? (
                    <ChangeList changes={changes} />
                  ) : (
                    <p className="text-sm text-texto-secundario">
                      {t.config.history.noVisibleChanges}
                    </p>
                  )}
                </div>
                {index > 0 && (
                  <button
                    type="button"
                    className="btn btn-secundario text-sm"
                    disabled={restore.isPending}
                    onClick={() => confirmRestore(version.id)}
                  >
                    {restore.isPending && restore.variables === version.id
                      ? t.config.history.restoring
                      : t.config.history.restore}
                  </button>
                )}
              </li>
            )
          })}
        </ol>
      )}
    </section>
  )
}
