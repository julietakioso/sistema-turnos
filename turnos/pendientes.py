"""Resolver desde Verificación los pendientes de los turnos, además de los de la clienta (RF16).

- El color y el nombre de la empleada no coinciden, o el turno no tiene color: «¿De quién es?» y se elige la
  empleada (se corrigen el color y el título). Si con ella hay algo para avisar (por ejemplo, no trabaja a esa
  hora), se sigue en la Agenda cambiando el turno, para confirmarlo ahí.
- Un bloqueo encima de un turno, o un turno de una empleada que se borró en Nosotras: pasarlo a otra que esté
  libre justo a esa hora, cambiarlo (Agenda en «Cambiando el turno…») o cancelarlo. Bajo un bloqueo también se
  puede dejar así.
- Turnos encimados cargados a mano: dejar así, cambiar uno o cancelar uno.
- Alguien cambió uno de dos turnos seguidos: dejar así o cambiar alguno.
- Un título que no se entiende: cambiar el turno, pasarlo a bloqueo o ignorarlo (en verificacion.py).

Lo que ya empezó no se cambia ni se cancela (RF12, RNF9).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta

from turnos.agenda import empleadas_disponibles_para_reasignar
from turnos.agendar import NoSePuedeAgendar, cancelar_turno
from turnos.calendario_google import ClienteCalendar
from turnos.editar import TurnoEditado, editar_turno, turno_para_editar
from turnos.local import cierres_del_local
from turnos.modelos import ConfigSistema, Empleada, EstadoTurno, EstadoVerificacion, MotivoVerificacion
from turnos.repositorio import Repositorio, TurnoGuardado, VerificacionGuardada

M = MotivoVerificacion
MOTIVOS_DE_TURNOS = frozenset({
    M.CONFLICTO_EMPLEADA, M.SIN_COLOR, M.TITULO_INVALIDO, M.EMPLEADA_DE_BAJA, M.CONFLICTO_BLOQUEO,
    M.TURNOS_SUPERPUESTOS, M.CAMBIO_TURNO_SEGUIDO,
})
_ELEGIR = frozenset({M.CONFLICTO_EMPLEADA, M.SIN_COLOR})  # ¿de quién es?
_PASAR = frozenset({M.CONFLICTO_BLOQUEO, M.EMPLEADA_DE_BAJA})  # a otra que esté libre a esa hora
_DEJAR_ASI = frozenset({M.CONFLICTO_BLOQUEO, M.TURNOS_SUPERPUESTOS, M.CAMBIO_TURNO_SEGUIDO})
_CANCELAR = frozenset({M.CONFLICTO_BLOQUEO, M.EMPLEADA_DE_BAJA, M.TURNOS_SUPERPUESTOS})


@dataclass(frozen=True)
class OpcionesDelPendiente:
    """Lo que el panel ofrece para un pendiente de turnos."""

    turnos: tuple[TurnoGuardado, ...]  # los que tiene (en Dos juntos, también el otro)
    nota: str  # qué pasa, en una frase
    elegir: tuple[Empleada, ...] = ()  # «¿De quién es?»
    pasar: tuple[Empleada, ...] = ()  # «Pasar a»: libres justo a esa hora
    dejar_asi: bool = False
    cancelar: bool = False
    empezado: bool = False  # alguno ya empezó: no se cambia ni se cancela


def _pendiente(repo: Repositorio, verificacion_id: int) -> VerificacionGuardada:
    v = next((x for x in repo.verificaciones() if x.id == verificacion_id), None)
    if v is None:
        raise NoSePuedeAgendar("Ese pendiente ya se resolvió.")
    return v


def _activos(repo: Repositorio, ids: tuple[int, ...]) -> list[TurnoGuardado]:
    guardados = []
    for i in ids:
        try:
            g = repo.obtener_turno(i)
        except KeyError:
            continue
        if g.turno.estado == EstadoTurno.ACTIVO:
            guardados.append(g)
    return guardados


def _hora(momento: datetime) -> str:
    return f"{momento.hour}:{momento.minute:02d}"


def opciones_del_pendiente(repo: Repositorio, config: ConfigSistema, v: VerificacionGuardada,
                           ahora: datetime) -> OpcionesDelPendiente | None:
    if v.motivo not in MOTIVOS_DE_TURNOS:
        return None
    turnos = _activos(repo, v.turno_ids)
    if not turnos:
        return None
    if v.motivo == M.CAMBIO_TURNO_SEGUIDO and turnos[0].turno.grupo_id:
        turnos = repo.turnos_del_grupo(turnos[0].turno.grupo_id) or turnos
    turnos.sort(key=lambda g: (g.turno.inicio, g.turno.id))
    nombres = repo.nombres_de_empleadas() | {e.id: e.nombre for e in config.empleadas}
    empezado = any(g.turno.inicio < ahora for g in turnos)
    uno = turnos[0] if len(turnos) == 1 else None
    t = uno.turno if uno else None
    elegir: tuple[Empleada, ...] = ()
    pasar: tuple[Empleada, ...] = ()
    if v.motivo == M.CONFLICTO_EMPLEADA and t is not None:
        candidatas = [e for e in config.empleadas if e.id in (t.empleada_id, t.empleada_conflicto_id)]
        elegir = tuple(candidatas) or tuple(config.empleadas)
        quienes = " o de ".join(e.nombre for e in candidatas)
        nota = f"No queda claro si es de {quienes}." if len(candidatas) == 2 else "No queda claro de quién es."
    elif v.motivo == M.SIN_COLOR:
        elegir = tuple(config.empleadas)
        nota = "No tiene el color de ninguna empleada ni dice de quién es."
    elif v.motivo == M.TITULO_INVALIDO:
        nota = "No se entiende el título: cambialo para dejarlo bien, o pasalo a bloqueo o ignoralo si no es un turno."
    elif v.motivo == M.EMPLEADA_DE_BAJA:
        nota = f"{nombres.get(t.empleada_id, 'Esa empleada') if t else 'Esa empleada'} ya no está en Nosotras."
    elif v.motivo == M.CONFLICTO_BLOQUEO:
        bloqueo = repo.obtener_bloqueo(int(v.firma.split("|")[1])) if (v.firma or "").startswith("bloqueo|") else None
        nota = f"Queda debajo del bloqueo «{bloqueo.titulo}»." if bloqueo else "Queda debajo de un bloqueo."
    elif v.motivo == M.TURNOS_SUPERPUESTOS:
        nota = "Se pisan" + (f" {_cuanto(turnos[0].turno, turnos[1].turno)}" if len(turnos) == 2 else "") + "."
    else:  # cambió uno de dos turnos seguidos
        nota = "Alguien cambió uno de estos turnos seguidos en el Calendar: revisá que sigan bien."
    if t is not None and not empezado and v.motivo in _PASAR:
        pasar = tuple(_libres_a_esa_hora(repo, config, t))
    return OpcionesDelPendiente(
        turnos=tuple(turnos), nota=nota, elegir=elegir if not empezado else (), pasar=pasar,
        dejar_asi=v.motivo in _DEJAR_ASI, cancelar=v.motivo in _CANCELAR and not empezado, empezado=empezado,
    )


def _cuanto(a, b) -> str:  # noqa: ANN001
    if a.inicio == b.inicio:
        return "desde la misma hora"
    desde, hasta = max(a.inicio, b.inicio), min(a.fin, b.fin)
    minutos = int((hasta - desde).total_seconds() // 60)
    return f"{minutos} min, de {_hora(desde)} a {_hora(hasta)}"


def _libres_a_esa_hora(repo: Repositorio, config: ConfigSistema, t) -> list[Empleada]:  # noqa: ANN001
    """Las demás empleadas que trabajan a esa hora y la tienen libre (ni turnos ni bloqueos)."""
    tz = config.zona_horaria
    dia = t.inicio.astimezone(tz).date()
    desde = datetime.combine(dia, time(0), tzinfo=tz)
    hasta = desde + timedelta(days=1)
    turnos = [g.turno for g in repo.turnos_entre(desde, hasta)]
    bloqueos = [b.bloqueo for b in repo.bloqueos_entre(desde, hasta)] + cierres_del_local(config, dia, tz)
    return empleadas_disponibles_para_reasignar(t, config.empleadas, turnos, bloqueos, tz)


def elegir_empleada(repo: Repositorio, cliente: ClienteCalendar | None, config: ConfigSistema, *,
                    verificacion_id: int, empleada_id: int, ahora: datetime, confirmado: bool = False) -> TurnoEditado:
    """«Es de Juli» o «Pasar a Nico»: el turno queda con esa empleada, a la misma hora (color y título incluidos).

    Si hay algo para avisar (por ejemplo, no trabaja a esa hora), AvisosAlAgendar: se confirma en la Agenda.
    """
    v = _pendiente(repo, verificacion_id)
    if v.motivo not in _ELEGIR | _PASAR or len(v.turno_ids) != 1:
        raise NoSePuedeAgendar("Ese pendiente no se resuelve eligiendo la empleada.")
    p = turno_para_editar(repo, config, v.turno_ids[0], ahora)
    g = p.guardado
    if g.turno.inicio < ahora:
        raise NoSePuedeAgendar("Ese turno ya empezó: no se cambia desde acá.")
    return editar_turno(
        repo, cliente, config, turno_id=g.turno.id, empleada_id=empleada_id, inicio=g.turno.inicio,
        duracion_min=p.duracion_min, ahora=ahora, clienta_id=p.clienta_id,
        nombre_clienta=None if p.clienta_id else p.clienta_nombre, observacion=p.observacion, confirmado=confirmado,
        texto_previo=p.texto_previo,
    )


def dejar_asi(repo: Repositorio, *, verificacion_id: int) -> VerificacionGuardada:
    """Los turnos quedan como están. No vuelve a aparecer salvo que cambie el horario, la empleada o la clienta."""
    v = _pendiente(repo, verificacion_id)
    if v.motivo not in _DEJAR_ASI:
        raise NoSePuedeAgendar("Ese pendiente no se puede dejar así.")
    repo.cambiar_estado_verificacion(v.id, EstadoVerificacion.RESUELTA)
    repo.commit()
    return v


def cancelar(repo: Repositorio, cliente: ClienteCalendar | None, *, verificacion_id: int, turno_id: int,
             ahora: datetime) -> TurnoGuardado:
    """Cancela uno de los turnos del pendiente (se borra del Calendar, salvo que ya haya empezado)."""
    v = _pendiente(repo, verificacion_id)
    if v.motivo not in _CANCELAR or turno_id not in v.turno_ids:
        raise NoSePuedeAgendar("Ese turno no es de este pendiente.")
    [cancelado] = cancelar_turno(repo, cliente, turno_id=turno_id, ahora=ahora)
    return cancelado
