"""Base de datos local SQLite del sistema (RNF7).

Un solo archivo en la PC (por defecto ``datos/turnos.db``, ignorado por Git: RNF1), en modo
WAL para que la pantalla web y la sincronización puedan leer y escribir a la vez. El esquema
se crea solo la primera vez y se va ampliando por etapas: clientas (Etapa 4) y la copia local
de turnos, LIBRE, bloqueos y verificaciones que mantiene la sincronización (Etapa 3).

Las fechas y horas se guardan en UTC (ISO 8601) para que ordenarlas y compararlas como texto
sea siempre correcto; al leerlas se pasan a la zona horaria del sistema.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

RUTA_POR_DEFECTO = "datos/turnos.db"

ESQUEMA = """
CREATE TABLE IF NOT EXISTS clientas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL,
    apellido TEXT NOT NULL,
    telefono TEXT UNIQUE,          -- E.164 sin '+' (ej. 5491122334455) o NULL si no tiene (RF18/RF19)
    fecha_alta TEXT NOT NULL       -- AAAA-MM-DD
);

-- Etapa 3: copia local de lo que hay en el Calendar (RF8-RF13). El Calendar es la agenda
-- compartida; esta copia permite detectar qué cambió y recalcular los LIBRE.
CREATE TABLE IF NOT EXISTS empleadas (
    id INTEGER PRIMARY KEY,                 -- el mismo id que en config.json (fuente de verdad, RNF2)
    nombre TEXT NOT NULL,
    color_id TEXT NOT NULL UNIQUE,          -- etiqueta de color (eventLabelId) o colorId clásico (RF17)
    bloque_habitual_min INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS turnos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    clienta_id INTEGER REFERENCES clientas(id),
    empleada_id INTEGER REFERENCES empleadas(id),
    empleada_conflicto_id INTEGER REFERENCES empleadas(id),  -- RF17: el color y el título no coinciden
    evento_google_id TEXT UNIQUE,           -- NULL cuando el turno se cancela (RF10)
    inicio TEXT NOT NULL,                   -- UTC
    fin TEXT NOT NULL,
    servicio TEXT,
    estado TEXT NOT NULL DEFAULT 'activo' CHECK (estado IN ('activo', 'cancelado', 'ignorado')),
    grupo_id TEXT,                          -- turnos seguidos con 2 empleadas
    titulo TEXT NOT NULL DEFAULT '',        -- último título visto en el Calendar
    color TEXT,                             -- último color visto (etiqueta o colorId)
    origen TEXT NOT NULL DEFAULT 'calendar' CHECK (origen IN ('calendar', 'sistema'))
);
CREATE INDEX IF NOT EXISTS idx_turnos_inicio ON turnos(inicio);

CREATE TABLE IF NOT EXISTS bloques_libres (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    empleada_id INTEGER NOT NULL REFERENCES empleadas(id),
    evento_google_id TEXT UNIQUE,
    inicio TEXT NOT NULL,
    fin TEXT NOT NULL,
    titulo TEXT NOT NULL DEFAULT 'LIBRE',
    color TEXT,
    -- 1: lo arma el sistema (lo creó, o estaba en su horario y lo mantiene). Si cambia el horario y queda
    -- afuera, se borra. 0: un «Turno libre» puesto a mano fuera de su horario («ese día voy a estar»).
    del_sistema INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_libres_inicio ON bloques_libres(inicio);

CREATE TABLE IF NOT EXISTS bloqueos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    empleada_id INTEGER REFERENCES empleadas(id),   -- NULL: bloquea todo el local (ej. feriado)
    evento_google_id TEXT UNIQUE,
    inicio TEXT NOT NULL,
    fin TEXT NOT NULL,
    motivo TEXT NOT NULL DEFAULT '',
    titulo TEXT NOT NULL DEFAULT '',
    color TEXT
);
CREATE INDEX IF NOT EXISTS idx_bloqueos_inicio ON bloqueos(inicio);

-- Pendientes del panel de verificación (RF16). La pantalla llega en la Etapa 4.
CREATE TABLE IF NOT EXISTS verificaciones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    turno_id INTEGER REFERENCES turnos(id),
    clienta_sugerida_id INTEGER REFERENCES clientas(id),
    titulo_original TEXT NOT NULL DEFAULT '',
    motivo TEXT NOT NULL,
    estado TEXT NOT NULL DEFAULT 'pendiente' CHECK (estado IN ('pendiente', 'resuelta', 'ignorada')),
    creada TEXT NOT NULL,                   -- UTC
    firma TEXT                              -- turnos superpuestos: qué turnos y horarios agrupa
);
CREATE INDEX IF NOT EXISTS idx_verificaciones_estado ON verificaciones(estado);

-- Un pendiente de turnos superpuestos agrupa dos o más turnos (RF10/RF16).
CREATE TABLE IF NOT EXISTS verificacion_turnos (
    verificacion_id INTEGER NOT NULL REFERENCES verificaciones(id) ON DELETE CASCADE,
    turno_id INTEGER NOT NULL REFERENCES turnos(id),
    PRIMARY KEY (verificacion_id, turno_id)
);

-- Recordatorios por WhatsApp ya mandados (RF21): uno por clienta y día. Si el primer turno de ese día cambia
-- de hora (o el turno pasa a otra clienta), ya no coincide y vuelve a pendiente.
CREATE TABLE IF NOT EXISTS recordatorios (
    clienta_id INTEGER NOT NULL REFERENCES clientas(id),
    fecha TEXT NOT NULL,           -- AAAA-MM-DD de los turnos
    primer_turno TEXT NOT NULL,    -- HH:MM del primer turno cuando se mandó
    enviado TEXT NOT NULL,
    PRIMARY KEY (clienta_id, fecha)
);

