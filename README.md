# Sistema de turnos para la estética

Sistema interno en Python (Flask + SQLite) conectado a Google Calendar y Google Sheets para agendar turnos, mantener los bloques `LIBRE` y gestionar recordatorios por WhatsApp.

La especificación completa y el modelo de datos están en [Requisitos_Sistema_de_Turnos_v1.3.md](Requisitos_Sistema_de_Turnos_v1.3.md).

---

## Estado actual (guía de continuidad)

### Implementado
- [x] **Etapa 1 — Lógica de dominio pura en Python y pruebas unitarias**
  - `turnos/modelos.py`: modelos de dominio (`Empleada`, `Clienta`, `Turno`, `BloqueLibre`, `Bloqueo`, `Verificacion`, `ConfigSistema`, estados y motivos).
  - `turnos/config.py`: carga y validación estricta de configuración (`config.example.json` como plantilla, zona horaria `America/Argentina/Buenos_Aires`, días/franjas por empleada, `color_id` único).
  - `turnos/telefonos.py`: validación y normalización nativa con `phonenumbers` (E.164 sin `+` para BD/WhatsApp, formato visual estándar `+54 9 11 2233-4455` para pantalla), teléfono opcional pero único, extracción desde títulos de Calendar y link `wa.me`.
  - `turnos/titulos.py`: normalización de títulos y colores (RF14–RF17), detección de `LIBRE`/`Turno libre` y bloqueos por convención, conflictos color vs. empleada, homónimas, nombres compuestos y teléfono ya existente.
  - `turnos/agenda.py`: tramos libres reales, sugerencias pegadas, opción OTROS cada 15m, **huecos cortos (únicamente 15m o 30m)**, sobreturnos, hasta 2 servicios en simultáneo por clienta, turnos seguidos con 2 empleadas, bloqueos sin borrar turnos tomados y recálculo/diff de `LIBRE`.
  - `tests/`: suite completa con `pytest` (todas las reglas anteriores cubiertas).

### Pendiente de implementar
- [ ] **Etapa 2:** Conexión con Google Calendar mediante **inicio de sesión con Google (OAuth 2.0 en modo Producción)** (`credenciales/client_secret.json` y `credenciales/token.json`), lectura de los 24 colores estándar (`colors.get`) y CRUD de eventos en zona horaria de Argentina.
- [ ] **Etapa 3:** Base local **SQLite** (modo WAL) + proceso único de sincronización cada 1–2 min + prueba de migración única de series `LIBRE` repetidas (independizando primero turnos futuros sobreescritos antes de cortar la serie).
- [ ] **Etapa 4:** Pantalla web en Flask + gestión local de clientas, teléfonos y verificaciones (respetando el diseño validado abajo).
- [ ] **Etapa 5:** Importación histórica automática de clientas en el primer arranque y actualización a demanda en un solo sentido (`Sistema → Google Sheets`).
- [ ] **Etapa 6:** Recordatorios por WhatsApp del día siguiente (un mensaje por clienta y día con el horario del 1° turno, aviso si falta teléfono, reseteo al reprogramar o cambiar de clienta).
- [ ] **Etapa 7:** Paso seguro al local (primero unos días en `modo_solo_lectura: true`, luego fijar `fecha_implementacion`, migrar y habilitar escritura).

> **Nota para continuar sin cuenta de Google todavía:** la base **SQLite local** (parte local de Etapa 3) y la **pantalla web en modo demo local** (Etapa 4) pueden construirse antes de la Etapa 2 y luego enchufar OAuth 2.0 + Google Calendar sin cambiar la UI ni la lógica de dominio. La **prueba de migración única de `LIBRE` repetidos** (Etapa 3) sí requiere el calendario de prueba de la Etapa 2.

---

## Decisiones de diseño UI ya validadas (Etapa 4)
- **Pestañas superiores:** `Agenda` | `Recordatorios` | `Clientas` | `Bloqueos` (los bloqueos van en pestaña separada, no dentro del formulario de agendar).
- **Panel lateral derecho siempre visible (aprox. 1/3):** muestra todos los pendientes de verificación con su `motivo`. En `Nombre compuesto`, permite editar la sugerencia de Nombre/Apellido **o elegir otra clienta existente**.
- **Formulario de agendar:**
  - Fila 1: **Fecha** (con calendario custom cuyas flechas de mes son izquierda/derecha `◀`/`▶`) y al lado **Clienta** (autocompletado).
  - Fila 2: debajo de la fecha, **Empleada** (o **1° Empleada** en modo `2 empleadas`).
  - Modos: `Turno simple` | `2 empleadas` (solo nombre de cada empleada y duración separada de cada turno, sin especificar servicio) | `Sobreturno` (permite cualquier horario antes de 09:00, después de 19:30 o pisando turnos, con aviso y confirmación usando `verificar_choque_empleada` + `verificar_fuera_de_franja`).
  - Duraciones: `15m`, `30m`, `45m`, `1h`, `1h15`, `1h30`, `1h45`, `2h`.
  - Sugeridos óptimos + **Otros horarios disponibles (c/15m)** para limitaciones de la clienta.
- **Vista del día (pensada para 5 a 7 empleadas):**
  - Timeline único **estilo Google Calendar** (09:00–19:30, ampliándose automáticamente si hay sobreturnos), respetando los **colores de Google Calendar tanto en turnos ocupados como en `LIBRE`**.
  - Construir los espacios libres desde `calcular_tramos_libres_dia()` diferenciando: bloques `LIBRE` habituales (`calcular_bloques_libre_dia`), restos libres agendables de 45m–1h (sin etiqueta de hueco corto) y huecos cortos de 15m–30m (`obtener_huecos_cortos`), para que ningún tramo libre quede invisible.
  - Filtros rápidos por empleada, controles de **zoom** (`Compacto`/`Normal`/`Amplio`) y botón **Ampliar** a ancho completo.
  - **Tocar un `LIBRE`** precarga arriba la empleada y el horario (editable antes de agendar); **tocar un turno** permite cargar la clienta o borrarlo con confirmación previa.
- **Lista de clientas:** incluye buscador por nombre, apellido o teléfono, y muestra los teléfonos en formato visual estándar (`+54 9 11 2233-4455` vía `formatear_telefono_visual`).

---

## Cómo levantar el entorno en otra computadora

Requiere **Python 3.10 o superior** (en Windows, `requirements.txt` instala `tzdata` automáticamente para `ZoneInfo`).

```bash
# macOS / Linux
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pytest -v

# Windows (PowerShell)
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
pytest -v
```

> Copiá `config.example.json` a `config.json` (ignorado por Git) y guardá tus credenciales de Google OAuth en `credenciales/` (también ignorado por Git) cuando llegues a la Etapa 2.
