import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useId, useRef, useState, type ChangeEvent } from 'react'

import { ApiError } from '../../api/client'
import {
  configExportUrl,
  importConfig,
  previewConfigImport,
  type ConfigFile,
  type ConfigGroupName,
  type ImportGroupPreview,
  type ImportItemResult,
  type ImportPreview,
  type ImportResult,
} from '../../api/config'
import { t } from '../../i18n/es'
import { ChangeList } from './ConfigHistory'
import { fieldLabel } from './configValues'

const texts = t.config.transfer

interface Loaded {
  file: ConfigFile
  preview: ImportPreview
}

const selectable = (preview: ImportGroupPreview | null | undefined) =>
  !!preview && !preview.error && preview.changes.length > 0

function errorText(error: unknown, fallback: string): string {
  return error instanceof ApiError && error.detail ? error.detail : fallback
}

/** Exportar la configuración a un fichero e importarla eligiendo qué se aplica (#165). */
export function ConfigTransfer(props: { onImported: () => void }) {
  const headingId = useId()
  const fileId = useId()
  const queryClient = useQueryClient()
  const input = useRef<HTMLInputElement>(null)
  const [withAppearance, setWithAppearance] = useState(true)
  const [readError, setReadError] = useState<string | null>(null)
  const [loaded, setLoaded] = useState<Loaded | null>(null)
  const [groups, setGroups] = useState<Set<ConfigGroupName>>(new Set())
  const [appearance, setAppearance] = useState(false)
  const [logo, setLogo] = useState(false)

  const preview = useMutation({
    mutationFn: async (file: ConfigFile) => ({ file, preview: await previewConfigImport(file) }),
    onSuccess: (data) => {
      setLoaded(data)
      const groupPreviews = Object.entries(data.preview.groups) as [
        ConfigGroupName,
        ImportGroupPreview,
      ][]
      setGroups(new Set(groupPreviews.filter(([, p]) => selectable(p)).map(([name]) => name)))
      setAppearance(selectable(data.preview.appearance))
      setLogo(!!data.preview.logo && data.preview.logo !== 'unchanged')
    },
  })
  const apply = useMutation({
    mutationFn: (file: ConfigFile) => importConfig(file, { groups: [...groups], appearance, logo }),
    onSuccess: async () => {
      // Cambian los grupos, su historial, la apariencia y, quizá, el acceso. Los formularios
      // vuelven a empezar cuando ya tienen lo importado.
      await queryClient.invalidateQueries()
      props.onImported()
    },
  })

  function reset() {
    setLoaded(null)
    setReadError(null)
    preview.reset()
    apply.reset()
    if (input.current) input.current.value = ''
  }

  async function onFile(event: ChangeEvent<HTMLInputElement>) {
    const chosen = event.target.files?.[0]
    setLoaded(null)
    setReadError(null)
    preview.reset()
    apply.reset()
    if (!chosen) return
    let file: unknown
    try {
      file = JSON.parse(await chosen.text())
    } catch {
      setReadError(texts.notJson)
      return
    }
    if (typeof file !== 'object' || file === null || Array.isArray(file)) {
      setReadError(texts.previewError)
      return
    }
    preview.mutate(file as ConfigFile)
  }

  function toggleGroup(name: ConfigGroupName, checked: boolean) {
    setGroups((current) => {
      const next = new Set(current)
      if (checked) next.add(name)
      else next.delete(name)
      return next
    })
  }

  const nothingChosen = groups.size === 0 && !appearance && !logo
  const view = loaded ? summarize(loaded.preview) : null

  return (
    <section
      aria-labelledby={headingId}
      className="flex flex-col gap-4 rounded-lg border border-borde bg-fondo p-4 md:p-6"
    >
      <div>
        <h2 id={headingId} className="text-lg font-bold">
          {texts.title}
        </h2>
        <p className="text-sm text-texto-secundario">{texts.description}</p>
      </div>

      <div className="flex flex-wrap items-center gap-4">
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={withAppearance}
            onChange={(e) => setWithAppearance(e.target.checked)}
          />
          {texts.includeAppearance}
        </label>
        <a className="btn btn-secundario" href={configExportUrl(withAppearance)} download>
          {texts.export}
        </a>
      </div>

      <div className="flex flex-col gap-1">
        <label htmlFor={fileId} className="text-sm font-medium">
          {texts.importLabel}
        </label>
        <input
          ref={input}
          id={fileId}
          type="file"
          accept=".json,application/json"
          onChange={(e) => void onFile(e)}
          className="text-sm"
        />
      </div>

      {preview.isPending && <p className="text-sm text-texto-secundario">{texts.reading}</p>}
      {(readError || preview.isError) && (
        <p role="alert" className="text-sm text-error">
          {readError ?? errorText(preview.error, texts.previewError)}
        </p>
      )}

      {loaded && !apply.isSuccess && (
        <form
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            if (!nothingChosen && !apply.isPending) apply.mutate(loaded.file)
          }}
        >
          <fieldset className="flex flex-col gap-3">
            <legend className="mb-1 font-medium">{texts.differences}</legend>
            {view?.shown.map(([name, groupPreview]) => (
              <PreviewItem
                key={name}
                title={t.config.groups[name].title}
                checked={groups.has(name)}
                disabled={!selectable(groupPreview)}
                onChange={(checked) => toggleGroup(name, checked)}
              >
                <GroupDetails preview={groupPreview} label={(field) => fieldLabel(name, field)} />
              </PreviewItem>
            ))}
            {view?.appearanceShown && loaded.preview.appearance && (
              <PreviewItem
                title={texts.appearance}
                checked={appearance}
                disabled={!selectable(loaded.preview.appearance)}
                onChange={setAppearance}
              >
                <GroupDetails preview={loaded.preview.appearance} label={(field) => field} />
              </PreviewItem>
            )}
            {view?.logoShown && (
              <PreviewItem
                title={texts.logo}
                checked={logo}
                disabled={!!loaded.preview.logo_error}
                onChange={setLogo}
              >
                {loaded.preview.logo_error ? (
                  <p className="text-sm text-error">
                    {texts.invalidGroup(loaded.preview.logo_error)}
                  </p>
                ) : (
                  loaded.preview.logo && (
                    <p className="text-sm text-texto-secundario">
                      {texts.logoStatus[loaded.preview.logo]}
                    </p>
                  )
                )}
              </PreviewItem>
            )}
            {view && view.unchanged.length > 0 && (
              <p className="text-sm text-texto-secundario">
                {view.nothing ? texts.identical : texts.unchangedList(view.unchanged.join(', '))}
              </p>
            )}
          </fieldset>
          {loaded.preview.unknown_groups.length > 0 && (
            <p className="text-sm text-aviso">
              {texts.unknownGroups(loaded.preview.unknown_groups.join(', '))}
            </p>
          )}
          {apply.isError && (
            <p role="alert" className="text-sm text-error">
              {errorText(apply.error, texts.applyError)}
            </p>
          )}
          <div className="flex flex-wrap justify-end gap-3">
            <button type="button" className="btn btn-secundario" onClick={reset}>
              {texts.cancel}
            </button>
            <button
              type="submit"
              className="btn btn-primario"
              disabled={nothingChosen || apply.isPending}
            >
              {apply.isPending ? texts.applying : texts.apply}
            </button>
          </div>
        </form>
      )}

      {apply.isSuccess && <ImportSummary result={apply.data} />}
    </section>
  )
}

