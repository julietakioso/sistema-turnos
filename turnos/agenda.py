"""Lógica de agenda: disponibilidad, huecos cortos, LIBRE, bloqueos y turnos combinados."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from turnos.modelos import (
    BloqueLibre,
    Bloqueo,
    Empleada,
    EstadoTurno,
    Intervalo,
    Turno,
)

DURACION_MINIMA_MIN = 15
DURACION_MAXIMA_MIN = 120
PASO_MIN = 15
HUECO_CORTO_MAX_MIN = 30  # Hueco corto: únicamente 15 min o 30 min (RF4)
MAX_SERVICIOS_SIMULTANEOS_CLIENTA = 2


@dataclass(frozen=True)
class HorarioSugerido:
    inicio: datetime
    fin: datetime
    es_hueco_corto: bool


@dataclass(frozen=True)
class DiffBloquesLibre:
    conservar: tuple[BloqueLibre, ...]
    borrar: tuple[BloqueLibre, ...]
    crear: tuple[Intervalo, ...]


@dataclass(frozen=True)
class ResultadoSimultaneos:
    permitido: bool
    requiere_confirmacion: bool
    turnos_superpuestos: tuple[Turno, ...]


@dataclass(frozen=True)
class ResultadoChoque:
    turnos_en_conflicto: tuple[Turno, ...]
    bloqueos_en_conflicto: tuple[Bloqueo, ...]

    @property
    def hay_choque(self) -> bool:
        return bool(self.turnos_en_conflicto or self.bloqueos_en_conflicto)


@dataclass(frozen=True)
class OpcionTurnoSeguido:
    inicio_a: datetime
    fin_a: datetime
    inicio_b: datetime
    fin_b: datetime
    aviso_simultaneo_clienta: bool = False


def validar_duracion_min(duracion_min: int) -> None:
    if (
        duracion_min < DURACION_MINIMA_MIN
        or duracion_min > DURACION_MAXIMA_MIN
        or duracion_min % PASO_MIN != 0
    ):
        raise ValueError(
            f"La duración debe estar entre {DURACION_MINIMA_MIN} y {DURACION_MAXIMA_MIN} minutos, "
            f"en múltiplos de {PASO_MIN} (recibido: {duracion_min})."
        )


def unir_intervalos(intervalos: Sequence[Intervalo]) -> list[Intervalo]:
    """Une intervalos superpuestos o pegados (maneja sobreturnos y bloqueos solapados)."""
    if not intervalos:
        return []
    ordenados = sorted(intervalos, key=lambda i: (i.inicio, i.fin))
    unidos: list[Intervalo] = [ordenados[0]]
    for actual in ordenados[1:]:
        ultimo = unidos[-1]
        if actual.inicio <= ultimo.fin:
            unidos[-1] = Intervalo(ultimo.inicio, max(ultimo.fin, actual.fin))
        else:
            unidos.append(actual)
    return unidos


def restar_intervalos(base: Intervalo, ocupados: Sequence[Intervalo]) -> list[Intervalo]:
    """Resta una lista de intervalos ocupados a una franja base."""
    recortados: list[Intervalo] = []
    for o in ocupados:
        ini = max(base.inicio, o.inicio)
        fin = min(base.fin, o.fin)
        if ini < fin:
            recortados.append(Intervalo(ini, fin))

    unidos = unir_intervalos(recortados)
    libres: list[Intervalo] = []
    cursor = base.inicio
    for ocupado in unidos:
        if cursor < ocupado.inicio:
            libres.append(Intervalo(cursor, ocupado.inicio))
        cursor = max(cursor, ocupado.fin)
    if cursor < base.fin:
        libres.append(Intervalo(cursor, base.fin))
    return libres


def antes_del_ultimo(inicio: datetime, ultimo_inicio: time | None, tz: ZoneInfo) -> bool:
    """El turno arranca a más tardar en el último horario del día (más tarde es sobreturno)."""
    return ultimo_inicio is None or inicio.astimezone(tz).time() <= ultimo_inicio


def _redondear_arriba_15(dt: datetime) -> datetime:
    segundos = dt.minute * 60 + dt.second + (1 if dt.microsecond else 0)
    resto = segundos % (PASO_MIN * 60)
    base = dt.replace(second=0, microsecond=0)
    if resto == 0 and dt.second == 0 and dt.microsecond == 0:
        return base
    minutos_faltantes = PASO_MIN - (dt.minute % PASO_MIN)
    return base + timedelta(minutes=minutos_faltantes)


def calcular_tramos_libres_dia(
    empleada: Empleada,
    fecha: date,
    turnos: Sequence[Turno],
    bloqueos: Sequence[Bloqueo],
    tz: ZoneInfo,
) -> list[Intervalo]:
    """Calcula los tramos libres reales de una empleada en un día (franja - turnos - bloqueos).

    - Resta siempre TODOS los turnos activos y bloqueos que se superpongan con la franja del día,
      sin descartar los que ya terminaron, para que los bloques posteriores se mantengan pegados
      al final real del turno anterior (RF2 y RF9) sin correrse a medida que avanza la tarde.
    - Solo considera turnos con estado ACTIVO (cancelado e ignorado no ocupan horario).
    - Descuenta turnos en conflicto RF17 donde esta empleada es principal o secundaria.
    - Descuenta bloqueos de esta empleada y bloqueos de todo el local (empleada_id=None).
    """
    franjas = empleada.franjas_para_fecha(fecha, tz)
    if not franjas:
        return []

    ocupados: list[Intervalo] = []
    for turno in turnos:
        if turno.estado != EstadoTurno.ACTIVO:
            continue
        if not turno.afecta_a_empleada(empleada.id):
            continue
        ocupados.append(turno.intervalo)

    for bloqueo in bloqueos:
        if not bloqueo.aplica_a_empleada(empleada.id):
            continue
        ocupados.append(bloqueo.intervalo)

    libres: list[Intervalo] = []
    for franja in franjas:
        libres.extend(restar_intervalos(franja, ocupados))
    return libres


def obtener_huecos_cortos(
    tramos_libres: Sequence[Intervalo],
    bloque_habitual_min: int,
) -> list[Intervalo]:
    """Devuelve únicamente los huecos cortos de 15 o 30 minutos (visibles en la app, no en Calendar, RF4).

    Un resto mayor a 30 min (por ejemplo 45 o 60 min en una empleada de 90 min) sigue siendo
    tiempo libre agenable en la app, pero no se clasifica como hueco corto.
    """
    paso = timedelta(minutes=bloque_habitual_min)
    cortos: list[Intervalo] = []
    for tramo in tramos_libres:
        bloques_enteros = tramo.duracion_min // bloque_habitual_min
        inicio_resto = tramo.inicio + paso * bloques_enteros
        if inicio_resto < tramo.fin:
            resto = Intervalo(inicio_resto, tramo.fin)
            if DURACION_MINIMA_MIN <= resto.duracion_min <= HUECO_CORTO_MAX_MIN:
                cortos.append(resto)
    return cortos


def calcular_bloques_libre_dia(
    empleada: Empleada,
    fecha: date,
    turnos: Sequence[Turno],
    bloqueos: Sequence[Bloqueo],
    tz: ZoneInfo,
    ahora: datetime | None = None,
    fecha_implementacion: date | None = None,
    ultimo_inicio: time | None = None,
) -> list[Intervalo]:
    """Calcula los bloques LIBRE de tamaño habitual para mostrar en Google Calendar (RF8-RF10).

    - Bloques consecutivos de `bloque_habitual_min` pegados al inicio del tramo libre / turno anterior.
    - Los restos más cortos que `bloque_habitual_min` no van al Calendar (RF4).
    - Solo devuelve bloques con `inicio >= ahora` (y `fecha >= fecha_implementacion` si se indica).
    - Con `ultimo_inicio`, ninguno arranca más tarde: después de esa hora es sobreturno.
    """
    if fecha_implementacion is not None and fecha < fecha_implementacion:
        return []

    tramos = calcular_tramos_libres_dia(empleada, fecha, turnos, bloqueos, tz=tz)
    paso = timedelta(minutes=empleada.bloque_habitual_min)
    bloques: list[Intervalo] = []

    for tramo in tramos:
        cursor = tramo.inicio
        while cursor + paso <= tramo.fin:
            siguiente = cursor + paso
            if (ahora is None or cursor >= ahora) and antes_del_ultimo(cursor, ultimo_inicio, tz):
                bloques.append(Intervalo(cursor, siguiente))
            cursor = siguiente

    return bloques


def diff_bloques_libre(
    actuales: Sequence[BloqueLibre],
    esperados: Sequence[Intervalo],
    ahora: datetime,
) -> DiffBloquesLibre:
    """Calcula qué bloques LIBRE conservar, borrar y crear (RF9).

    - Nunca toca ni crea bloques del pasado (`inicio < ahora`).
    - Conserva sin modificar únicamente los bloques cuyo `(inicio, fin)` coincide exactamente
      con uno de los esperados (si hubiera duplicados con el mismo horario, conserva uno y borra el resto).
    """
    esperados_futuros = [i for i in esperados if i.inicio >= ahora]
    esperados_set = {(i.inicio, i.fin) for i in esperados_futuros}
    conservar: list[BloqueLibre] = []
    borrar: list[BloqueLibre] = []
    cubiertos: set[tuple[datetime, datetime]] = set()

    for bloque in sorted(actuales, key=lambda b: (b.inicio, b.fin)):
        if bloque.inicio < ahora:
            continue
        clave = (bloque.inicio, bloque.fin)
        if clave in esperados_set and clave not in cubiertos:
            conservar.append(bloque)
            cubiertos.add(clave)
        else:
            borrar.append(bloque)

    crear = [i for i in esperados_futuros if (i.inicio, i.fin) not in cubiertos]
    return DiffBloquesLibre(
        conservar=tuple(conservar),
        borrar=tuple(borrar),
        crear=tuple(crear),
    )


def sugerir_horarios(
    empleada: Empleada,
    fecha: date,
    duracion_min: int,
    turnos: Sequence[Turno],
    bloqueos: Sequence[Bloqueo],
    tz: ZoneInfo,
    ahora: datetime | None = None,
    ultimo_inicio: time | None = None,
) -> list[HorarioSugerido]:
    """Sugiere horarios pegados al inicio libre o al turno anterior, incluyendo huecos cortos (RF1, RF2, RF4).

    Con `ultimo_inicio`, ninguno arranca más tarde (después es sobreturno).
    """
    validar_duracion_min(duracion_min)
    tramos = calcular_tramos_libres_dia(empleada, fecha, turnos, bloqueos, tz=tz)
    duracion = timedelta(minutes=duracion_min)
    salto_habitual = timedelta(minutes=empleada.bloque_habitual_min)
    max_hueco_corto = timedelta(minutes=HUECO_CORTO_MAX_MIN)
    sugerencias: list[HorarioSugerido] = []

    for tramo in tramos:
        cursor = tramo.inicio
        if ahora is not None and cursor < ahora:
            while cursor < ahora:
                cursor += salto_habitual
            if cursor + duracion > tramo.fin:
                cursor = _redondear_arriba_15(ahora)

        while cursor + duracion <= tramo.fin:
            if (ahora is None or cursor >= ahora) and antes_del_ultimo(cursor, ultimo_inicio, tz):
                # Hueco corto aplica únicamente cuando el espacio restante es de 15 o 30 minutos (RF4)
                es_hueco_corto = (tramo.fin - cursor) <= max_hueco_corto
                sugerencias.append(
                    HorarioSugerido(
                        inicio=cursor,
                        fin=cursor + duracion,
                        es_hueco_corto=es_hueco_corto,
                    )
                )
            cursor += salto_habitual

    return sugerencias


def horarios_otros(
    empleada: Empleada,
    fecha: date,
    duracion_min: int,
    turnos: Sequence[Turno],
    bloqueos: Sequence[Bloqueo],
    tz: ZoneInfo,
    ahora: datetime | None = None,
    ultimo_inicio: time | None = None,
) -> list[Intervalo]:
    """Opción OTROS: todos los inicios posibles cada 15 minutos sin chocar (RF3), hasta `ultimo_inicio`."""
    validar_duracion_min(duracion_min)
    tramos = calcular_tramos_libres_dia(empleada, fecha, turnos, bloqueos, tz=tz)
    duracion = timedelta(minutes=duracion_min)
    paso = timedelta(minutes=PASO_MIN)
    opciones: list[Intervalo] = []

    for tramo in tramos:
        inicio_efectivo = tramo.inicio
        if ahora is not None and inicio_efectivo < ahora:
            inicio_efectivo = max(inicio_efectivo, _redondear_arriba_15(ahora))
        cursor = _redondear_arriba_15(inicio_efectivo)
        while cursor + duracion <= tramo.fin and antes_del_ultimo(cursor, ultimo_inicio, tz):
            opciones.append(Intervalo(cursor, cursor + duracion))
            cursor += paso

    return opciones


def verificar_fuera_de_franja(
    empleada: Empleada,
    inicio: datetime,
    fin: datetime,
    tz: ZoneInfo,
) -> bool:
    """Devuelve True si el horario cae fuera de la franja habitual de la empleada o en un día que no atiende (RF5)."""
    intervalo = Intervalo(inicio, fin)
    inicio_local = intervalo.inicio.astimezone(tz)
    fin_local = intervalo.fin.astimezone(tz)
    if inicio_local.date() != fin_local.date():
        return True
    franjas = empleada.franjas_para_fecha(inicio_local.date(), tz)
    if not franjas:
        return True
    return not any(f.inicio <= inicio_local and fin_local <= f.fin for f in franjas)


def partes_fuera_de_franja(empleada: Empleada, inicio: datetime, fin: datetime, tz: ZoneInfo) -> list[Intervalo]:
    """Lo que queda de [inicio, fin) fuera del horario habitual de la empleada ese día (de 15 min o más).

    Un «Turno libre» puesto a mano vale solo por lo que agrega fuera de su horario: adentro, los LIBRE
    los arma el sistema.
    """
    franjas = empleada.franjas_para_fecha(inicio.astimezone(tz).date(), tz)
    return [r for r in restar_intervalos(Intervalo(inicio, fin), list(franjas))
            if r.fin - r.inicio >= timedelta(minutes=15)]


def verificar_choque_empleada(
    empleada_id: int,
    inicio: datetime,
    fin: datetime,
    turnos: Sequence[Turno],
    bloqueos: Sequence[Bloqueo],
    excluir_turno_id: int | None = None,
) -> ResultadoChoque:
    """Detecta choques con otros turnos activos (turno encima de otro, RF5) o bloqueos (RF7)."""
    buscado = Intervalo(inicio, fin)
    turnos_conflicto: list[Turno] = []
    for turno in turnos:
        if turno.estado != EstadoTurno.ACTIVO:
            continue
        if excluir_turno_id is not None and turno.id == excluir_turno_id:
            continue
        if turno.afecta_a_empleada(empleada_id) and turno.intervalo.se_superpone_con(buscado):
            turnos_conflicto.append(turno)

    bloqueos_conflicto = [
        b
        for b in bloqueos
        if b.aplica_a_empleada(empleada_id) and b.intervalo.se_superpone_con(buscado)
    ]
    return ResultadoChoque(
        turnos_en_conflicto=tuple(sorted(turnos_conflicto, key=lambda t: t.inicio)),
        bloqueos_en_conflicto=tuple(sorted(bloqueos_conflicto, key=lambda b: b.inicio)),
    )


def verificar_simultaneos_clienta(
    clienta_id: int | None,
    inicio: datetime,
    fin: datetime,
    turnos: Sequence[Turno],
    excluir_turno_id: int | None = None,
) -> ResultadoSimultaneos:
    """Valida servicios en simultáneo para una misma clienta (RF6: aviso con tope de 2).

    - 0 superpuestos: permitido sin aviso.
    - Máximo 1 superpuesto en cualquier instante: permitido con aviso confirmable (serían 2 en simultáneo).
    - 2 o más superpuestos en algún instante: no permitido (superaría el máximo de 2).
    """
    if clienta_id is None:
        return ResultadoSimultaneos(
            permitido=True, requiere_confirmacion=False, turnos_superpuestos=()
        )

    buscado = Intervalo(inicio, fin)
    superpuestos = [
        t
        for t in turnos
        if t.estado == EstadoTurno.ACTIVO
        and t.clienta_id == clienta_id
        and (excluir_turno_id is None or t.id != excluir_turno_id)
        and t.intervalo.se_superpone_con(buscado)
    ]
    superpuestos.sort(key=lambda t: t.inicio)

    if not superpuestos:
        return ResultadoSimultaneos(
            permitido=True, requiere_confirmacion=False, turnos_superpuestos=()
        )

    # Calcular la concurrencia máxima real dentro de [inicio, fin)
    eventos: list[tuple[datetime, int]] = []
    for t in superpuestos:
        eventos.append((max(t.inicio, inicio), 1))
        eventos.append((min(t.fin, fin), -1))
    eventos.sort(key=lambda e: (e[0], e[1]))
    actual = 0
    max_existentes = 0
    for _, delta in eventos:
        actual += delta
        if actual > max_existentes:
            max_existentes = actual

    if max_existentes < MAX_SERVICIOS_SIMULTANEOS_CLIENTA:
        return ResultadoSimultaneos(
            permitido=True,
            requiere_confirmacion=True,
            turnos_superpuestos=tuple(superpuestos),
        )
    return ResultadoSimultaneos(
        permitido=False,
        requiere_confirmacion=False,
        turnos_superpuestos=tuple(superpuestos),
    )


def _entra_en_tramos(inicio: datetime, fin: datetime, tramos: Sequence[Intervalo]) -> bool:
    return any(t.inicio <= inicio and fin <= t.fin for t in tramos)


def sugerir_turnos_seguidos(
    empleada_a: Empleada,
    duracion_a_min: int,
    empleada_b: Empleada,
    duracion_b_min: int,
    fecha: date,
    turnos: Sequence[Turno],
    bloqueos: Sequence[Bloqueo],
    tz: ZoneInfo,
    ahora: datetime | None = None,
    clienta_id: int | None = None,
    modo_otros: bool = False,
    ultimo_inicio: time | None = None,
) -> list[OpcionTurnoSeguido]:
    """Busca horarios donde empleada B esté libre justo cuando termina empleada A (RF6).

    Con `ultimo_inicio`, el 1° turno (cuando llega la clienta) arranca a más tardar a esa hora;
    el 2° puede empezar después.
    """
    if empleada_a.id == empleada_b.id:
        raise ValueError("Para turnos seguidos con dos empleadas, A y B deben ser distintas.")
    validar_duracion_min(duracion_a_min)
    validar_duracion_min(duracion_b_min)

    tramos_a = calcular_tramos_libres_dia(empleada_a, fecha, turnos, bloqueos, tz=tz)
    tramos_b = calcular_tramos_libres_dia(empleada_b, fecha, turnos, bloqueos, tz=tz)
    if not tramos_a or not tramos_b:
        return []

    dur_a = timedelta(minutes=duracion_a_min)
    dur_b = timedelta(minutes=duracion_b_min)

    if modo_otros:
        candidatos_inicio = [
            i.inicio
            for i in horarios_otros(empleada_a, fecha, duracion_a_min, turnos, bloqueos, tz, ahora)
        ]
    else:
        sug_a = [
            s.inicio
            for s in sugerir_horarios(empleada_a, fecha, duracion_a_min, turnos, bloqueos, tz, ahora)
        ]
        sug_b_como_inicio_a = [
            s.inicio - dur_a
            for s in sugerir_horarios(empleada_b, fecha, duracion_b_min, turnos, bloqueos, tz, ahora)
        ]
        candidatos_inicio = sorted(set(sug_a + sug_b_como_inicio_a))

    opciones: list[OpcionTurnoSeguido] = []
    for inicio_a in candidatos_inicio:
        if ahora is not None and inicio_a < ahora:
            continue
        if not antes_del_ultimo(inicio_a, ultimo_inicio, tz):
            continue
        fin_a = inicio_a + dur_a
        inicio_b = fin_a
        fin_b = inicio_b + dur_b

        if not _entra_en_tramos(inicio_a, fin_a, tramos_a):
            continue
        if not _entra_en_tramos(inicio_b, fin_b, tramos_b):
            continue

        sim_a = verificar_simultaneos_clienta(clienta_id, inicio_a, fin_a, turnos)
        sim_b = verificar_simultaneos_clienta(clienta_id, inicio_b, fin_b, turnos)
        if not sim_a.permitido or not sim_b.permitido:
            continue

        opciones.append(
            OpcionTurnoSeguido(
                inicio_a=inicio_a,
                fin_a=fin_a,
                inicio_b=inicio_b,
                fin_b=fin_b,
                aviso_simultaneo_clienta=sim_a.requiere_confirmacion or sim_b.requiere_confirmacion,
            )
        )

    return opciones


def detectar_turnos_afectados_por_bloqueo(
    bloqueo: Bloqueo,
    turnos: Sequence[Turno],
) -> list[Turno]:
    """Devuelve los turnos activos que chocan con un bloqueo para reorganizarlos (RF7).

    Nunca borra ni modifica los turnos.
    """
    afectados = [
        t
        for t in turnos
        if t.estado == EstadoTurno.ACTIVO
        and (
            bloqueo.empleada_id is None
            or t.afecta_a_empleada(bloqueo.empleada_id)
        )
        and t.intervalo.se_superpone_con(bloqueo.intervalo)
    ]
    afectados.sort(key=lambda t: t.inicio)
    return afectados


def empleadas_disponibles_para_reasignar(
    turno: Turno,
    empleadas: Sequence[Empleada],
    turnos: Sequence[Turno],
    bloqueos: Sequence[Bloqueo],
    tz: ZoneInfo,
) -> list[Empleada]:
    """Devuelve las demás empleadas que pueden cubrir exactamente ese turno sin chocar ni salir de su franja (RF7/RF16)."""
    disponibles: list[Empleada] = []
    for emp in empleadas:
        if turno.afecta_a_empleada(emp.id):
            continue
        if verificar_fuera_de_franja(emp, turno.inicio, turno.fin, tz):
            continue
        choque = verificar_choque_empleada(
            emp.id,
            turno.inicio,
            turno.fin,
            turnos,
            bloqueos,
            excluir_turno_id=turno.id,
        )
        if not choque.hay_choque:
            disponibles.append(emp)
    return disponibles
