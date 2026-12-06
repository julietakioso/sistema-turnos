"""Cambios de horario por fecha, desde Nosotras: otro horario un día, o un horario nuevo desde una fecha.

- **Un día** (``DiaEspecial``): ese día manda sobre el horario de la semana; por ejemplo, Nochebuena de 9 a 14.
  Se puede cargar para varias a la vez. Un día que no trabaja es un día sin trabajar (``DiaCerrado`` de la
  empleada), que se ve en el Calendar.
- **Desde una fecha** (``CambioDeHorario``): su horario de la semana desde ese día, por ejemplo cuando termina
  o empieza la facultad. Hasta ahí rige el de ahora.

Los LIBRE se acomodan solos en la pasada siguiente de la sincronización, que relee ``config.json`` cuando
cambia. Los turnos ya agendados no se tocan: si quedan fuera del horario nuevo, se avisa para moverlos.
Al guardar se saca lo que ya pasó (``Empleada.al_dia``); de hoy en adelante el horario queda igual.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from pathlib import Path

from turnos.agenda import verificar_fuera_de_franja
from turnos.config import cargar_config
from turnos.empleadas import DatosEmpleadaInvalidosError, _guardar, _leer_horarios
from turnos.modelos import CambioDeHorario, ConfigSistema, DiaEspecial, Empleada, FranjaHoraria
from turnos.repositorio import Repositorio, TurnoGuardado
from turnos.titulos import normalizar_texto_busqueda

HORIZONTE = timedelta(weeks=26)  # hasta dónde se buscan turnos que quedan fuera de un horario nuevo
MAX_MOTIVO = 60


class DatosHorarioInvalidosError(ValueError):
    """Hay campos para corregir. ``errores`` va de nombre de campo a mensaje."""

    def __init__(self, errores: dict[str, str]) -> None:
        super().__init__(" ".join(errores.values()))
        self.errores = errores


@dataclass(frozen=True)
class HorarioGuardado:
    empleadas: tuple[Empleada, ...]  # como quedaron
    fuera: tuple[TurnoGuardado, ...]  # turnos que quedaron fuera del horario nuevo (no se tocan)


def _empleada(config: ConfigSistema, empleada_id: int) -> Empleada:
    emp = next((e for e in config.empleadas if e.id == empleada_id), None)
    if emp is None:
        raise KeyError(f"No existe la empleada {empleada_id}.")
    return emp


def _guardar_empleadas(ruta_config: str | Path, repo: Repositorio, config: ConfigSistema,
                       nuevas: dict[int, Empleada], hoy: date) -> None:
    empleadas = tuple((nuevas.get(e.id) or e).al_dia(hoy) for e in config.empleadas)
    try:
        _guardar(replace(config, empleadas=empleadas), ruta_config, repo)
    except DatosEmpleadaInvalidosError as exc:
        raise DatosHorarioInvalidosError({"general": exc.errores.get("general", str(exc))}) from exc


def turnos_que_quedan_fuera(repo: Repositorio, config: ConfigSistema, antes: Empleada, despues: Empleada,
                            desde: datetime, hasta: datetime, ahora: datetime) -> list[TurnoGuardado]:
    """Sus turnos que estaban en su horario y con el cambio quedan fuera (los que ya estaban fuera, no)."""
    tz = config.zona_horaria
    fuera = []
    for g in repo.turnos_entre(max(desde, ahora), hasta):
        t = g.turno
        if t.empleada_id != despues.id or t.inicio < ahora:
            continue
        if verificar_fuera_de_franja(despues, t.inicio, t.fin, tz) and \
                not verificar_fuera_de_franja(antes, t.inicio, t.fin, tz):
            fuera.append(g)
    return fuera


def _medianoche(fecha: date, config: ConfigSistema) -> datetime:
    return datetime.combine(fecha, time(0), tzinfo=config.zona_horaria)


def limpiar_motivo(texto: str | None) -> str:
    limpio = " ".join((texto or "").split())[:MAX_MOTIVO]
    return limpio[:1].upper() + limpio[1:]


def dias_sin_trabajar_de(config: ConfigSistema, empleada_id: int) -> list:  # noqa: ANN201 (DiaCerrado)
    return [d for d in config.dias_cerrados if d.empleada_id == empleada_id]


# ==================================================================== un día
def leer_franjas_del_dia(pares: Sequence[tuple[str, str]]) -> tuple[FranjaHoraria, ...]:
    """Lo escrito para un día (una o más franjas) → franjas. Mismas reglas que el horario de la semana."""
    if not any((a or "").strip() or (b or "").strip() for a, b in pares):
        raise DatosHorarioInvalidosError({"franjas": "Escribí su horario de ese día, así: 9:00 a 14:00."})
    errores: dict[str, str] = {}
    resultado = _leer_horarios({0: list(pares)}, errores)
    if errores:
        raise DatosHorarioInvalidosError({"franjas": errores["dia_0"]})
    return resultado[0]


def guardar_dia_especial(ruta_config: str | Path, repo: Repositorio, *, empleada_ids: Sequence[int],
                         fecha: date | None, franjas: Sequence[tuple[str, str]], motivo: str | None,
                         ahora: datetime, original: date | None = None) -> HorarioGuardado:
    """Otro horario un día, para una o varias. Si ya tenían uno ese día, se reemplaza.

    ``original``: al cambiar la fecha de uno ya cargado (de la primera de ``empleada_ids``), se saca el de esa fecha.
    """
    config = cargar_config(ruta_config)
    hoy = ahora.astimezone(config.zona_horaria).date()
    errores: dict[str, str] = {}
    empleadas = []
    for i in dict.fromkeys(empleada_ids):
        try:
            empleadas.append(_empleada(config, i))
        except KeyError:
            continue
    if not empleadas:
        errores["empleadas"] = "Elegí para quién es."
    if fecha is None:
        errores["fecha"] = "Elegí el día."
    elif fecha < hoy:
        errores["fecha"] = "Ese día ya pasó."
    try:
        leidas = leer_franjas_del_dia(franjas)
    except DatosHorarioInvalidosError as exc:
        errores.update(exc.errores)
        leidas = ()
    if fecha is not None and not errores:
        for e in empleadas:
            libre = next((d for d in dias_sin_trabajar_de(config, e.id) if d.incluye(fecha)), None)
            if libre is not None:
                errores["fecha"] = (f"Ese día {e.nombre} no trabaja" + (f" ({libre.motivo})" if libre.motivo else "")
                                    + ": si va a venir, sacalo de sus días sin trabajar.")
                break
    if errores:
        raise DatosHorarioInvalidosError(errores)
    assert fecha is not None
    texto_motivo = limpiar_motivo(motivo)
    nuevas: dict[int, Empleada] = {}
    for n, e in enumerate(empleadas):
        sacar = {fecha} | ({original} if original is not None and n == 0 else set())
        especiales = tuple(d for d in e.dias_especiales if d.fecha not in sacar)
        nuevas[e.id] = replace(e, dias_especiales=(*especiales, DiaEspecial(fecha, leidas, texto_motivo)))
    _guardar_empleadas(ruta_config, repo, config, nuevas, hoy)
    fuera = []
    for e in empleadas:
        fuera += turnos_que_quedan_fuera(repo, config, e, nuevas[e.id], _medianoche(fecha, config),
                                         _medianoche(fecha + timedelta(days=1), config), ahora)
    return HorarioGuardado(tuple(nuevas.values()), tuple(fuera))


def quitar_dia_especial(ruta_config: str | Path, repo: Repositorio, *, empleada_id: int, fecha: date,
                        ahora: datetime) -> HorarioGuardado:
    """Ese día vuelve a tener su horario de siempre."""
    config = cargar_config(ruta_config)
    hoy = ahora.astimezone(config.zona_horaria).date()
    e = _empleada(config, empleada_id)
    if e.dia_especial(fecha) is None:
        raise DatosHorarioInvalidosError({"general": "Ese día ya no tenía otro horario."})
    nueva = replace(e, dias_especiales=tuple(d for d in e.dias_especiales if d.fecha != fecha))
    _guardar_empleadas(ruta_config, repo, config, {e.id: nueva}, hoy)
    fuera = turnos_que_quedan_fuera(repo, config, e, nueva, _medianoche(fecha, config),
                                    _medianoche(fecha + timedelta(days=1), config), ahora)
    return HorarioGuardado((nueva,), tuple(fuera))


def sacar_dias_especiales(ruta_config: str | Path, repo: Repositorio, *, empleada_ids: Sequence[int], desde: date,
                          hasta: date, ahora: datetime) -> None:
    """Esos días no trabajan (día sin trabajar): el otro horario que tuvieran cargado ya no corre."""
    config = cargar_config(ruta_config)
    hoy = ahora.astimezone(config.zona_horaria).date()
    nuevas = {e.id: replace(e, dias_especiales=tuple(d for d in e.dias_especiales if not desde <= d.fecha <= hasta))
              for e in config.empleadas if e.id in empleada_ids
              and any(desde <= d.fecha <= hasta for d in e.dias_especiales)}
    if nuevas:
        _guardar_empleadas(ruta_config, repo, config, nuevas, hoy)


# ==================================================================== desde una fecha
def guardar_cambio_de_horario(ruta_config: str | Path, repo: Repositorio, *, empleada_id: int, desde: date | None,
                              horarios: dict[int, list[tuple[str, str]]], ahora: datetime,
                              hasta: date | None = None, original: date | None = None) -> HorarioGuardado:
    """Su horario de la semana desde una fecha, hasta otra (después vuelve el de antes) o hasta nuevo aviso.
    Si ya había uno desde ese día, se reemplaza.

    ``original``: al cambiar la fecha de uno ya cargado, se saca el de esa fecha.
    """
    config = cargar_config(ruta_config)
    hoy = ahora.astimezone(config.zona_horaria).date()
    e = _empleada(config, empleada_id)
    errores: dict[str, str] = {}
    if desde is None:
        errores["desde"] = "Elegí desde qué día."
    elif desde < hoy and desde != original:  # uno que ya empezó se puede cambiar (por ejemplo, alargarlo)
        errores["desde"] = "Ese día ya pasó."
    elif hasta is not None and hasta < desde:
        errores["cambio_hasta"] = "El último día no puede ser antes del primero."
    elif hasta is not None and hasta < hoy:
        errores["cambio_hasta"] = "Ese día ya pasó."
    semana = _leer_horarios(horarios, errores)
    if not semana and not any(k.startswith("dia_") for k in errores):
        errores["horarios"] = "Marcá al menos un día y cargá su horario."
    if errores:
        raise DatosHorarioInvalidosError(errores)
    assert desde is not None
    sacar = {desde} | ({original} if original is not None else set())
    cambios = tuple(c for c in e.cambios_de_horario if c.desde not in sacar)
    nueva = replace(e, cambios_de_horario=(*cambios, CambioDeHorario(desde, semana, hasta)))
    _guardar_empleadas(ruta_config, repo, config, {e.id: nueva}, hoy)
    fuera = turnos_que_quedan_fuera(repo, config, e, nueva, _medianoche(min(desde, original or desde), config),
                                    _medianoche(hoy, config) + HORIZONTE, ahora)
    return HorarioGuardado((nueva,), tuple(fuera))


def quitar_cambio_de_horario(ruta_config: str | Path, repo: Repositorio, *, empleada_id: int, desde: date,
                             ahora: datetime) -> HorarioGuardado:
    """Desde esa fecha sigue el horario de antes."""
    config = cargar_config(ruta_config)
    hoy = ahora.astimezone(config.zona_horaria).date()
    e = _empleada(config, empleada_id)
    if not any(c.desde == desde for c in e.cambios_de_horario):
        raise DatosHorarioInvalidosError({"general": "Ese cambio de horario ya no estaba."})
    nueva = replace(e, cambios_de_horario=tuple(c for c in e.cambios_de_horario if c.desde != desde))
    _guardar_empleadas(ruta_config, repo, config, {e.id: nueva}, hoy)
    fuera = turnos_que_quedan_fuera(repo, config, e, nueva, _medianoche(desde, config),
                                    _medianoche(hoy, config) + HORIZONTE, ahora)
    return HorarioGuardado((nueva,), tuple(fuera))


def nombre_es_de_una_empleada(config: ConfigSistema, texto: str) -> bool:
    return any(normalizar_texto_busqueda(texto) == normalizar_texto_busqueda(e.nombre) for e in config.empleadas)
