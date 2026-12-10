import { describe, expect, it } from 'vitest'
import { parseUrlLines } from './documents'

describe('parseUrlLines (#141)', () => {
  it('separa la dirección del título', () => {
    expect(
      parseUrlLines(
        [
          'https://intranet/a',
          '  https://intranet/b   Normativa   de  gastos  ',
          '',
          '   ',
          // Dos columnas pegadas de una hoja de cálculo.
          'https://intranet/c\tGuía de vacaciones',
          // Repetida: vale la primera.
          'https://intranet/b Otro título',
          'https://intranet/d\r',
        ].join('\n'),
      ),
    ).toEqual([
      { url: 'https://intranet/a', title: null },
      { url: 'https://intranet/b', title: 'Normativa de gastos' },
      { url: 'https://intranet/c', title: 'Guía de vacaciones' },
      { url: 'https://intranet/d', title: null },
    ])
  })

  it('no devuelve nada si no hay direcciones', () => {
    expect(parseUrlLines('')).toEqual([])
    expect(parseUrlLines('\n  \n')).toEqual([])
  })
})
