"""Alta, edición y búsqueda de clientas en la base local (RF18 y RF19)."""

from __future__ import annotations

import sqlite3
from datetime import date

from turnos.modelos import Clienta, ordenar_clientas_alfabeticamente
from turnos.telefonos import TelefonoInvalidoError, buscar_duplicado_telefono, normalizar_telefono
from turnos.titulos import normalizar_texto_busqueda

# Palabras que quedan en minúscula al corregir mayúsculas ("maria de la fuente" -> "Maria de la Fuente").
_PARTICULAS = {"de", "del", "la", "las", "los", "y", "da", "das", "do", "dos", "di", "van", "von"}
MINIMO_DIGITOS_BUSQUEDA_TELEFONO = 3


class ClientaNoEncontradaError(LookupError):
    """No existe una clienta con ese ID."""


class DatosClientaInvalidosError(ValueError):
    """Hay campos para corregir. ``errores`` va de nombre de campo a mensaje para mostrar."""

    def __init__(self, errores: dict[str, str], clienta_con_mismo_telefono: Clienta | None = None) -> None:
        super().__init__(" ".join(errores.values()))
        self.errores = errores
        self.clienta_con_mismo_telefono = clienta_con_mismo_telefono


def _capitalizar_palabra(palabra: str, es_primera: bool) -> str:
    if not es_primera and palabra in _PARTICULAS:
        return palabra
    return "-".join(parte[:1].upper() + parte[1:] for parte in palabra.split("-"))


def limpiar_nombre(texto: str | None) -> str:
    """Saca espacios de más y, si vino todo en minúscula o todo en mayúscula, lo capitaliza.

    Lo que se escribió con mayúsculas y minúsculas a propósito queda como está.
    """
    limpio = " ".join((texto or "").split())
    if limpio and (limpio == limpio.lower() or limpio == limpio.upper()):
        palabras = limpio.lower().split(" ")
        limpio = " ".join(_capitalizar_palabra(p, i == 0) for i, p in enumerate(palabras))
    return limpio


def _desde_fila(fila: sqlite3.Row) -> Clienta:
    return Clienta(
        id=int(fila["id"]),
        nombre=fila["nombre"],
        apellido=fila["apellido"],
        telefono=fila["telefono"],
        fecha_alta=date.fromisoformat(fila["fecha_alta"]),
    )


def coincide_busqueda(clienta: Clienta, busqueda: str) -> bool:
    """Busca por nombre y apellido (en cualquier orden, sin tildes ni mayúsculas) o por teléfono."""
    clave = normalizar_texto_busqueda(busqueda)
    if not clave:
        return True
    texto = normalizar_texto_busqueda(f"{clienta.nombre} {clienta.apellido}")
    if all(parte in texto for parte in clave.split()):
        return True
    digitos = "".join(c for c in busqueda if c.isdigit())
    return bool(
        clienta.telefono and len(digitos) >= MINIMO_DIGITOS_BUSQUEDA_TELEFONO and digitos in clienta.telefono
    )


def listar_clientas(conexion: sqlite3.Connection, busqueda: str = "") -> list[Clienta]:
    """Clientas en orden alfabético (RF18), filtradas por la búsqueda si se indica."""
    clientas = [_desde_fila(fila) for fila in conexion.execute("SELECT * FROM clientas")]
    if busqueda.strip():
        clientas = [c for c in clientas if coincide_busqueda(c, busqueda)]
    return ordenar_clientas_alfabeticamente(clientas)


def obtener_clienta(conexion: sqlite3.Connection, clienta_id: int) -> Clienta:
    fila = conexion.execute("SELECT * FROM clientas WHERE id = ?", (clienta_id,)).fetchone()
    if fila is None:
        raise ClientaNoEncontradaError(f"No existe la clienta {clienta_id}.")
    return _desde_fila(fila)


def homonimas(
    conexion: sqlite3.Connection, nombre: str, apellido: str, excluir_id: int | None = None
) -> list[Clienta]:
    """Otras clientas con el mismo nombre y apellido (sin distinguir mayúsculas ni tildes)."""
    clave = normalizar_texto_busqueda(f"{nombre} {apellido}")
    return [
        c
        for c in listar_clientas(conexion)
        if c.id != excluir_id and normalizar_texto_busqueda(c.nombre_completo) == clave
    ]


def guardar_clienta(
    conexion: sqlite3.Connection,
    *,
    nombre: str,
    apellido: str,
    telefono: str | None,
    pais: str = "AR",
    clienta_id: int | None = None,
    hoy: date | None = None,
) -> Clienta:
    """Crea una clienta nueva o, si se pasa ``clienta_id``, edita la existente.

    Valida y normaliza el teléfono con ``phonenumbers`` (RF19) y rechaza un teléfono que ya
    tenga otra clienta. El teléfono es opcional: vacío se guarda como NULL.
    """
    if clienta_id is not None:
        obtener_clienta(conexion, clienta_id)  # Lanza ClientaNoEncontradaError si no existe

    errores: dict[str, str] = {}
    nombre_limpio = limpiar_nombre(nombre)
    apellido_limpio = limpiar_nombre(apellido)
    if not nombre_limpio:
        errores["nombre"] = "Falta el nombre."
    if not apellido_limpio:
        errores["apellido"] = "Falta el apellido."

    telefono_normalizado: str | None = None
    duplicada: Clienta | None = None
    try:
        telefono_normalizado = normalizar_telefono(telefono, pais)
    except TelefonoInvalidoError:
        errores["telefono"] = (
            "El teléfono no es válido para el país elegido. Revisá que tenga la característica "
            "y el número completos (por ejemplo 11 2233-4455)."
        )
    if telefono_normalizado is not None:
        duplicada = buscar_duplicado_telefono(
            telefono_normalizado, listar_clientas(conexion), excluir_clienta_id=clienta_id
        )
        if duplicada is not None:
            errores["telefono"] = f"Ese teléfono ya es de {duplicada.nombre_completo}."
    if errores:
        raise DatosClientaInvalidosError(errores, clienta_con_mismo_telefono=duplicada)

    try:
        if clienta_id is None:
            cursor = conexion.execute(
                "INSERT INTO clientas (nombre, apellido, telefono, fecha_alta) VALUES (?, ?, ?, ?)",
                (nombre_limpio, apellido_limpio, telefono_normalizado, (hoy or date.today()).isoformat()),
            )
            clienta_id = int(cursor.lastrowid)
        else:
            conexion.execute(
                "UPDATE clientas SET nombre = ?, apellido = ?, telefono = ? WHERE id = ?",
                (nombre_limpio, apellido_limpio, telefono_normalizado, clienta_id),
            )
        conexion.commit()
    except sqlite3.IntegrityError as exc:
        # Otra ventana guardó el mismo teléfono justo antes (el índice único lo frena).
        conexion.rollback()
        raise DatosClientaInvalidosError({"telefono": "Ese teléfono ya es de otra clienta."}) from exc
    return obtener_clienta(conexion, clienta_id)
