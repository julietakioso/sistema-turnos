"""Invitar a volver (Clientas): las clientas que hace más de un mes que no vienen y no tienen turno agendado.

El último turno de cada clienta sale de los turnos que anota el sistema (los activos que ya empezaron) y, para lo de
antes, del último que se encontró en el Calendar (se busca desde esa pantalla y solo se lee: RNF9). A cada una se le
puede mandar por WhatsApp el mensaje con el descuento, o ignorarla. Las dos cosas valen para ese último turno: si
después saca turno, viene y pasa otro mes sin volver, aparece de nuevo.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime, time

from turnos.calendario_google import ClienteCalendar
from turnos.importar import restar_meses
from turnos.modelos import MAX_DESCUENTO, Clienta, ConfigSistema, EstadoTurno
from turnos.recordatorios import MensajeInvalidoError, leer_mensaje, reemplazar_marcas
from turnos.repositorio import Repositorio, a_texto, de_texto
from turnos.titulos import (
    TipoEventoCalendar,
    interpretar_evento_calendar,
    normalizar_texto_busqueda,
    separar_numero,
    separar_observacion,
)

MESES_SIN_VENIR = 1  # aparece cuando pasó un mes desde su último turno (el 10/11 → desde el 10/12)
MARCAS = ("nombre", "descuento")
MESES_A_BUSCAR = (3, 6, 12)  # en el Calendar: los turnos de los últimos meses
CLAVE_BUSQUEDA = "visitas_buscadas"  # en estado_sync: cuándo se buscó en el Calendar y desde qué día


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
    """El día del último turno de cada clienta: el de los turnos anotados que ya empezaron (los activos: no los
    cancelados ni los ignorados) o el encontrado en el Calendar, el que sea más nuevo."""
    ultimos: dict[int, date] = {}
    for f in repo.conexion.execute(
        """SELECT clienta_id, MAX(inicio) AS inicio FROM turnos
           WHERE clienta_id IS NOT NULL AND estado = ? AND inicio <= ? GROUP BY clienta_id""",
        (EstadoTurno.ACTIVO.value, a_texto(ahora)),
    ):
        ultimos[f["clienta_id"]] = de_texto(f["inicio"], repo.tz).date()
    for f in repo.conexion.execute("SELECT clienta_id, fecha FROM visitas_del_calendar"):
        fecha = date.fromisoformat(f["fecha"])
        if fecha > ultimos.get(f["clienta_id"], date.min):
            ultimos[f["clienta_id"]] = fecha
    return ultimos


def con_turno_agendado(repo: Repositorio, ahora: datetime) -> set[int]:
    """Las clientas que tienen un turno activo que todavía no empezó."""
    return {f["clienta_id"] for f in repo.conexion.execute(
        "SELECT DISTINCT clienta_id FROM turnos WHERE clienta_id IS NOT NULL AND estado = ? AND inicio > ?",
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


def anotar(repo: Repositorio, *, clienta_id: int, ultimo: date, estado: str, ahora: datetime) -> datetime:
    """Anota que a la clienta se le mandó el mensaje («enviada») o que se la ignora («ignorada»), para su último
    turno ``ultimo``. Si ya había algo anotado, se pisa."""
    if estado not in ("enviada", "ignorada"):
        raise ValueError(f"Estado desconocido: {estado}")
    cuando = ahora.replace(microsecond=0)
    repo.conexion.execute(
        """INSERT INTO invitaciones (clienta_id, ultimo_turno, estado, cuando) VALUES (?, ?, ?, ?)
           ON CONFLICT (clienta_id) DO UPDATE SET ultimo_turno = excluded.ultimo_turno, estado = excluded.estado,
                                                  cuando = excluded.cuando""",
        (clienta_id, ultimo.isoformat(), estado, a_texto(cuando)),
    )
    repo.commit()
    return cuando


def desmarcar(repo: Repositorio, *, clienta_id: int) -> None:
    """Vuelve a pendiente: para mandarle de nuevo o para que aparezca otra vez si se la había ignorado."""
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


# ---------------------------------------------------------------- lo de antes: buscar en el Calendar
@dataclass(frozen=True)
class VisitasEncontradas:
    desde: date
    turnos_leidos: int
    clientas: int  # a cuántas se les encontró algún turno


def _clienta_del_evento(interp, clientas: list[Clienta]) -> Clienta | None:  # noqa: ANN001
    """La clienta del turno, como en Importar: la exacta o, si el título trae algo más («Ana Ruiz manos»), la que
    se llama igual sin eso. Si hay dos que se llaman igual, ninguna."""
    if interp.clienta_exacta is not None:
        return interp.clienta_exacta
    if interp.servicio:
        return None
    nombre = interp.nombre_clienta_detectado
    if not interp.telefono_extraido:
        nombre, _ = separar_numero(nombre)
    nombre, _, _ = separar_observacion(nombre)
    clave = normalizar_texto_busqueda(nombre)
    iguales = [c for c in clientas if normalizar_texto_busqueda(c.nombre_completo) == clave]
    return iguales[0] if len(iguales) == 1 else None


def buscar_visitas_en_calendar(repo: Repositorio, cliente: ClienteCalendar, config: ConfigSistema, *,
                               ahora: datetime, meses: int) -> VisitasEncontradas:
    """Lee los turnos de los últimos ``meses`` meses del Calendar y anota el último de cada clienta de la lista.

    Es para lo de antes de que el sistema anotara los turnos (por ejemplo, al empezar a usarlo en el local). El
    Calendar solo se lee. Si ya había uno anotado más nuevo, queda ese."""
    if meses not in MESES_A_BUSCAR:
        raise ValueError(f"Se busca en los últimos {', '.join(map(str, MESES_A_BUSCAR))} meses.")
    tz = config.zona_horaria
    hoy = ahora.astimezone(tz).date()
    desde = restar_meses(hoy, meses)
    clientas = repo.clientas()
    ignorados = {g.turno.evento_google_id for g in repo.turnos_con_evento().values()
                 if g.turno.estado == EstadoTurno.IGNORADO}
    ultimos: dict[int, date] = {}
    leidos = 0
    for ev in cliente.listar_eventos(datetime.combine(desde, time(0), tzinfo=tz), ahora):
        if (ev.estado == "cancelled" or ev.todo_el_dia or ev.tipo_evento != "default" or ev.id in ignorados
                or ev.inicio > ahora):
            continue
        interp = interpretar_evento_calendar(ev.titulo or "", ev.color, config.empleadas, clientas)
        if interp.tipo != TipoEventoCalendar.TURNO or not interp.nombre_clienta_detectado:
            continue
        leidos += 1
        clienta = _clienta_del_evento(interp, clientas)
        if clienta is None:
            continue
        dia = ev.inicio.astimezone(tz).date()
        if dia > ultimos.get(clienta.id, date.min):
            ultimos[clienta.id] = dia
    for clienta_id, dia in ultimos.items():
        repo.conexion.execute(
            """INSERT INTO visitas_del_calendar (clienta_id, fecha) VALUES (?, ?)
               ON CONFLICT (clienta_id) DO UPDATE SET fecha = MAX(fecha, excluded.fecha)""",
            (clienta_id, dia.isoformat()),
        )
    repo.guardar_estado(CLAVE_BUSQUEDA, f"{a_texto(ahora)}|{desde.isoformat()}")
    repo.commit()
    return VisitasEncontradas(desde=desde, turnos_leidos=leidos, clientas=len(ultimos))


def ultima_busqueda(repo: Repositorio) -> tuple[datetime, date] | None:
    """(cuándo se buscó en el Calendar, desde qué día), o None si nunca se buscó."""
    valor = repo.leer_estado(CLAVE_BUSQUEDA)
    if not valor or "|" not in valor:
        return None
    cuando, desde = valor.split("|", 1)
    return de_texto(cuando, repo.tz), date.fromisoformat(desde)


__all__ = [
    "MARCAS", "MESES_A_BUSCAR", "MESES_SIN_VENIR", "DescuentoInvalidoError", "MensajeInvalidoError", "ParaVolver",
    "VisitasEncontradas", "anotar", "armar_mensaje", "buscar_visitas_en_calendar", "con_turno_agendado", "desmarcar",
    "leer_descuento", "leer_mensaje_volver", "para_volver", "pendientes", "turnos_de_la_clienta", "ultima_busqueda",
    "ultimos_turnos",
]
