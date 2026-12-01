"""Base de datos local SQLite del sistema (RNF7).

Un solo archivo en la PC (por defecto ``datos/turnos.db``, ignorado por Git: RNF1), en modo
WAL para que la pantalla web y la sincronización puedan leer y escribir a la vez. El esquema
se crea solo la primera vez y se va ampliando por etapas (por ahora, la tabla de clientas).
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
"""


def crear_esquema(conexion: sqlite3.Connection) -> None:
    conexion.executescript(ESQUEMA)
    conexion.commit()


def conectar(ruta: str | Path) -> sqlite3.Connection:
    """Abre (o crea) la base, en modo WAL y con el esquema al día."""
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    conexion = sqlite3.connect(ruta)
    conexion.row_factory = sqlite3.Row
    conexion.execute("PRAGMA journal_mode=WAL")
    conexion.execute("PRAGMA foreign_keys=ON")
    crear_esquema(conexion)
    return conexion
