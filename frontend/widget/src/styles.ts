/**
 * Estilos del widget, dentro de su Shadow DOM: no afectan a la web anfitriona ni esta a
 * ellos (`all: initial` corta también la herencia). Las medidas van en `px`, no en `rem`:
 * los `rem` dependen del tamaño de letra del `<html>` de la web anfitriona (#143). Los
 * colores son los de la apariencia configurada (variables `--cw-*`, que pone el widget en
 * su elemento anfitrión).
 */
export const styles = `
:host {
  all: initial;
  position: fixed;
  bottom: 16px;
  right: 16px;
  z-index: 2147483000;
  font-family: var(--cw-fuente, system-ui, sans-serif);
  font-size: 15px;
  line-height: 1.5;
  color: var(--cw-texto);
}
:host(.izquierda) { right: auto; left: 16px; }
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
  width: 56px; height: 56px; margin-left: auto; padding: 12px;
  border: 2px solid var(--cw-sobre-marca); border-radius: 50%;
  background: var(--cw-marca); color: var(--cw-sobre-marca);
  box-shadow: 0 4px 14px rgb(0 0 0 / 0.25);
}
:host(.izquierda) .lanzador { margin-left: 0; }
.lanzador:hover { background: var(--cw-marca-oscuro); }
.lanzador img, .lanzador svg { width: 100%; height: 100%; object-fit: contain; }

.panel {
  display: flex; flex-direction: column;
  position: absolute; bottom: 68px; right: 0;
  width: min(384px, calc(100vw - 32px));
  height: min(576px, calc(100vh - 96px));
  border: 1px solid var(--cw-borde); border-radius: 12px;
  background: var(--cw-fondo); overflow: hidden;
  box-shadow: 0 10px 30px rgb(0 0 0 / 0.25);
}
:host(.izquierda) .panel { right: auto; left: 0; }

.cabecera {
  display: flex; align-items: center; gap: 4px;
  padding: 8px 8px 8px 16px;
  background: var(--cw-marca); color: var(--cw-sobre-marca);
}
.cabecera h2 { flex: 1; margin: 0; font-size: 16px; font-weight: 600; }
.icono {
  display: inline-flex; align-items: center; justify-content: center;
  width: 36px; height: 36px; padding: 6.4px;
  border: 0; border-radius: 6px; background: transparent; color: inherit;
}
.icono:hover { background: rgb(255 255 255 / 0.15); }
.icono svg { width: 100%; height: 100%; }
.cabecera :focus-visible { outline-color: var(--cw-sobre-marca); }

.aviso-ia {
  margin: 0; padding: 6px 16px; font-size: 13px;
  color: var(--cw-texto-secundario); background: var(--cw-fondo-alt);
  border-bottom: 1px solid var(--cw-borde);
}

.mensajes {
  flex: 1; overflow-y: auto; padding: 16px;
  display: flex; flex-direction: column; gap: 12px;
  background: var(--cw-fondo-alt);
}
.mensaje {
  max-width: 90%; padding: 8px 12px; border-radius: 12px;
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
.contenido p, .contenido ul, .contenido ol, .contenido pre, .contenido .tabla { margin: 0 0 8px; }
.contenido ul, .contenido ol { padding-left: 20px; }
.contenido code {
  font-family: ui-monospace, Consolas, monospace; font-size: 0.875em;
  background: var(--cw-fondo-alt); padding: 0.1em 0.3em; border-radius: 4px;
}
.contenido pre { overflow-x: auto; padding: 8px; background: var(--cw-fondo-alt); border-radius: 6px; }
.contenido pre code { padding: 0; background: none; }
.contenido .tabla { overflow-x: auto; }
.contenido table { border-collapse: collapse; font-size: 14px; }
.contenido th, .contenido td { border: 1px solid var(--cw-borde); padding: 4px 8px; text-align: left; }
.cita { font-size: 0.8125em; text-decoration: none; vertical-align: super; }
.pensando { color: var(--cw-texto-secundario); font-style: italic; }

.fuentes { margin-top: 8px; padding-top: 8px; border-top: 1px solid var(--cw-borde); font-size: 13px; }
.fuentes p { margin: 0 0 4px; font-weight: 600; color: var(--cw-texto-secundario); }
.fuentes ol { margin: 0; padding-left: 20px; }
.aviso, .error {
  margin: 8px 0 0; padding: 6px 8px; border-radius: 6px; font-size: 13px;
}
.aviso { background: var(--cw-aviso-suave); color: var(--cw-aviso); }
.error { background: var(--cw-error-suave); color: var(--cw-error); }

.sugerencias { display: flex; flex-wrap: wrap; gap: 6px; padding: 8px 16px 0; background: var(--cw-fondo); }
.sugerencias button {
  padding: 4px 10px; border: 1px solid var(--cw-borde-control); border-radius: 16px;
  background: var(--cw-fondo); color: var(--cw-enlace); font-size: 13px; text-align: left;
}
.sugerencias button:hover { background: var(--cw-marca-suave); }

.composer {
  display: flex; align-items: flex-end; gap: 8px; padding: 12px 16px;
  background: var(--cw-fondo); border-top: 1px solid var(--cw-borde);
}
.composer textarea {
  flex: 1; min-height: 40px; max-height: 128px; resize: none;
  padding: 8px 10px; border: 1px solid var(--cw-borde-control); border-radius: 8px;
  background: var(--cw-fondo);
}
.composer textarea[aria-invalid="true"] { border-color: var(--cw-error); }
.boton {
  min-height: 40px; padding: 0 14px; border: 0; border-radius: 8px;
  background: var(--cw-marca); color: var(--cw-sobre-marca); font-weight: 600;
}
.boton:hover:not(:disabled) { background: var(--cw-marca-oscuro); }
.error-pregunta { margin: 0; padding: 0 16px 8px; font-size: 13px; color: var(--cw-error); background: var(--cw-fondo); }

@media (max-width: 480px) {
  :host { bottom: 12px; right: 12px; }
  :host(.izquierda) { left: 12px; }
  .panel {
    position: fixed; inset: 0; width: auto; height: auto; border-radius: 0; border: 0;
  }
}
@media (prefers-reduced-motion: no-preference) {
  .lanzador { transition: background-color 0.15s; }
}
`
