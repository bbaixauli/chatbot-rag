/**
 * Estilos del widget, dentro de su Shadow DOM: no afectan a la web anfitriona ni esta a
 * ellos (`all: initial` corta también la herencia). Los colores son los de la apariencia
 * configurada (variables `--cw-*`, que pone el widget en su elemento anfitrión).
 */
export const styles = `
:host {
  all: initial;
  position: fixed;
  bottom: 1rem;
  right: 1rem;
  z-index: 2147483000;
  font-family: var(--cw-fuente, system-ui, sans-serif);
  font-size: 15px;
  line-height: 1.5;
  color: var(--cw-texto);
}
:host(.izquierda) { right: auto; left: 1rem; }
*, *::before, *::after { box-sizing: border-box; }
[hidden] { display: none !important; }
.sr-only {
  position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px;
  overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0;
}
button, textarea { font: inherit; color: inherit; }
button { cursor: pointer; }
button:disabled { cursor: not-allowed; opacity: 0.6; }
:focus-visible { outline: 3px solid var(--cw-foco); outline-offset: 2px; }
a { color: var(--cw-enlace); }

.lanzador {
  display: flex; align-items: center; justify-content: center;
  width: 3.5rem; height: 3.5rem; margin-left: auto; padding: 0.75rem;
  border: 2px solid var(--cw-sobre-marca); border-radius: 50%;
  background: var(--cw-marca); color: var(--cw-sobre-marca);
  box-shadow: 0 4px 14px rgb(0 0 0 / 0.25);
}
:host(.izquierda) .lanzador { margin-left: 0; }
.lanzador:hover { background: var(--cw-marca-oscuro); }
.lanzador img, .lanzador svg { width: 100%; height: 100%; object-fit: contain; }

.panel {
  display: flex; flex-direction: column;
  position: absolute; bottom: 4.25rem; right: 0;
  width: min(24rem, calc(100vw - 2rem));
  height: min(36rem, calc(100vh - 6rem));
  border: 1px solid var(--cw-borde); border-radius: 0.75rem;
  background: var(--cw-fondo); overflow: hidden;
  box-shadow: 0 10px 30px rgb(0 0 0 / 0.25);
}
:host(.izquierda) .panel { right: auto; left: 0; }

.cabecera {
  display: flex; align-items: center; gap: 0.25rem;
  padding: 0.5rem 0.5rem 0.5rem 1rem;
  background: var(--cw-marca); color: var(--cw-sobre-marca);
}
.cabecera h2 { flex: 1; margin: 0; font-size: 1rem; font-weight: 600; }
.icono {
  display: inline-flex; align-items: center; justify-content: center;
  width: 2.25rem; height: 2.25rem; padding: 0.4rem;
  border: 0; border-radius: 0.375rem; background: transparent; color: inherit;
}
.icono:hover { background: rgb(255 255 255 / 0.15); }
.icono svg { width: 100%; height: 100%; }
.cabecera :focus-visible { outline-color: var(--cw-sobre-marca); }

.aviso-ia {
  margin: 0; padding: 0.375rem 1rem; font-size: 0.8125rem;
  color: var(--cw-texto-secundario); background: var(--cw-fondo-alt);
  border-bottom: 1px solid var(--cw-borde);
}

.mensajes {
  flex: 1; overflow-y: auto; padding: 1rem;
  display: flex; flex-direction: column; gap: 0.75rem;
  background: var(--cw-fondo-alt);
}
.mensaje {
  max-width: 90%; padding: 0.5rem 0.75rem; border-radius: 0.75rem;
  overflow-wrap: anywhere;
}
.mensaje.usuario {
  align-self: flex-end; white-space: pre-wrap;
  background: var(--cw-marca); color: var(--cw-sobre-marca);
}
.mensaje.asistente {
  align-self: flex-start; background: var(--cw-fondo); border: 1px solid var(--cw-borde);
}
.mensaje > :first-child, .mensaje .contenido > :first-child { margin-top: 0; }
.mensaje > :last-child, .mensaje .contenido > :last-child { margin-bottom: 0; }
.contenido p, .contenido ul, .contenido ol, .contenido pre, .contenido .tabla { margin: 0 0 0.5rem; }
.contenido ul, .contenido ol { padding-left: 1.25rem; }
.contenido code {
  font-family: ui-monospace, Consolas, monospace; font-size: 0.875em;
  background: var(--cw-fondo-alt); padding: 0.1em 0.3em; border-radius: 0.25rem;
}
.contenido pre { overflow-x: auto; padding: 0.5rem; background: var(--cw-fondo-alt); border-radius: 0.375rem; }
.contenido pre code { padding: 0; background: none; }
.contenido .tabla { overflow-x: auto; }
.contenido table { border-collapse: collapse; font-size: 0.875rem; }
.contenido th, .contenido td { border: 1px solid var(--cw-borde); padding: 0.25rem 0.5rem; text-align: left; }
.cita { font-size: 0.8125em; text-decoration: none; vertical-align: super; }
.pensando { color: var(--cw-texto-secundario); font-style: italic; }

.fuentes { margin-top: 0.5rem; padding-top: 0.5rem; border-top: 1px solid var(--cw-borde); font-size: 0.8125rem; }
.fuentes p { margin: 0 0 0.25rem; font-weight: 600; color: var(--cw-texto-secundario); }
.fuentes ol { margin: 0; padding-left: 1.25rem; }
.aviso, .error {
  margin: 0.5rem 0 0; padding: 0.375rem 0.5rem; border-radius: 0.375rem; font-size: 0.8125rem;
}
.aviso { background: var(--cw-aviso-suave); color: var(--cw-aviso); }
.error { background: var(--cw-error-suave); color: var(--cw-error); }

.sugerencias { display: flex; flex-wrap: wrap; gap: 0.375rem; padding: 0.5rem 1rem 0; background: var(--cw-fondo); }
.sugerencias button {
  padding: 0.25rem 0.625rem; border: 1px solid var(--cw-borde-control); border-radius: 1rem;
  background: var(--cw-fondo); color: var(--cw-enlace); font-size: 0.8125rem; text-align: left;
}
.sugerencias button:hover { background: var(--cw-marca-suave); }

.composer {
  display: flex; align-items: flex-end; gap: 0.5rem; padding: 0.75rem 1rem;
  background: var(--cw-fondo); border-top: 1px solid var(--cw-borde);
}
.composer textarea {
  flex: 1; min-height: 2.5rem; max-height: 8rem; resize: none;
  padding: 0.5rem 0.625rem; border: 1px solid var(--cw-borde-control); border-radius: 0.5rem;
  background: var(--cw-fondo);
}
.composer textarea[aria-invalid="true"] { border-color: var(--cw-error); }
.boton {
  min-height: 2.5rem; padding: 0 0.875rem; border: 0; border-radius: 0.5rem;
  background: var(--cw-marca); color: var(--cw-sobre-marca); font-weight: 600;
}
.boton:hover:not(:disabled) { background: var(--cw-marca-oscuro); }
.error-pregunta { margin: 0; padding: 0 1rem 0.5rem; font-size: 0.8125rem; color: var(--cw-error); background: var(--cw-fondo); }

@media (max-width: 480px) {
  :host { bottom: 0.75rem; right: 0.75rem; }
  :host(.izquierda) { left: 0.75rem; }
  .panel {
    position: fixed; inset: 0; width: auto; height: auto; border-radius: 0; border: 0;
  }
}
@media (prefers-reduced-motion: no-preference) {
  .lanzador { transition: background-color 0.15s; }
}
`