-- Invitar a volver (Clientas): a quién ya se le mandó el descuento (o se ignoró), para su último turno de ese
-- momento (sale de la tabla turnos). Si vuelve a venir, su último turno cambia y esto deja de valer: al mes, si no
-- volvió, aparece de nuevo.
CREATE TABLE IF NOT EXISTS invitaciones (
    clienta_id INTEGER PRIMARY KEY REFERENCES clientas(id) ON DELETE CASCADE,
    ultimo_turno TEXT NOT NULL,    -- AAAA-MM-DD
    estado TEXT NOT NULL CHECK (estado IN ('enviada', 'ignorada')),
    cuando TEXT NOT NULL           -- UTC
);

-- Cada mensaje de «Invitar a volver» que se mandó (uno por clienta y último turno), para el resumen: si después
-- volvió y con qué descuento. Lo que se desmarca se borra.
CREATE TABLE IF NOT EXISTS historial_invitaciones (
    clienta_id INTEGER NOT NULL REFERENCES clientas(id) ON DELETE CASCADE,
    ultimo_turno TEXT NOT NULL,    -- AAAA-MM-DD
    enviada TEXT NOT NULL,         -- UTC
    descuento TEXT,                -- el que decía el mensaje («10%»)
    PRIMARY KEY (clienta_id, ultimo_turno)
);

-- Cumpleaños (Clientas): a quién ya se le mandó el saludo, una vez por año.
CREATE TABLE IF NOT EXISTS saludos_cumple (
    clienta_id INTEGER NOT NULL REFERENCES clientas(id) ON DELETE CASCADE,
    anio INTEGER NOT NULL,
    enviado TEXT NOT NULL,         -- UTC
    PRIMARY KEY (clienta_id, anio)
);

-- Mails del sistema (los cambios de Nosotras → Avanzados): se mandan enseguida y, si no se puede, la
-- sincronización los reintenta.
CREATE TABLE IF NOT EXISTS correos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    creado TEXT NOT NULL,
    asunto TEXT NOT NULL,
    cuerpo TEXT NOT NULL,
    enviado TEXT,                  -- NULL: todavía no salió
    para TEXT,
    intentos INTEGER NOT NULL DEFAULT 0,
    proximo_intento TEXT,
    ultimo_error TEXT
);

-- Lo que se resolvió en Verificación con el sistema en solo lectura (14/12/2026): como el Calendar no se toca, se
-- recuerda por evento, con el título de ese momento. Queda al fijar la fecha del Pase al local (que reinicia turnos y
-- verificaciones): el turno que se vuelve a leer con el mismo título no vuelve a Verificación.
CREATE TABLE IF NOT EXISTS decisiones_solo_lectura (
    evento_google_id TEXT PRIMARY KEY,
    titulo TEXT NOT NULL,          -- el título cuando se decidió: si lo cambian, ya no vale
    tipo TEXT NOT NULL,            -- 'clienta', 'dejar' o 'ignorar'
    clienta_id INTEGER REFERENCES clientas(id) ON DELETE CASCADE,
    servicio TEXT,
    hasta TEXT NOT NULL,           -- UTC, cuándo termina el turno: después ya no hace falta
    creada TEXT NOT NULL           -- UTC
);

-- Datos sueltos de la sincronización: última vez que anduvo, último error, etc.
CREATE TABLE IF NOT EXISTS estado_sync (
    clave TEXT PRIMARY KEY,
    valor TEXT NOT NULL
);
"""


# Columnas que se agregaron después: a una base que ya existía se le suman sin perder nada.
COLUMNAS_NUEVAS = (
    ("bloques_libres", "del_sistema", "INTEGER NOT NULL DEFAULT 0"),
    ("clientas", "cumple", "TEXT"),  # cumpleaños: «MM-DD» o «AAAA-MM-DD» (10/12/2026)
    # Resumen de la semana (10/12/2026): el PDF adjunto (hasta que sale) y otro mail que no sea el del calendario
    ("correos", "adjunto_nombre", "TEXT"),
    ("correos", "adjunto", "BLOB"),
    ("correos", "destino", "TEXT"),
)
# Lo que el sistema ya no usa: si quedó en una base, se borra. «Buscar en el Calendar» de Invitar a volver (10/12/2026)
# se sacó: el último turno sale solo de lo que anota el sistema.
TABLAS_RETIRADAS = ("visitas_del_calendar",)
CLAVES_RETIRADAS = ("visitas_buscadas",)


def crear_esquema(conexion: sqlite3.Connection) -> None:
    conexion.executescript(ESQUEMA)
    for tabla, columna, definicion in COLUMNAS_NUEVAS:
        if columna not in {f[1] for f in conexion.execute(f"PRAGMA table_info({tabla})")}:
            conexion.execute(f"ALTER TABLE {tabla} ADD COLUMN {columna} {definicion}")
    for tabla in TABLAS_RETIRADAS:
        conexion.execute(f"DROP TABLE IF EXISTS {tabla}")
    conexion.executemany("DELETE FROM estado_sync WHERE clave = ?", [(c,) for c in CLAVES_RETIRADAS])
    conexion.commit()


def conectar(ruta: str | Path) -> sqlite3.Connection:
    """Abre (o crea) la base, en modo WAL y con el esquema al día."""
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    conexion = sqlite3.connect(ruta)
    conexion.row_factory = sqlite3.Row
    conexion.execute("PRAGMA busy_timeout=5000")  # la pantalla y la sincronización escriben a la vez
    conexion.execute("PRAGMA journal_mode=WAL")
    conexion.execute("PRAGMA foreign_keys=ON")
    crear_esquema(conexion)
    return conexion
