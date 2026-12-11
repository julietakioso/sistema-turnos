"""Horario del local, feriados y días sin trabajar: cuándo se dan turnos y qué es sobreturno.

Fuera del horario del local (antes de abrir, después de cerrar, los días que no abre y los feriados)
no se ofrecen horarios ni tiempo libre y la sincronización no deja `LIBRE`. Se puede agendar igual:
avisa que es sobreturno y pide confirmar.

Para los cálculos, el local cerrado se trata como bloqueos de todo el local que no se guardan
(``cierres_del_local``); el último turno del día se controla aparte (``ultimo_inicio_del_dia``).

Un día sin trabajar puede ser de todo el local (feriado o cerrado) o de una sola empleada (vacaciones,
un día libre). El de una empleada saca sus LIBRE y su tiempo libre esos días (también es un bloqueo que
no se guarda, solo de ella) y en el Calendar se ve como «NO DISPONIBLE - motivo - Empleada».
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from turnos.modelos import Bloqueo, ConfigSistema, DiaCerrado, Empleada, HorarioLocal, clave_de_nombre

DIAS_PLURAL = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábados", "domingos")
VISTA_DESDE, VISTA_HASTA = time(9), time(19, 30)  # sin horario cargado


def _hora(h: time) -> str:
    return f"{h.hour}:{h.minute:02d}"


def dia_cerrado(config: ConfigSistema, fecha: date) -> DiaCerrado | None:
    """El feriado o día sin trabajar de todo el local que cae ese día, si hay."""
    return next((d for d in config.dias_cerrados if d.empleada_id is None and d.incluye(fecha)), None)


def dia_sin_trabajar(config: ConfigSistema, empleada_id: int, fecha: date) -> DiaCerrado | None:
    """El día sin trabajar de esa empleada (no del local) que cae ese día, si hay."""
    return next((d for d in config.dias_cerrados if d.empleada_id == empleada_id and d.incluye(fecha)), None)


def motivo_cerrado(config: ConfigSistema, fecha: date) -> str | None:
    """Por qué el local no abre ese día; None si abre."""
    d = dia_cerrado(config, fecha)
    if d is not None:
        return f"el {fecha.day}/{fecha.month} el local está cerrado" + (f" ({d.motivo})" if d.motivo else "")
    if config.horario_local is not None and config.horario_local.get(fecha.weekday()) is None:
        return f"el local no abre los {DIAS_PLURAL[fecha.weekday()]}"
    return None


def horario_del_dia(config: ConfigSistema, fecha: date) -> HorarioLocal | None:
    """El horario cargado para ese día; None si no abre o si todavía no se cargó el horario del local."""
    if config.horario_local is None or motivo_cerrado(config, fecha) is not None:
        return None
    return config.horario_local.get(fecha.weekday())


def ultimo_inicio_del_dia(config: ConfigSistema, fecha: date) -> time:
    """Hasta qué hora pueden empezar los turnos ese día (más tarde es sobreturno)."""
    h = horario_del_dia(config, fecha)
    return h.ultimo_turno if h is not None else config.ultimo_turno


def cierres_del_local(config: ConfigSistema, fecha: date, tz: ZoneInfo) -> list[Bloqueo]:
    """El local cerrado como bloqueos de todo el local: el día entero, o antes de abrir y después de cerrar.

    Los días sin trabajar de cada empleada van también, como bloqueos de ella de todo el día.
    """
    inicio_dia = datetime.combine(fecha, time(0), tzinfo=tz)
    fin_dia = datetime.combine(fecha + timedelta(days=1), time(0), tzinfo=tz)
    de_ellas = [Bloqueo(inicio_dia, fin_dia, d.empleada_id, motivo=d.motivo or "no trabaja")
                for d in config.dias_cerrados if d.empleada_id is not None and d.incluye(fecha)]
    return _cierres_del_local(config, fecha, inicio_dia, fin_dia, tz) + de_ellas


def _cierres_del_local(config: ConfigSistema, fecha: date, inicio_dia: datetime, fin_dia: datetime,
                       tz: ZoneInfo) -> list[Bloqueo]:
    if motivo_cerrado(config, fecha) is not None:
        return [Bloqueo(inicio_dia, fin_dia, None, motivo="local cerrado")]
    h = horario_del_dia(config, fecha)
    if h is None:
        return []
    cierres = []
    abre, cierra = datetime.combine(fecha, h.abre, tzinfo=tz), datetime.combine(fecha, h.cierra, tzinfo=tz)
    if abre > inicio_dia:
        cierres.append(Bloqueo(inicio_dia, abre, None, motivo="antes de abrir"))
    if cierra < fin_dia:
        cierres.append(Bloqueo(cierra, fin_dia, None, motivo="después de cerrar"))
    return cierres


def rango_de_la_vista(config: ConfigSistema, fecha: date) -> tuple[time, time]:
    """De qué hora a qué hora se ve el día en la Agenda (después se amplía si hay turnos fuera)."""
    h = horario_del_dia(config, fecha)
    if h is None:
        return VISTA_DESDE, VISTA_HASTA
    if h.cierra.minute == 0:
        hasta = h.cierra
    elif h.cierra.hour < 23:
        hasta = time(h.cierra.hour + 1)
    else:
        hasta = time(23, 59)
    return time(h.abre.hour), hasta


def avisos_del_local(config: ConfigSistema, fecha: date, inicio: datetime, fin: datetime, tz: ZoneInfo, *,
                     controlar_inicio: bool = True) -> list[str]:
    """Avisos de sobreturno por el horario del local, para confirmar antes de agendar (RF5).

    Sobreturno es solo esto: el horario de cada empleada no cuenta (se avisa aparte, sin ser sobreturno).
    ``controlar_inicio``: en Dos juntos, el inicio se controla solo en el 1° turno.
    """
    motivo = motivo_cerrado(config, fecha)
    if motivo is not None:
        return [f"Es sobreturno: {motivo}."] if controlar_inicio else []
    empieza = inicio.astimezone(tz).time()
    h = horario_del_dia(config, fecha)
    avisos = []
    if h is not None and controlar_inicio and empieza < h.abre:
        avisos.append(f"Es sobreturno: el local abre a las {_hora(h.abre)}.")
    ultimo = ultimo_inicio_del_dia(config, fecha)
    if controlar_inicio and empieza > ultimo:
        avisos.append(f"Es sobreturno: el último turno se da a las {_hora(ultimo)}.")
    if h is not None and fin > datetime.combine(fecha, h.cierra, tzinfo=tz):
        avisos.append(f"Es sobreturno: el local cierra a las {_hora(h.cierra)}.")
    return avisos


def es_sobreturno(config: ConfigSistema, inicio: datetime, fin: datetime) -> bool:
    """El turno queda fuera del horario del local (antes de abrir, después del último turno o del cierre)."""
    tz = config.zona_horaria
    return bool(avisos_del_local(config, inicio.astimezone(tz).date(), inicio, fin, tz))


def horario_sugerido(config: ConfigSistema) -> dict[int, HorarioLocal | None]:
    """Para cargarlo la primera vez: abre con la primera que llega y cierra con la última que se va.

    El último turno es el de siempre, o una hora antes del cierre si cierra antes.
    """
    sugerido: dict[int, HorarioLocal | None] = {}
    for dia in range(7):
        franjas = [f for e in config.empleadas for f in e.horarios_por_dia.get(dia, ())]
        if not franjas:
            sugerido[dia] = None
            continue
        abre, cierra = min(f.inicio for f in franjas), max(f.fin for f in franjas)
        una_hora_antes = (datetime.combine(date(2000, 1, 2), cierra) - timedelta(hours=1)).time()
        ultimo = max(abre, min(config.ultimo_turno, una_hora_antes))
        sugerido[dia] = HorarioLocal(abre, cierra, ultimo)
    return sugerido


# ==================================================================== cambios desde Nosotras
class DatosLocalInvalidosError(ValueError):
    """Hay campos para corregir. ``errores`` va de nombre de campo a mensaje."""

    def __init__(self, errores: dict[str, str]) -> None:
        super().__init__(" ".join(errores.values()))
        self.errores = errores


def leer_horario_local(campos: dict[int, tuple[str | None, str | None, str | None, bool]]) -> dict[int, HorarioLocal | None]:
    """De lo escrito en Nosotras (por día: abre, cierra, último turno y si no abre) al horario del local."""
    from turnos.empleadas import leer_hora  # acá para no cruzar imports al cargar

    horario: dict[int, HorarioLocal | None] = {}
    errores: dict[str, str] = {}
    for dia in range(7):
        abre, cierra, ultimo, no_abre = campos.get(dia, (None, None, None, True))
        if no_abre:
            horario[dia] = None
            continue
        horas = [leer_hora(abre), leer_hora(cierra), leer_hora(ultimo)]
        if any(h is None for h in horas):
            errores[f"dia{dia}"] = "Completá a qué hora abre, cierra y el último turno (por ejemplo 9:00, 19:30 y 18:30)."
            continue
        try:
            horario[dia] = HorarioLocal(*horas)  # type: ignore[arg-type]
        except ValueError as exc:
            errores[f"dia{dia}"] = str(exc)
    if not errores and all(h is None for h in horario.values()):
        errores["general"] = "El local tiene que abrir al menos un día."
    if errores:
        raise DatosLocalInvalidosError(errores)
    return horario


def turnos_fuera_del_horario(repo, config: ConfigSistema, desde: datetime, hasta: datetime) -> list:  # noqa: ANN001
    """Turnos ya agendados que quedan fuera del horario del local (para avisar al cambiarlo)."""
    tz = config.zona_horaria
    fuera = []
    for g in repo.turnos_entre(desde, hasta):
        fecha = g.turno.inicio.astimezone(tz).date()
        if avisos_del_local(config, fecha, g.turno.inicio, g.turno.fin, tz):
            fuera.append(g)
    return fuera


MAX_DIAS_CERRADOS = 366


def leer_dia_cerrado(*, desde: date | None, hasta: date | None, motivo: str | None, hoy: date,
                     existentes: tuple[DiaCerrado, ...], empleada: Empleada | None = None,
                     empleadas: tuple[Empleada, ...] = ()) -> tuple[date, date, str]:
    """Valida un feriado o día sin trabajar, del local o de una empleada. Devuelve (desde, hasta, motivo limpio).

    Solo se controla que no se pise con otro del mismo (el local o esa empleada): unas vacaciones de una
    empleada pueden incluir un feriado del local.
    """
    errores: dict[str, str] = {}
    de_quien = empleada.id if empleada is not None else None
    existentes = tuple(d for d in existentes if d.empleada_id == de_quien)
    hasta = hasta or desde
    limpio = " ".join(re.sub(r"[-–—]", " ", motivo or "").split())[:60]
    limpio = limpio[:1].upper() + limpio[1:]
    if desde is None:
        errores["desde"] = "Elegí el día."
    elif hasta is not None and hasta < desde:
        errores["hasta"] = "El último día no puede ser antes del primero."
    elif hasta is not None and (hasta - desde).days >= MAX_DIAS_CERRADOS:
        errores["hasta"] = "Como mucho un año seguido."
    elif hasta is not None and hasta < hoy:
        errores["desde"] = "Esos días ya pasaron."
    elif hasta is not None:
        pisa = next((d for d in existentes if d.desde <= hasta and desde <= d.hasta), None)
        if pisa is not None:
            errores["desde"] = f"Ya está cargado {describir_dias(pisa.desde, pisa.hasta)}" + \
                (f" ({pisa.motivo})." if pisa.motivo else ".")
    if empleada is not None and any(clave_de_nombre(limpio) == clave_de_nombre(e.nombre) for e in empleadas):
        # En el título («NO DISPONIBLE - motivo - Empleada») se tomaría como el nombre de la que no está.
        errores["motivo"] = "El motivo no puede ser el nombre de una empleada."
    if errores:
        raise DatosLocalInvalidosError(errores)
    assert desde is not None and hasta is not None
    return desde, hasta, limpio


_DIAS_CORTOS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")


def describir_dias(desde: date, hasta: date) -> str:
    """«el jue 25/12» o «del mié 31/12 al vie 2/1»."""
    dia = f"{_DIAS_CORTOS[desde.weekday()]} {desde.day}/{desde.month}"
    if hasta == desde:
        return f"el {dia}"
    return f"del {dia} al {_DIAS_CORTOS[hasta.weekday()]} {hasta.day}/{hasta.month}"


def titulo_dia_cerrado(feriado: bool, motivo: str, empleada: Empleada | None = None) -> str:
    """Como lo reconoce la sincronización: «FERIADO - Navidad», «CERRADO - Vacaciones» (todo el local) o
    «NO DISPONIBLE - Vacaciones - Juli» (solo ella)."""
    if empleada is not None:
        return f"NO DISPONIBLE - {motivo} - {empleada.nombre}" if motivo else f"NO DISPONIBLE - {empleada.nombre}"
    prefijo = "FERIADO" if feriado else "CERRADO"
    return f"{prefijo} - {motivo}" if motivo else prefijo


# ==================================================================== bloqueos de unas horas
def leer_bloqueo_horas(*, fecha: date | None, desde: time | None, hasta: time | None, motivo: str | None,
                       ahora: datetime, tz: ZoneInfo, empleada: Empleada | None = None,
                       empleadas: tuple[Empleada, ...] = ()) -> tuple[datetime, datetime, str]:
    """Valida un bloqueo de unas horas (médico de 15 a 17), de una empleada o de todo el local.

    Devuelve (inicio, fin, motivo limpio). Los días enteros se cargan en «Feriados y días sin trabajar».
    """
    errores: dict[str, str] = {}
    limpio = " ".join(re.sub(r"[-–—]", " ", motivo or "").split())[:60]
    limpio = limpio[:1].upper() + limpio[1:]
    if fecha is None:
        errores["fecha"] = "Elegí el día."
    if desde is None or hasta is None:
        errores["horario"] = "Escribí desde y hasta qué hora (por ejemplo 15:00 y 17:00)."
    elif hasta <= desde:
        errores["horario"] = "La hora de fin tiene que ser después de la de inicio."
    if empleada is not None and any(clave_de_nombre(limpio) == clave_de_nombre(e.nombre) for e in empleadas):
        errores["motivo"] = "El motivo no puede ser el nombre de una empleada."
    inicio = fin = None
    if fecha is not None and desde is not None and hasta is not None and "horario" not in errores:
        inicio, fin = datetime.combine(fecha, desde, tzinfo=tz), datetime.combine(fecha, hasta, tzinfo=tz)
        if fin <= ahora:
            errores["fecha"] = "Ese horario ya pasó."
    if errores:
        raise DatosLocalInvalidosError(errores)
    assert inicio is not None and fin is not None
    return inicio, fin, limpio


def titulo_bloqueo_horas(motivo: str, empleada: Empleada | None = None) -> str:
    """Como lo reconoce la sincronización: «NO DISPONIBLE - Médico - Juli» o «CERRADO - Reunión» (todo el local)."""
    if empleada is not None:
        return f"NO DISPONIBLE - {motivo} - {empleada.nombre}" if motivo else f"NO DISPONIBLE - {empleada.nombre}"
    return f"CERRADO - {motivo}" if motivo else "CERRADO"


def es_bloqueo_de_horas(b: Bloqueo, tz: ZoneInfo) -> bool:
    """Un bloqueo con horario (no de día completo: esos son de medianoche a medianoche)."""
    inicio, fin = b.inicio.astimezone(tz), b.fin.astimezone(tz)
    return not (inicio.time() == time(0) and fin.time() == time(0))


def describir_horas(inicio: datetime, fin: datetime, tz: ZoneInfo) -> str:
    """«el mié 9/12 de 15:00 a 17:00»."""
    i, f = inicio.astimezone(tz), fin.astimezone(tz)
    cuando = describir_dias(i.date(), i.date())
    if f.date() != i.date():
        return f"{cuando} {_hora(i.time())} hasta el {_DIAS_CORTOS[f.weekday()]} {f.day}/{f.month} {_hora(f.time())}"
    return f"{cuando} de {_hora(i.time())} a {_hora(f.time())}"
