# AgenditaMia: el sistema de turnos de la estética

Notas para trabajar en este repo (personas o Claude). Es de Julieta Martinez Kioso: en documentos, firmas y textos va
ese nombre.

## Reglas de Julieta (siempre)

- Credenciales y config (`credenciales/`, `token.json`, `config*.json`) y datos de clientas (`datos/`) nunca van a
  GitHub.
- Nada de force push ni operaciones destructivas en `main`.
- Mergear a `main` solo con su aprobación. Se trabaja en la rama `pase-al-local`, que es la que tiene la PC del
  local (ahí prueba con `git pull`); cuando hay algo para mergear, se abre un PR de `pase-al-local` a `main`. El PR
  #41 (pase al local, programa de Windows, Invitar a volver, Cumpleaños, Resumen y la marca) ya está en `main`.
- Ella prueba en su PC con Windows: `py -m turnos.web` → http://127.0.0.1:5000, o con el ícono AgenditaMia.
- Respuestas en español rioplatense, cortas y pensadas para el celu.
- Los commits y PRs terminan con las líneas de atribución de Claude y el link de la sesión.

## Qué es

Python 3 + Flask + SQLite, sin frameworks de front: plantillas Jinja, un CSS y un poco de JS. Se sincroniza con el
Google Calendar del local (cada empleada es un color de evento) y usa Sheets y Gmail; los recordatorios abren WhatsApp
con el mensaje escrito. Corre en la PC del local como programa (`turnos/escritorio.py`): ventana propia maximizada,
un solo botón en la barra de tareas, se abre al prender la PC y se reinicia solo después de un `git pull`.

Todo el detalle: `docs/MANUAL.md` (qué hace cada pantalla, instalación, uso), `docs/DESARROLLO.md` (etapas, qué se hizo
y qué falta) y `Requisitos_Sistema_de_Turnos_v1.4.md` (requisitos RF/RNF y cambios). El `README.md` es la presentación
del proyecto: corto, con capturas de datos inventados (`docs/capturas/`) y sin decir nada que no sea cierto.

## Dónde está cada cosa

- `turnos/web/__init__.py`: la app Flask (`crear_app`), todas las rutas, el login y el CSRF (los POST llevan el
  campo `csrf`).
- `turnos/web/templates/`: las pantallas. `base.html` es el marco (logo, pestañas, la tortita de cumpleaños).
  Pestañas: Agenda, Recordatorios, Clientas (con Invitar a volver y Cumpleaños) y Nosotras (Empleadas, Avanzados con
  el Resumen de la semana, Pase al local).
- `turnos/web/static/estilos.css`: todo el diseño. Arriba están las variables (`--acento` frambuesa `#c13f77`,
  `--rosa-pastel`, `--fondo` rubor, `--radio`…) y la letra Nunito, que viene con el sistema (`static/fuentes/`).
  JS: `agenda.js`, `clientas.js`, `recordatorios.js`, `marcas.js`, `nosotras.js`, `comun.js`…
- Lógica: `agendar.py`, `clientas.py`, `recordatorios.py`, `volver.py` (Invitar a volver), `cumples.py`,
  `resumen.py` + `resumen_pdf.py` + `pdf.py` (Resumen de la semana y su PDF, sin librerías), `correo.py` (mails),
  `proceso_sync.py` y `sincronizacion.py` (el Calendar), `base_datos.py` (el esquema; columnas nuevas en
  `COLUMNAS_NUEVAS`), `config.py` (`config.json`), `escritorio.py` (el programa de Windows), `pase.py`.
- `guia/`: la Guía rápida (`guia.html`). El PDF se arma con `python guia/armar_pdf.py` (Playwright y un Chrome).
- `tests/`: pytest, con configs y servicios de Google falsos (`tests/conftest.py`): no hace falta internet.

## Antes de dar algo por terminado

- `python -m pip install -r requirements-dev.txt` y `python -m pytest -q`: todo en verde.
- `ruff check --select F,E,W,B,I --line-length 120`: sin errores nuevos (hay algunos viejos).
- Si cambia una pantalla, mirarla de verdad (capturas con Playwright), también a 390 px de ancho (celu).
- Manual, notas de desarrollo y Requisitos al día con lo que cambió; el README, solo si cambia algo de lo que cuenta.

## Cómo se ve y cómo habla

- Rosa pastel y frambuesa, bordes redondeados, la florcita como logo; botones de 44 px o más y buen contraste.
- Textos cortos, en castellano rioplatense y sin tecnicismos («Listo: …», «Revisá el mail»).
- La marca es AgenditaMia (antes «anotada» y MiAgendita). El ID interno de Windows `MiAgendita.Turnos` no cambia con
  la marca: si cambiara, el ícono anclado y la ventana quedarían en dos botones.
