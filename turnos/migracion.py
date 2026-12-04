"""Migración única de los LIBRE repetidos a LIBRE sueltos (RF8, Etapa 3).

Hoy el local tiene los ``LIBRE`` cargados como series semanales y las empleadas agendan
sobreescribiendo una ocurrencia. El sistema necesita ``LIBRE`` sueltos para poder recalcularlos.
Desde el corte (``fecha_implementacion`` o ahora, lo que sea más tarde) y nunca hacia atrás:

1. Busca las series ``LIBRE`` y sus ocurrencias futuras que ya son turnos (sobreescritas) o que caen
   fuera del horario de la empleada (un «Turno libre» para avisar que ese día sí va a estar).
2. Copia cada una como evento suelto (mismo título, color, descripción y horario) y verifica que
   estén todas las copias. Si falta alguna, se detiene sin cortar nada. Las de fuera de horario se
   copian solo dentro de las semanas de LIBRE del sistema y después quedan en Verificación.
3. Recién ahí corta las series en el corte (o las borra, si empezaban después) y limpia las
   ocurrencias que hayan quedado colgadas.
4. Después, la sincronización genera los ``LIBRE`` sueltos con la regla de siempre (RF9).

Se puede volver a correr: las copias tienen un ID fijo derivado de la ocurrencia original, así
que no se duplican, y una serie ya cortada no tiene nada para migrar.
"""

from __future__ import annotations

import base64
import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone

from turnos.agenda import verificar_fuera_de_franja
from turnos.calendario_google import ClienteCalendar, EventoCalendar, EventoNoEncontradoError, SerieCalendar
from turnos.config import ConfigSistema
from turnos.modelos import Empleada
from turnos.repositorio import Repositorio
from turnos.titulos import TipoEventoCalendar, es_titulo_libre, interpretar_evento_calendar

MESES_POR_DEFECTO = 24  # hasta dónde buscar ocurrencias sobreescritas de cada serie


class MigracionDetenida(Exception):
    """La migración se frenó antes de cortar las series (no se perdió ningún turno)."""


def id_copia(evento_id: str) -> str:
    """ID fijo para la copia de una ocurrencia: si se corre dos veces, no se duplica."""
    resumen = base64.b32hexencode(hashlib.sha1(evento_id.encode()).digest()).decode().lower().rstrip("=")
    return f"mig{resumen}"


@dataclass
class SerieLibre:
    serie: SerieCalendar
    empleada: Empleada | None
    libres: list[EventoCalendar] = field(default_factory=list)  # ocurrencias que siguen siendo LIBRE
    sobreescritas: list[EventoCalendar] = field(default_factory=list)  # ya son turnos: se copian
    fuera_de_horario: list[EventoCalendar] = field(default_factory=list)  # «ese día voy a estar»: se copian
    fuera_de_horario_lejos: int = 0  # más allá de las semanas de LIBRE: no se copian (ver el horario)
    por_las_repeticiones: bool = False  # la empleada sale del color de sus repeticiones, no de la serie

    @property
    def id(self) -> str:
        return self.serie.evento.id


@dataclass
class PlanMigracion:
    corte: datetime
    hasta: datetime
    series: list[SerieLibre]  # se migran
    sin_empleada: list[SerieLibre]  # no se tocan: no se sabe de quién son

    @property
    def copias(self) -> list[EventoCalendar]:
        return [o for s in self.series for o in (*s.sobreescritas, *s.fuera_de_horario)]


@dataclass
class ResultadoMigracion:
    copias: dict[str, str] = field(default_factory=dict)  # ocurrencia original -> copia suelta
    series_cortadas: int = 0
    series_borradas: int = 0
    ocurrencias_limpiadas: int = 0


def reglas_cortadas(reglas: tuple[str, ...], corte: datetime) -> list[str]:
    """Las reglas de la serie, con la repetición terminando justo antes del corte."""
    hasta = (corte - timedelta(seconds=1)).astimezone(timezone.utc)
    nuevo_hasta = hasta.strftime("%Y%m%dT%H%M%SZ")
    salida = []
    for regla in reglas:
        if not regla.upper().startswith("RRULE:"):
            salida.append(regla)
            continue
        partes = [p for p in regla[6:].split(";") if p]
        anterior = next((p[6:] for p in partes if p.upper().startswith("UNTIL=")), None)
        partes = [p for p in partes if not p.upper().startswith(("UNTIL=", "COUNT="))]
        if anterior and len(anterior) == 16 and anterior < nuevo_hasta:
            nuevo = anterior  # ya terminaba antes: no se alarga
        else:
            nuevo = nuevo_hasta
        salida.append("RRULE:" + ";".join([*partes, f"UNTIL={nuevo}"]))
    return salida


def empleada_de_las_repeticiones(ocurrencias: list[EventoCalendar], empleadas: list[Empleada]) -> Empleada | None:
    """De quién son los LIBRE de una serie cuando la serie no tiene el color de ninguna empleada.

    Pasa si se le cambió el color a una sola repetición («este evento»): la serie queda sin color y la
    repetición con el de la empleada. Se toma la empleada que más aparece en sus LIBRE. Es el mismo
    criterio de la sincronización, que frena los LIBRE si ve una repetición con color: así no se traban.
    """
    vistas = Counter()
    por_id: dict[int, Empleada] = {}
    for o in ocurrencias:
        if not es_titulo_libre(o.titulo, empleadas):
            continue
        emp = interpretar_evento_calendar(o.titulo, o.color, empleadas, []).empleada
        if emp is not None:
            vistas[emp.id] += 1
            por_id[emp.id] = emp
    return por_id[vistas.most_common(1)[0][0]] if vistas else None


