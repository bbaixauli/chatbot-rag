import { describe, expect, it } from 'vitest'
import { styles } from './styles'

describe('estilos del widget', () => {
  it('no usan rem: dependerían del tamaño de letra de la web anfitriona (#143)', () => {
    expect(styles).not.toMatch(/\d(?:\.\d+)?rem\b/)
  })
})
