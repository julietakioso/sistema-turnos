"""Invitar a volver (Clientas): las clientas que hace más de un mes que no vienen y no tienen turno agendado.

El último turno de cada clienta sale de los turnos que anota el sistema desde que se usa (los activos que ya
empezaron): lo de antes no cuenta, así que la primera aparece un mes después de empezar a usarlo. A cada una se le
puede mandar por WhatsApp el mensaje con el descuento, o ignorarla. Las dos cosas valen para ese último turno: si
después saca turno, viene y pasa otro mes sin volver, aparece de nuevo.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime

from turnos.importar import restar_meses
from turnos.modelos import MAX_DESCUENTO, Clienta, EstadoTurno
from turnos.recordatorios import MensajeInvalidoError, leer_mensaje, reemplazar_marcas
from turnos.repositorio import Repositorio, a_texto, de_texto

MESES_SIN_VENIR = 1  # aparece cuando pasó un mes desde su último turno (el 10/11 → desde el 10/12)
MARCAS = ("nombre", "descuento")


class DescuentoInvalidoError(ValueError):
    """El descuento escrito no se puede usar."""


@dataclass(frozen=True)
class ParaVolver:
    clienta: Clienta
    ultimo: date  # el día de su último turno
    enviada: datetime | None = None  # cuándo se le mandó el mensaje (para este último turno)
    ignorada: datetime | None = None

    @property
    def pendiente(self) -> bool:
        return self.enviada is None and self.ignorada is None

    @property
    def nombre(self) -> str:
        """Cómo se la nombra en el mensaje: su nombre, sin el apellido."""
        return self.clienta.nombre.strip() or self.clienta.nombre_completo


# ---------------------------------------------------------------- último y próximo turno
def ultimos_turnos(repo: Repositorio, ahora: datetime) -> dict[int, date]:
    """El día del último turno de cada clienta, de los turnos que anotó el sistema y ya empezaron (los activos: no
    los cancelados ni los ignorados)."""
    return {f["clienta_id"]: de_texto(f["inicio"], repo.tz).date() for f in repo.conexion.execute(
        """SELECT clienta_id, MAX(inicio) AS inicio FROM turnos
           WHERE clienta_id IS NOT NULL AND estado = ? AND inicio <= ? GROUP BY clienta_id""",
        (EstadoTurno.ACTIVO.value, a_texto(ahora)),
    )}


def con_turno_agendado(repo: Repositorio, ahora: datetime) -> set[int]:
    """Las clientas que tienen un turno activo que todavía no empezó."""
    return {f["clienta_id"] for f in repo.conexion.execute(
        "SELECT DISTINCT clienta_id FROM turnos WHERE clienta_id IS NOT NULL AND estado = ? AND inicio > ?",
        (EstadoTurno.ACTIVO.value, a_texto(ahora)),
    )}


def proximos_turnos(repo: Repositorio, ahora: datetime) -> dict[int, datetime]:
    """El inicio del próximo turno de cada clienta (el activo más cercano que todavía no empezó)."""
    return {f["clienta_id"]: de_texto(f["inicio"], repo.tz) for f in repo.conexion.execute(
        """SELECT clienta_id, MIN(inicio) AS inicio FROM turnos
           WHERE clienta_id IS NOT NULL AND estado = ? AND inicio > ? GROUP BY clienta_id""",
        (EstadoTurno.ACTIVO.value, a_texto(ahora)),
    )}


def turnos_de_la_clienta(repo: Repositorio, clienta_id: int, ahora: datetime) -> tuple[date | None, datetime | None]:
    """(día de su último turno, inicio de su próximo turno), para la ficha de la clienta."""
    proximo = repo.conexion.execute(
        "SELECT MIN(inicio) AS inicio FROM turnos WHERE clienta_id = ? AND estado = ? AND inicio > ?",
        (clienta_id, EstadoTurno.ACTIVO.value, a_texto(ahora)),
    ).fetchone()["inicio"]
    return (ultimos_turnos(repo, ahora).get(clienta_id),
            de_texto(proximo, repo.tz) if proximo else None)


# ---------------------------------------------------------------- la lista
def para_volver(repo: Repositorio, ahora: datetime) -> list[ParaVolver]:
    """Las que hace más de un mes que no vienen y no tienen turno agendado, con lo que ya se hizo con cada una.

    Primero las que vinieron hace menos (las más fáciles de recuperar)."""
    hoy = ahora.astimezone(repo.tz).date()
    limite = restar_meses(hoy, MESES_SIN_VENIR)
    ultimos = ultimos_turnos(repo, ahora)
    con_turno = con_turno_agendado(repo, ahora)
    marcas = {f["clienta_id"]: f for f in repo.conexion.execute("SELECT * FROM invitaciones")}
    lista: list[ParaVolver] = []
    for clienta in repo.clientas():
        ultimo = ultimos.get(clienta.id)
        if ultimo is None or ultimo > limite or clienta.id in con_turno:
            continue
        r = ParaVolver(clienta=clienta, ultimo=ultimo)
        marca = marcas.get(clienta.id)
        if marca is not None and marca["ultimo_turno"] == ultimo.isoformat():  # si vino después, ya no vale
            cuando = datetime.fromisoformat(marca["cuando"]).astimezone(repo.tz)
            r = replace(r, enviada=cuando) if marca["estado"] == "enviada" else replace(r, ignorada=cuando)
        lista.append(r)
    lista.sort(key=lambda r: (-r.ultimo.toordinal(), r.clienta.nombre_completo.casefold()))
    return lista


def pendientes(lista: list[ParaVolver]) -> int:
    """Cuántas falta invitar (las que ya se invitaron o se ignoraron no cuentan)."""
    return sum(1 for r in lista if r.pendiente)


def anotar(repo: Repositorio, *, clienta_id: int, ultimo: date, estado: str, ahora: datetime,
           descuento: str | None = None) -> datetime:
    """Anota que a la clienta se le mandó el mensaje («enviada») o que se la ignora («ignorada»), para su último
    turno ``ultimo``. Si ya había algo anotado, se pisa. Lo mandado queda en el historial con el ``descuento``
    (para el resumen: si volvió)."""
    if estado not in ("enviada", "ignorada"):
        raise ValueError(f"Estado desconocido: {estado}")
    cuando = ahora.replace(microsecond=0)
    _sacar_del_historial(repo, clienta_id)
    repo.conexion.execute(
        """INSERT INTO invitaciones (clienta_id, ultimo_turno, estado, cuando) VALUES (?, ?, ?, ?)
           ON CONFLICT (clienta_id) DO UPDATE SET ultimo_turno = excluded.ultimo_turno, estado = excluded.estado,
                                                  cuando = excluded.cuando""",
        (clienta_id, ultimo.isoformat(), estado, a_texto(cuando)),
    )
    if estado == "enviada":  # para el resumen: si después volvió
        repo.conexion.execute(
            """INSERT INTO historial_invitaciones (clienta_id, ultimo_turno, enviada, descuento) VALUES (?, ?, ?, ?)
               ON CONFLICT (clienta_id, ultimo_turno) DO UPDATE SET enviada = excluded.enviada,
                                                                   descuento = excluded.descuento""",
            (clienta_id, ultimo.isoformat(), a_texto(cuando), descuento),
        )
    repo.commit()
    return cuando


def _sacar_del_historial(repo: Repositorio, clienta_id: int) -> None:
    """Si lo anotado ahora era un mensaje mandado, sale del historial (se desmarcó o se cambió)."""
    fila = repo.conexion.execute("SELECT ultimo_turno, estado FROM invitaciones WHERE clienta_id = ?",
                                 (clienta_id,)).fetchone()
    if fila is not None and fila["estado"] == "enviada":
        repo.conexion.execute("DELETE FROM historial_invitaciones WHERE clienta_id = ? AND ultimo_turno = ?",
                              (clienta_id, fila["ultimo_turno"]))


def desmarcar(repo: Repositorio, *, clienta_id: int) -> None:
    """Vuelve a pendiente: para mandarle de nuevo o para que aparezca otra vez si se la había ignorado."""
    _sacar_del_historial(repo, clienta_id)
    repo.conexion.execute("DELETE FROM invitaciones WHERE clienta_id = ?", (clienta_id,))
    repo.commit()


# ---------------------------------------------------------------- descuento y mensaje
def leer_descuento(texto: str) -> str:
    """El descuento como va en el mensaje: «10%» o «$5.000». Un número solo no alcanza: ¿es % o $?"""
    limpio = re.sub(r"\s+%", "%", " ".join((texto or "").split()))  # «15 %» → «15%»
    if not limpio:
        raise DescuentoInvalidoError("Escribí el descuento (por ejemplo, 10% o $5.000).")
    if len(limpio) > MAX_DESCUENTO:
        raise DescuentoInvalidoError(f"Es muy largo: puede tener hasta {MAX_DESCUENTO} letras.")
    if re.fullmatch(r"[\d.,\s]+", limpio):
        raise DescuentoInvalidoError(f"Poné si es en % o en $ (por ejemplo, {limpio}% o ${limpio}).")
    return limpio


def leer_mensaje_volver(texto: str) -> str:
    """Revisa el mensaje escrito: se puede usar {nombre} y {descuento}."""
    return leer_mensaje(texto, MARCAS)


def armar_mensaje(plantilla: str, *, nombre: str, descuento: str) -> str:
    return reemplazar_marcas(plantilla, {"nombre": nombre, "descuento": descuento})


__all__ = [
    "MARCAS", "MESES_SIN_VENIR", "DescuentoInvalidoError", "MensajeInvalidoError", "ParaVolver", "anotar",
    "armar_mensaje", "con_turno_agendado", "desmarcar", "leer_descuento", "leer_mensaje_volver", "para_volver",
    "pendientes", "turnos_de_la_clienta", "ultimos_turnos",
]