def planificar(cliente: ClienteCalendar, config: ConfigSistema, ahora: datetime,
               meses: int = MESES_POR_DEFECTO) -> PlanMigracion:
    """Qué haría la migración, sin escribir nada."""
    tz = config.zona_horaria
    implementacion = datetime.combine(config.fecha_implementacion, time(0), tzinfo=tz)
    corte = max(ahora.astimezone(tz).replace(microsecond=0), implementacion)
    hasta = corte + timedelta(days=31 * meses)
    empleadas = list(config.empleadas)

    por_serie: dict[str, list[EventoCalendar]] = defaultdict(list)
    for ev in cliente.listar_eventos(corte, hasta):
        if ev.evento_recurrente_id and ev.inicio >= corte and ev.estado != "cancelled":
            por_serie[ev.evento_recurrente_id].append(ev)

    series: list[SerieLibre] = []
    sin_empleada: list[SerieLibre] = []
    for serie_id, ocurrencias in por_serie.items():
        try:
            serie = cliente.obtener_serie(serie_id)
        except EventoNoEncontradoError:
            continue
        interp = interpretar_evento_calendar(serie.evento.titulo, serie.evento.color, empleadas, [])
        if interp.tipo != TipoEventoCalendar.LIBRE:
            continue  # series de turnos u otras cosas: no son de la migración
        empleada = interp.empleada or empleada_de_las_repeticiones(ocurrencias, empleadas)
        plan = SerieLibre(serie=serie, empleada=empleada,
                          por_las_repeticiones=interp.empleada is None and empleada is not None)
        semanas_libre = corte + timedelta(weeks=config.semanas_libre_adelante)
        for o in sorted(ocurrencias, key=lambda e: e.inicio):
            if not es_titulo_libre(o.titulo, empleadas):
                plan.sobreescritas.append(o)
            elif empleada is not None and verificar_fuera_de_franja(empleada, o.inicio, o.fin, tz):
                # Fuera de su horario: alguien avisó que ese día va a estar. No se pierde: queda suelto.
                if o.inicio < semanas_libre:
                    plan.fuera_de_horario.append(o)
                else:
                    plan.fuera_de_horario_lejos += 1
            else:
                plan.libres.append(o)
        (series if plan.empleada is not None else sin_empleada).append(plan)
    series.sort(key=lambda s: (s.serie.evento.inicio.weekday(), s.serie.evento.inicio.time(), s.id))
    return PlanMigracion(corte=corte, hasta=hasta, series=series, sin_empleada=sin_empleada)


def migrar(cliente: ClienteCalendar, config: ConfigSistema, plan: PlanMigracion,
           repo: Repositorio | None = None) -> ResultadoMigracion:
    """Hace la migración del plan. Lanza MigracionDetenida si no puede asegurar las copias."""
    r = ResultadoMigracion()
    # 1) Copias sueltas de las ocurrencias que ya son turnos
    for o in plan.copias:
        if o.todo_el_dia:
            copia = cliente.crear_evento_dia_completo(o.titulo, o.inicio.date(), (o.fin - timedelta(days=1)).date(),
                                                      color_id=o.color, descripcion=o.descripcion,
                                                      evento_id=id_copia(o.id))
        else:
            copia = cliente.crear_evento(o.titulo, o.inicio, o.fin, color_id=o.color, descripcion=o.descripcion,
                                         evento_id=id_copia(o.id))
        r.copias[o.id] = copia.id

    # 2) Verificar que estén todas antes de tocar las series
    faltan = []
    for o in plan.copias:
        try:
            copia = cliente.obtener_evento(r.copias[o.id])
        except EventoNoEncontradoError:
            faltan.append(o)
            continue
        if (copia.titulo, copia.inicio, copia.fin) != (o.titulo, o.inicio, o.fin) or copia.es_de_serie:
            faltan.append(o)
    if faltan or len(r.copias) != len(plan.copias):
        detalle = ", ".join(f"«{o.titulo}» {o.inicio:%d/%m %H:%M}" for o in faltan[:5])
        raise MigracionDetenida(
            f"No se pudieron confirmar {len(faltan)} de {len(plan.copias)} copias ({detalle}). "
            "No se cortó ninguna serie: se puede volver a correr."
        )
    if repo is not None:
        for original, copia in r.copias.items():
            repo.cambiar_evento_de_turno(original, copia)
        repo.commit()

    # 3) Cortar las series (o borrarlas, si empezaban después del corte)
    for s in plan.series:
        if s.serie.evento.inicio >= plan.corte:
            cliente.borrar_evento(s.id)
            r.series_borradas += 1
        else:
            cliente.cambiar_recurrencia(s.id, reglas_cortadas(s.serie.reglas, plan.corte),
                                        etag_esperado=s.serie.evento.etag)
            r.series_cortadas += 1

    # 4) Ocurrencias que hayan quedado colgadas después del corte (ya copiadas o LIBRE)
    ids = {s.id for s in plan.series}
    empleadas = list(config.empleadas)
    for ev in cliente.listar_eventos(plan.corte, plan.hasta):
        if ev.evento_recurrente_id in ids and ev.inicio >= plan.corte:
            if ev.id in r.copias or es_titulo_libre(ev.titulo, empleadas):
                cliente.borrar_evento(ev.id)
                r.ocurrencias_limpiadas += 1
    return r
