"""Longitud ponderada de un texto para estimar sus tokens según el contenido (#103).

Los tokenizadores dedican bastantes más tokens por carácter a los dígitos y los signos que a
las letras: un número de varias cifras, una URL, un código («NOR-013») o una fila de hoja de
cálculo («Importe: 53,34; Fecha: 01/02/2026») ocupan más tokens que una frase de la misma
longitud. Para estimarlo sin el tokenizador de cada modelo, las letras y los espacios cuentan
uno y los dígitos y signos cuentan `SYMBOL_WEIGHT`. Los caracteres por token (3,5, el valor
fijo de la configuración o el calibrado, #102) se aplican a esta longitud ponderada: equivalen
a los de un texto corriente.

El peso es una constante: lo que varía de un modelo a otro lo absorbe la calibración. Se puede
comparar con otros valores en las preguntas reales con `python -m app.diagnose tokens
--pesos`, porque el registro de preguntas guarda los caracteres del prompt y cuántos son
dígitos o signos.
"""

import math
import re

# Peso de cada dígito o signo frente a una letra o un espacio.
SYMBOL_WEIGHT = 2.0

# Dígitos y lo que no es letra, dígito, «_» ni espacio (signos de puntuación, símbolos).
_SYMBOLS = re.compile(r"[^\w\s]|\d")


def symbol_chars(text: str) -> int:
    """Dígitos y signos del texto."""
    return len(_SYMBOLS.findall(text))


def weighted_chars(chars: int, symbols: int, weight: float = SYMBOL_WEIGHT) -> int:
    """Longitud ponderada de un texto de `chars` caracteres, `symbols` de ellos dígitos o
    signos."""
    return chars + math.ceil(symbols * (weight - 1))


def weighted_length(text: str) -> int:
    """Longitud del texto con los dígitos y signos contados `SYMBOL_WEIGHT` veces."""
    return weighted_chars(len(text), symbol_chars(text))
