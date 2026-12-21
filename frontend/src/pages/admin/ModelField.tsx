import { useRef, useState, type ReactNode } from 'react'
import { t } from '../../i18n/es'

/** Modelos que ofrece el servidor del grupo (ver `getConfigModels`). */
export interface ModelList {
  names: string[]
  /** Por qué no hay lista (lo dice el servidor). */
  detail: string | null
  /** La petición de la lista ha fallado. */
  failed: boolean
  loading: boolean
  refresh: () => void
}

const OTHER = '\u0000otro'

/** Línea bajo el campo y si es un aviso. */
function statusOf(models: ModelList, current: string, listed: boolean): [string | null, boolean] {
  if (models.loading) return [null, false]
  if (models.failed) return [t.config.models.error, true]
  if (models.detail) return [t.config.models.unavailable(models.detail), true]
  if (!models.names.length) return [null, false]
  if (current && !listed) return [t.config.models.missingNote(current), true]
  return [t.config.models.count(models.names.length), false]
}

/** Campo de modelo: un desplegable con los modelos del servidor, con la opción de escribir
 * otro nombre; sin lista (servidor sin respuesta, embeddings locales…), un campo de texto. */
export function ModelField(props: {
  id: string
  label: string
  value: string
  /** Puede quedar vacío: se usa el modelo del chat. */
  optional: boolean
  models: ModelList
  invalid: boolean
  describedBy: string
  description: ReactNode
  onChange: (value: string) => void
}) {
  const { id, value, models } = props
  const [typing, setTyping] = useState(false)
  // Al elegir «Otro», el foco pasa al campo de texto (solo entonces).
  const focusInput = useRef(false)
  const statusId = `${id}-modelos`
  const current = value.trim()
  const listed = models.names.includes(current)
  const useList = models.names.length > 0 && !typing

  const [status, warning] = statusOf(models, current, listed)

  const describedBy = [status ? statusId : '', props.describedBy].filter(Boolean).join(' ')
  const common = {
    id,
    'aria-invalid': props.invalid ? true : undefined,
    'aria-describedby': describedBy || undefined,
    className: 'campo min-w-0 grow text-sm',
  }

  return (
    <div className="flex flex-col gap-1 md:col-span-2">
      <label htmlFor={id} className="text-sm font-medium">
        {props.label}
      </label>
      <div className="flex flex-wrap items-center gap-2">
        {useList ? (
          <select
            {...common}
            value={current}
            onChange={(e) => {
              if (e.target.value === OTHER) {
                focusInput.current = true
                setTyping(true)
              } else props.onChange(e.target.value)
            }}
          >
            {(props.optional || !current) && (
              <option value="">{props.optional ? t.config.models.default : ''}</option>
            )}
            {current && !listed && (
              <option value={current}>{t.config.models.missing(current)}</option>
            )}
            {models.names.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
            <option value={OTHER}>{t.config.models.other}</option>
          </select>
        ) : (
          <input
            {...common}
            type="text"
            spellCheck={false}
            value={value}
            ref={(input) => {
              if (input && focusInput.current) {
                focusInput.current = false
                input.focus()
              }
            }}
            onChange={(e) => props.onChange(e.target.value)}
          />
        )}
        {typing && models.names.length > 0 && (
          <button
            type="button"
            className="btn btn-secundario text-sm"
            onClick={() => setTyping(false)}
          >
            {t.config.models.fromList}
          </button>
        )}
        <button
          type="button"
          className="btn btn-secundario text-sm"
          disabled={models.loading}
          onClick={models.refresh}
        >
          {models.loading ? t.config.models.loading : t.config.models.refresh}
        </button>
      </div>
      {status && (
        <span
          id={statusId}
          className={`text-xs ${warning ? 'text-aviso' : 'text-texto-secundario'}`}
        >
          {status}
        </span>
      )}
      {props.description}
    </div>
  )
}
