"""Cumpleaños (Clientas): el día del cumple de cada clienta, para saludarla por WhatsApp con un regalo.

El cumpleaños se carga en la ficha (día y mes; el año es opcional y sirve para saber cuántos cumple). El día del
cumple aparece en Clientas → Cumpleaños (y la tortita de arriba avisa), con el botón de WhatsApp como en los
recordatorios. Se anota a quién ya se saludó, una vez por año. Quien cumple el 29 de febrero, en los años que no
son bisiestos, aparece el 28.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from turnos.clientas import listar_clientas, partes_del_cumple
from turnos.modelos import MAX_REGALO, Clienta
from turnos.recordatorios import MensajeInvalidoError, leer_mensaje, reemplazar_marcas
from turnos.repositorio import Repositorio, a_texto, de_texto

MARCAS = ("nombre", "regalo")
DIAS_PROXIMOS = 30  # «Próximos cumpleaños»: el mes que viene


class RegaloInvalidoError(ValueError):
    """El regalo escrito no se puede usar."""


@dataclass(frozen=True)
class Cumple:
    clienta: Clienta
    fecha: date  # el día que se festeja ese año
    edad: int | None  # los que cumple, si se sabe el año
    saludada: datetime | None = None  # cuándo se le mandó el saludo de ese año

    @property
    def nombre(self) -> str:
        """Cómo se la nombra en el mensaje: su nombre, sin el apellido."""
        return self.clienta.nombre.strip() or self.clienta.nombre_completo


def dia_del_cumple(cumple: str | None, anio: int) -> date | None:
    """El día que se festeja en ese año (el 29/2, el 28 en los años que no son bisiestos)."""
    partes = partes_del_cumple(cumple)
    if partes is None:
        return None
    dia, mes, _ = partes
    if (mes, dia) == (2, 29) and not calendar.isleap(anio):
        dia = 28
    return date(anio, mes, dia)


def _edad(cumple: str | None, fecha: date) -> int | None:
    partes = partes_del_cumple(cumple)
    return fecha.year - partes[2] if partes and partes[2] else None


def cumples_entre(repo: Repositorio, desde: date, hasta: date) -> list[Cumple]:
    """Los cumpleaños entre ``desde`` y ``hasta`` (los dos incluidos), en orden, con quién ya se saludó."""
    saludos = {(f["clienta_id"], f["anio"]): de_texto(f["enviado"], repo.tz)
               for f in repo.conexion.execute("SELECT clienta_id, anio, enviado FROM saludos_cumple")}
    lista: list[Cumple] = []
    for clienta in listar_clientas(repo.conexion):
        for anio in range(desde.year, hasta.year + 1):
            fecha = dia_del_cumple(clienta.cumple, anio)
            if fecha is not None and desde <= fecha <= hasta:
                lista.append(Cumple(clienta=clienta, fecha=fecha, edad=_edad(clienta.cumple, fecha),
                                    saludada=saludos.get((clienta.id, anio))))
    lista.sort(key=lambda c: (c.fecha, c.clienta.nombre_completo.casefold()))
    return lista


def cumples_de_hoy(repo: Repositorio, hoy: date) -> list[Cumple]:
    return cumples_entre(repo, hoy, hoy)


def sin_cumple(repo: Repositorio) -> int:
    """Cuántas clientas no tienen el cumpleaños cargado."""
    return int(repo.conexion.execute("SELECT COUNT(*) FROM clientas WHERE cumple IS NULL OR cumple = ''").fetchone()[0])


@dataclass(frozen=True)
class Cumpleanios:
    hoy: list[Cumple]
    ayer: list[Cumple]  # los de ayer que todavía no se saludaron: se está a tiempo
    proximos: list[Cumple]  # de mañana a dentro de un mes
    sin_cargar: int


def cumpleanios(repo: Repositorio, hoy: date) -> Cumpleanios:
    ayer = hoy - timedelta(days=1)
    todos = cumples_entre(repo, ayer, hoy + timedelta(days=DIAS_PROXIMOS))
    return Cumpleanios(hoy=[c for c in todos if c.fecha == hoy],
                       ayer=[c for c in todos if c.fecha == ayer and c.saludada is None],
                       proximos=[c for c in todos if c.fecha > hoy], sin_cargar=sin_cumple(repo))


# ---------------------------------------------------------------- saludadas
def marcar_saludo(repo: Repositorio, *, clienta_id: int, anio: int, ahora: datetime) -> datetime:
    """Anota que a la clienta ya se la saludó por su cumple de ese año (si ya estaba, se pisa)."""
    enviado = ahora.replace(microsecond=0)
    repo.conexion.execute(
        """INSERT INTO saludos_cumple (clienta_id, anio, enviado) VALUES (?, ?, ?)
           ON CONFLICT (clienta_id, anio) DO UPDATE SET enviado = excluded.enviado""",
        (clienta_id, anio, a_texto(enviado)),
    )
    repo.commit()
    return enviado


def desmarcar_saludo(repo: Repositorio, *, clienta_id: int, anio: int) -> None:
    repo.conexion.execute("DELETE FROM saludos_cumple WHERE clienta_id = ? AND anio = ?", (clienta_id, anio))
    repo.commit()


def saludos_entre(repo: Repositorio, desde: datetime, hasta: datetime) -> int:
    """Cuántos saludos de cumpleaños se mandaron entre esos momentos (para el resumen)."""
    return int(repo.conexion.execute("SELECT COUNT(*) FROM saludos_cumple WHERE enviado >= ? AND enviado < ?",
                                     (a_texto(desde), a_texto(hasta))).fetchone()[0])


# ---------------------------------------------------------------- regalo y mensaje
def leer_regalo(texto: str) -> str:
    """El regalo como va en el mensaje: «un 15% de descuento», «un esmaltado de regalo»…"""
    limpio = " ".join((texto or "").split())
    if not limpio:
        raise RegaloInvalidoError("Escribí el regalo (por ejemplo, un 15% de descuento).")
    if len(limpio) > MAX_REGALO:
        raise RegaloInvalidoError(f"Es muy largo: puede tener hasta {MAX_REGALO} letras.")
    return limpio


def leer_mensaje_cumple(texto: str) -> str:
    """Revisa el mensaje escrito: se puede usar {nombre} y {regalo}."""
    return leer_mensaje(texto, MARCAS)


def armar_mensaje(plantilla: str, *, nombre: str, regalo: str) -> str:
    return reemplazar_marcas(plantilla, {"nombre": nombre, "regalo": regalo})


__all__ = [
    "DIAS_PROXIMOS", "MARCAS", "Cumple", "Cumpleanios", "MensajeInvalidoError", "RegaloInvalidoError",
    "armar_mensaje", "cumpleanios", "cumples_de_hoy", "cumples_entre", "desmarcar_saludo", "dia_del_cumple",
    "leer_mensaje_cumple", "leer_regalo", "marcar_saludo", "saludos_entre", "sin_cumple",
]