/** Apartados con diferencias (o que no se pueden importar) y, en una línea, los que no
 * cambian. */
function summarize(preview: ImportPreview) {
  const entries = Object.entries(preview.groups) as [ConfigGroupName, ImportGroupPreview][]
  const differs = (p: ImportGroupPreview) => !!p.error || p.changes.length > 0
  const shown = entries.filter(([, p]) => differs(p))
  const unchanged: string[] = entries
    .filter(([, p]) => !differs(p))
    .map(([name]) => t.config.groups[name].title)
  const appearanceShown = !!preview.appearance && differs(preview.appearance)
  if (preview.appearance && !appearanceShown) unchanged.push(texts.appearance)
  const logoShown = !!preview.logo_error || (!!preview.logo && preview.logo !== 'unchanged')
  if (preview.logo === 'unchanged') unchanged.push(texts.logo)
  const nothing = !shown.length && !appearanceShown && !logoShown
  return { shown, unchanged, appearanceShown, logoShown, nothing }
}

function PreviewItem(props: {
  title: string
  checked: boolean
  disabled: boolean
  onChange: (checked: boolean) => void
  children: React.ReactNode
}) {
  return (
    <div className="flex flex-col gap-1 rounded border border-borde p-3">
      <label className="flex items-center gap-2 font-medium">
        <input
          type="checkbox"
          checked={props.checked && !props.disabled}
          disabled={props.disabled}
          onChange={(e) => props.onChange(e.target.checked)}
        />
        {props.title}
      </label>
      <div className="pl-6">{props.children}</div>
    </div>
  )
}

function GroupDetails(props: { preview: ImportGroupPreview; label: (field: string) => string }) {
  const { preview } = props
  return (
    <div className="flex flex-col gap-1">
      {preview.error ? (
        <p className="text-sm text-error">{texts.invalidGroup(preview.error)}</p>
      ) : preview.changes.length === 0 ? (
        <p className="text-sm text-texto-secundario">{texts.noChanges}</p>
      ) : (
        <ChangeList
          changes={preview.changes.map((change) => ({
            field: change.field,
            label: props.label(change.field),
            before: change.current,
            after: change.new,
          }))}
        />
      )}
      {preview.requires_reindex && <p className="text-sm text-aviso">{texts.reindex}</p>}
      {preview.ignored.length > 0 && (
        <p className="text-xs text-texto-secundario">{texts.ignored(preview.ignored.join(', '))}</p>
      )}
    </div>
  )
}

function ImportSummary(props: { result: ImportResult }) {
  const { result } = props
  const items: [string, string, ImportItemResult][] = [
    ...(Object.entries(result.groups) as [ConfigGroupName, ImportItemResult][]).map(
      ([name, item]): [string, string, ImportItemResult] => [
        name,
        t.config.groups[name].title,
        item,
      ],
    ),
    ...(result.appearance
      ? [['appearance', texts.appearance, result.appearance] as [string, string, ImportItemResult]]
      : []),
    ...(result.logo
      ? [['logo', texts.logo, result.logo] as [string, string, ImportItemResult]]
      : []),
  ]
  return (
    <div role="status" className="flex flex-col gap-2 text-sm">
      <p className="font-medium">{texts.done}</p>
      <ul className="flex flex-col gap-1">
        {items.map(([key, title, item]) => (
          <li key={key}>
            <span className="font-medium">{title}</span>:{' '}
            <span className={item.ok ? 'text-exito' : 'text-error'}>
              {item.ok ? texts.itemOk : texts.itemFailed(item.detail)}
            </span>
            {item.warnings.map((warning) => (
              <span key={warning} className="block text-aviso">
                {warning}
              </span>
            ))}
          </li>
        ))}
      </ul>
    </div>
  )
}
