"""Agenda: armar la vista del día y agendar turnos desde la pantalla (RF1-RF5, RF7, RF9).

El turno se crea primero en Google Calendar, con el título estándar, el color de la empleada y
propiedades privadas (origen y clienta) en el evento. Después se guarda en la base. Si en el medio
la sincronización ya lo registró, lo reconoce por esas propiedades y no queda duplicado. Los LIBRE
los acomoda la sincronización, a la que se le pide una pasada enseguida.
"""

from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta

from turnos.agenda import (
    antes_del_ultimo,
    calcular_bloques_libre_dia,
    sugerir_turnos_seguidos,
    calcular_tramos_libres_dia,
    horarios_otros,
    partes_fuera_de_franja,
    restar_intervalos,
    sugerir_horarios,
    validar_duracion_min,
    verificar_choque_empleada,
    verificar_fuera_de_franja,
    verificar_simultaneos_clienta,
)
from turnos.calendario_google import (
    ClienteCalendar,
    ErrorGoogle,
    EventoCalendar,
    EventoCambiadoError,
    EventoNoEncontradoError,
    ModoSoloLecturaError,
    nuevo_id_evento,
)
from turnos.clientas import ClientaNoEncontradaError, limpiar_nombre, obtener_clienta
from turnos.empleadas import DIAS, texto_hora
from turnos.local import (
    avisos_del_local,
    cierres_del_local,
    dia_sin_trabajar,
    es_sobreturno,
    motivo_cerrado,
    rango_de_la_vista,
    ultimo_inicio_del_dia,
)
from turnos.modelos import (
    Bloqueo,
    Clienta,
    ConfigSistema,
    Empleada,
    EstadoTurno,
    EstadoVerificacion,
    MotivoVerificacion,
    Turno,
)
from turnos.proceso_sync import pedir_sincronizacion
from turnos.repositorio import (
    ORIGEN_SISTEMA,
    PROP_CLIENTA,
    PROP_GRUPO,
    PROP_ORIGEN,
    LibreGuardado,
    Repositorio,
    TurnoGuardado,
)
from turnos.sesion_google import SesionRequeridaError, SinConexionError
from turnos.telefonos import extraer_telefono_de_texto
from turnos.titulos import (
    TipoEventoCalendar,
    formatear_titulo_estandar,
    interpretar_evento_calendar,
    normalizar_texto_busqueda,
)

DURACIONES = (15, 30, 45, 60, 75, 90, 105, 120)
HORA_DESDE, HORA_HASTA = time(9), time(19, 30)  # la vista del día se amplía si hace falta (RF7)
_DIAS_MIN = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábados", "domingos")


class NoSePuedeAgendar(ValueError):
    """El turno no se puede agendar (dato inválido, horario pasado, sin conexión, solo lectura…)."""


class AvisosAlAgendar(ValueError):
    """El turno se puede agendar, pero antes hay que confirmar los avisos (RF5, RF6)."""

    def __init__(self, avisos: list[str]) -> None:
        super().__init__(" ".join(avisos))
        self.avisos = avisos


def texto_duracion(minutos: int) -> str:
    horas, resto = divmod(minutos, 60)
    if horas and resto:
        return f"{horas}h{resto:02d}"
    return f"{horas}h" if horas else f"{resto}m"


def franjas_del_dia(empleada: Empleada, fecha: date) -> str:
    """Su horario ese día («10:00–15:00»), contando los cambios por fecha y los días especiales."""
    return " y ".join(f"{texto_hora(f.inicio)}–{texto_hora(f.fin)}" for f in empleada.franjas_del_dia(fecha))


def horario_en_palabras(empleada: Empleada, fecha: date) -> str:
    """«de 10:00 a 15:00», o «de 11:30 a 13:00 y de 13:30 a 19:30» con horario cortado."""
    return " y ".join(f"de {texto_hora(f.inicio)} a {texto_hora(f.fin)}" for f in empleada.franjas_del_dia(fecha))


def dia_corto(fecha: date) -> str:
    """«jue 24/12»."""
    return f"{DIAS[fecha.weekday()][:3].lower()} {fecha.day}/{fecha.month}"


def _su_horario_desde(empleada: Empleada, fecha: date) -> str:
    """« (su horario desde el lun 14/12)» o « (su horario del lun 21/12 al dom 10/1)» si ese día rige un cambio."""
    cambio = empleada.cambio_vigente(fecha)
    if cambio is None:
        return ""
    if cambio.hasta is not None:
        return f" (su horario del {dia_corto(cambio.desde)} al {dia_corto(cambio.hasta)})"
    return f" (su horario desde el {dia_corto(cambio.desde)})"


def aviso_de_su_horario(empleada: Empleada, inicio: datetime, fin: datetime, tz, *,  # noqa: ANN001
                        en_sobreturno: bool = False) -> str | None:
    """Aviso si la empleada no trabaja a esa hora. Se confirma, pero no es sobreturno (RF5).

    Sobreturno es solo lo que queda fuera del horario del local. Si la clienta llega cuando la
    empleada no está, se avisa siempre. Si llega en su horario y el turno termina después de que
    se va, se avisa solo cuando no es sobreturno: en un sobreturno ya se sabe que se queda.
    """
    if not verificar_fuera_de_franja(empleada, inicio, fin, tz):
        return None
    llega = inicio.astimezone(tz)
    dia = llega.date()
    franjas = empleada.franjas_para_fecha(dia, tz)
    especial = empleada.dia_especial(dia)
    nuevo = "" if especial else _su_horario_desde(empleada, dia)
    if not franjas:
        return f"{empleada.nombre} no trabaja los {_DIAS_MIN[dia.weekday()]}{nuevo}."
    if especial is not None:
        motivo = f" ({especial.motivo})" if especial.motivo else ""
        horario = f"el {dia_corto(dia)} está {horario_en_palabras(empleada, dia)}{motivo}"
    else:
        horario = f"el {DIAS[dia.weekday()].lower()} está {horario_en_palabras(empleada, dia)}{nuevo}"
    if not any(f.inicio <= llega < f.fin for f in franjas):
        return f"{empleada.nombre} no trabaja a esa hora: {horario}."
    if en_sobreturno:
        return None
    return f"{empleada.nombre} se va antes de que termine el turno: {horario}."


def _medianoche(fecha: date, config: ConfigSistema) -> datetime:
    return datetime.combine(fecha, time(0), tzinfo=config.zona_horaria)


def _redondear_15(momento: datetime) -> datetime:
    limpio = momento.replace(second=0, microsecond=0)
    resto = limpio.minute % 15
    return limpio if resto == 0 and limpio == momento else limpio + timedelta(minutes=15 - resto)


# ==================================================================== vista del día
@dataclass
class BloqueDia:
    tipo: str  # turno, libre, tiempo (resto agendable), hueco (15 o 30 min), bloqueo
    empleada_id: int | None
    inicio: datetime
    fin: datetime
    titulo: str
    color: str | None = None
    turno_id: int | None = None
    alerta: bool = False  # el turno tiene algo para revisar
    grupo_id: str | None = None  # turno seguido con dos empleadas (RF6)
    col: float = 0.0  # ubicación en la vista (porcentaje del ancho)
    ancho: float = 100.0


@dataclass
class DiaAgenda:
    fecha: date
    bloques: list[BloqueDia] = field(default_factory=list)
    desde: time = HORA_DESDE
    hasta: time = HORA_HASTA
    cerrado: str | None = None  # por qué el local no abre ese día (feriado, día que no abre)


def armar_dia(repo: Repositorio, config: ConfigSistema, fecha: date, ahora: datetime) -> DiaAgenda:
    """Turnos, bloqueos y tiempo libre de cada empleada ese día (RF4, RF7).

    El tiempo libre se calcula con las reglas de RF9 (franja − turnos − bloqueos), así la vista está
    al día aunque la sincronización todavía no haya acomodado los LIBRE del Calendar.
    """
    desde, hasta = _medianoche(fecha, config), _medianoche(fecha + timedelta(days=1), config)
    guardados = repo.turnos_entre(desde, hasta)
    turnos = [g.turno for g in guardados]
    bloqueos_g = repo.bloqueos_entre(desde, hasta)
    bloqueos = [b.bloqueo for b in bloqueos_g]
    con_pendientes = {i for v in repo.verificaciones() for i in v.turno_ids}
    por_id = {e.id: e for e in config.empleadas}

    bloques: list[BloqueDia] = []
    for g in guardados:
        t = g.turno
        emp = por_id.get(t.empleada_id) if t.empleada_id is not None else None
        bloques.append(BloqueDia("turno", t.empleada_id if emp else None, t.inicio, t.fin, g.titulo,
                                 g.color or (emp.color_id if emp else None), t.id, t.id in con_pendientes, t.grupo_id))
    for b in bloqueos_g:
        inicio, fin = max(b.bloqueo.inicio, desde), min(b.bloqueo.fin, hasta)
        bloques.append(BloqueDia("bloqueo", b.bloqueo.empleada_id, inicio, fin, b.titulo or "Bloqueo"))

    desde_libre = max(_redondear_15(ahora), desde)
    tz, ultimo = config.zona_horaria, ultimo_inicio_del_dia(config, fecha)
    bloqueos = bloqueos + cierres_del_local(config, fecha, tz)  # fuera del horario del local no hay tiempo libre
    # «Turno libre» puesto a mano fuera del horario («ese día voy a estar»): se muestra tal cual y ocupa su lugar.
    extras: dict[int, list[LibreGuardado]] = defaultdict(list)
    for g in repo.libres_entre(desde, hasta):
        emp = por_id.get(g.bloque.empleada_id)
        if emp and not g.del_sistema and g.bloque.fin > ahora and \
                verificar_fuera_de_franja(emp, g.bloque.inicio, g.bloque.fin, tz):
            extras[emp.id].append(g)
    a_revisar = {(v.firma or "").split("|", 1)[-1]
                 for v in repo.verificaciones(motivo=MotivoVerificacion.LIBRE_FUERA_DE_HORARIO)}
    for emp in config.empleadas:
        partes = [(g, p) for g in extras[emp.id] for p in partes_fuera_de_franja(emp, g.bloque.inicio, g.bloque.fin, tz)]
        for g, p in partes:
            bloques.append(BloqueDia("libre", emp.id, p.inicio, p.fin, g.titulo or "LIBRE",
                                     g.color or emp.color_id, alerta=g.bloque.evento_google_id in a_revisar))
        bloqueos_emp = bloqueos + [Bloqueo(p.inicio, p.fin, empleada_id=emp.id) for _, p in partes]
        tramos = calcular_tramos_libres_dia(emp, fecha, turnos, bloqueos_emp, tz)
        libres = calcular_bloques_libre_dia(emp, fecha, turnos, bloqueos_emp, tz, ahora=ahora, ultimo_inicio=ultimo)
        for b in libres:
            bloques.append(BloqueDia("libre", emp.id, b.inicio, b.fin, "LIBRE", emp.color_id))
        for tramo in tramos:
            for resto in restar_intervalos(tramo, libres):
                inicio = max(resto.inicio, desde_libre)
                if inicio >= resto.fin or not antes_del_ultimo(inicio, ultimo, tz):
                    continue  # lo que queda después del último turno del día no se ofrece (sería sobreturno)
                minutos = int((resto.fin - inicio).total_seconds() // 60)
                tipo = "hueco" if minutos <= 30 else "tiempo"
                bloques.append(BloqueDia(tipo, emp.id, inicio, resto.fin, f"{texto_duracion(minutos)} libre", emp.color_id))

    vista_desde, vista_hasta = rango_de_la_vista(config, fecha)
    dia = DiaAgenda(fecha, bloques, vista_desde, vista_hasta, motivo_cerrado(config, fecha))
    _ubicar(dia, [e.id for e in config.empleadas])
    return dia


def _ubicar(dia: DiaAgenda, orden: list[int]) -> None:
    """Estilo Google Calendar: lo que se superpone se reparte el ancho, una columna por empleada."""
    bloques = sorted(dia.bloques, key=lambda b: (b.inicio, b.fin))
    grupos: list[list[BloqueDia]] = []
    fin_grupo: datetime | None = None
    for b in bloques:
        if b.tipo == "bloqueo" and b.empleada_id is None:
            continue  # los bloqueos de todo el local van de fondo, a lo ancho
        if not grupos or fin_grupo is None or b.inicio >= fin_grupo:
            grupos.append([b])
            fin_grupo = b.fin
        else:
            grupos[-1].append(b)
            fin_grupo = max(fin_grupo, b.fin)
    for grupo in grupos:
        claves = sorted({b.empleada_id for b in grupo}, key=lambda e: (e is None, orden.index(e) if e in orden else 99))
        for b in grupo:
            b.ancho = 100 / len(claves)
            b.col = claves.index(b.empleada_id) * b.ancho
    dia.bloques = bloques
    # El horario visible lo marcan los turnos y el tiempo libre; un bloqueo de todo el día no lo estira.
    con_horario = [b for b in bloques if b.tipo != "bloqueo"]
    if con_horario:
        primero = min(b.inicio for b in con_horario).time()
        ultimo = max(b.fin for b in con_horario)
        if primero < dia.desde:
            dia.desde = time(primero.hour)
        if ultimo.date() > dia.fecha:
            dia.hasta = time(23, 59)
        elif ultimo.time() > dia.hasta:
            dia.hasta = time(min(23, ultimo.hour + (1 if ultimo.minute else 0)), 0 if ultimo.hour < 23 else 59)


# ==================================================================== horarios para elegir
def opciones_de_horario(repo: Repositorio, config: ConfigSistema, empleada_id: int, fecha: date,
                        duracion_min: int, ahora: datetime, excluir: int | None = None) -> tuple[list[dict], list[dict]]:
    """Horarios sugeridos (RF2, pegados al inicio o al turno anterior) y los otros cada 15 min (RF3).

    Solo dentro del horario del local y hasta el último turno del día: lo demás es sobreturno.
    ``excluir``: el turno que se está cambiando, que no ocupa su propio lugar.
    """
    emp = _empleada(config, empleada_id)
    validar_duracion_min(duracion_min)
    desde, hasta = _medianoche(fecha, config), _medianoche(fecha + timedelta(days=1), config)
    turnos = [g.turno for g in repo.turnos_entre(desde, hasta) if g.turno.id != excluir]
    tz, ultimo = config.zona_horaria, ultimo_inicio_del_dia(config, fecha)
    bloqueos = [b.bloqueo for b in repo.bloqueos_entre(desde, hasta)] + cierres_del_local(config, fecha, tz)
    sugeridos = sugerir_horarios(emp, fecha, duracion_min, turnos, bloqueos, tz, ahora=ahora, ultimo_inicio=ultimo)
    ya = {s.inicio for s in sugeridos}
    otros = [o for o in horarios_otros(emp, fecha, duracion_min, turnos, bloqueos, tz, ahora=ahora, ultimo_inicio=ultimo)
             if o.inicio not in ya]
    return (
        [{"inicio": f"{s.inicio:%H:%M}", "fin": f"{s.fin:%H:%M}", "hueco": s.es_hueco_corto} for s in sugeridos],
        [{"inicio": f"{o.inicio:%H:%M}", "fin": f"{o.fin:%H:%M}"} for o in otros],
    )


def _empleada(config: ConfigSistema, empleada_id: int) -> Empleada:
    emp = next((e for e in config.empleadas if e.id == empleada_id), None)
    if emp is None:
        raise NoSePuedeAgendar("Elegí una empleada.")
    return emp


def _superposicion(inicio: datetime, fin: datetime, otro_inicio: datetime, otro_fin: datetime) -> str:
    """Cómo se pisan dos turnos, como lo pide RF5: misma hora de inicio o cuántos minutos se pisan."""
    if inicio == otro_inicio:
        return "arrancan a la misma hora"
    desde, hasta = max(inicio, otro_inicio), min(fin, otro_fin)
    minutos = int((hasta - desde).total_seconds() // 60)
    return f"se pisan {minutos} min, de {texto_hora(desde.time())} a {texto_hora(hasta.time())}"


# ==================================================================== para quién es el turno
@dataclass(frozen=True)
class ParaQuien:
    """La clienta del turno: una de la lista, o solo el nombre si todavía no está cargada."""

    clienta: Clienta | None
    nombre: str

    @property
    def clienta_id(self) -> int | None:
        return self.clienta.id if self.clienta else None


def limpiar_texto_previo(texto: str | None) -> str:
    """Lo que va antes del nombre de quien pidió el turno («viole», «suegra»): sin guiones ni números."""
    limpio = " ".join((texto or "").split())
    if re.search(r"[-–—]", limpio):
        raise NoSePuedeAgendar("Lo que va antes del nombre va sin guiones: en el Calendar el guion separa "
                               "las partes del título.")
    if re.search(r"\d", limpio):
        raise NoSePuedeAgendar("Lo que va antes del nombre va sin números.")
    if len(limpio) > MAX_TEXTO_PREVIO:
        raise NoSePuedeAgendar(f"Lo que va antes del nombre es muy largo: como mucho {MAX_TEXTO_PREVIO} letras.")
    return limpio


MAX_TEXTO_PREVIO = 40


def para_quien(repo: Repositorio, clienta_id: int | None, nombre: str | None,
               texto_previo: str | None = None) -> ParaQuien:
    """Con ``clienta_id``, esa clienta. Si no, el nombre escrito: si es justo el de una clienta de la
    lista, es ella; si no está, el turno se agenda igual con ese nombre (RF1).

    Con ``texto_previo`` («viole», «suegra») el turno lo pidió esa clienta para otra persona: el título lleva
    el texto y después su nombre, y el turno queda ligado a ella (el recordatorio va a su teléfono). Hace falta
    que sea una clienta de la lista."""
    para = _para_quien(repo, clienta_id, nombre)
    previo = limpiar_texto_previo(texto_previo)
    if not previo:
        return para
    if para.clienta is None:
        raise NoSePuedeAgendar("Para un turno que pidió otra persona, elegí de la lista a quien lo pidió "
                               "(o cargala con «+»): el recordatorio va a su teléfono.")
    if len(para.clienta.nombre_completo.split()) < 2:
        raise NoSePuedeAgendar("A quien pidió el turno le falta el apellido en Clientas: con nombre y apellido "
                               "el sistema la reconoce en el Calendar.")
    return ParaQuien(para.clienta, f"{previo} {para.clienta.nombre_completo}")


def _para_quien(repo: Repositorio, clienta_id: int | None, nombre: str | None) -> ParaQuien:
    if clienta_id:
        try:
            clienta = obtener_clienta(repo.conexion, clienta_id)
        except ClientaNoEncontradaError as exc:
            raise NoSePuedeAgendar("Esa clienta ya no está en la lista: elegila de nuevo.") from exc
        return ParaQuien(clienta, clienta.nombre_completo)
    limpio = limpiar_nombre(nombre)
    if not limpio:
        raise NoSePuedeAgendar("Escribí el nombre de la clienta o elegila de la lista.")
    if re.search(r"[-–—]", limpio):
        raise NoSePuedeAgendar("El nombre va sin guiones: en el Calendar el guion separa las partes del título.")
    if re.search(r"\d", limpio):
        raise NoSePuedeAgendar("Escribí solo el nombre. Para guardar su teléfono, usá «+ Nueva clienta».")
    clave = normalizar_texto_busqueda(limpio)
    iguales = [c for c in repo.clientas() if normalizar_texto_busqueda(c.nombre_completo) == clave]
    if len(iguales) > 1:
        raise NoSePuedeAgendar(f"Hay {len(iguales)} clientas que se llaman {limpio}: elegí la que es de la lista "
                               "(se ven con su teléfono).")
    if iguales:
        return ParaQuien(iguales[0], iguales[0].nombre_completo)
    return ParaQuien(None, limpio)


MAX_OBSERVACION = 60


def limpiar_observacion(texto: str | None) -> str | None:
    """La observación del turno («manos», «trae su esmalte»): va en el título, entre la clienta y la empleada.

    Sin espacios de más; vacía es None. Sin guiones, porque en el Calendar separan las partes del título.
    """
    limpio = " ".join((texto or "").split())
    if not limpio:
        return None
    if re.search(r"[-–—]", limpio):
        raise NoSePuedeAgendar("La observación va sin guiones: en el Calendar el guion separa las partes del título.")
    if len(limpio) > MAX_OBSERVACION:
        raise NoSePuedeAgendar(f"La observación es muy larga: como mucho {MAX_OBSERVACION} letras.")
    return limpio


def _problema_del_titulo(config: ConfigSistema, emp: Empleada, titulo: str, observacion: str | None) -> str | None:
    """Qué entendería la sincronización distinto de lo que se quiso poner (None si lo lee igual)."""
    interp = interpretar_evento_calendar(titulo, emp.color_id, config.empleadas, ())
    if interp.tipo != TipoEventoCalendar.TURNO:
        return "bloqueo"
    if (interp.empleada is None or interp.empleada.id != emp.id or interp.empleada_conflicto is not None
            or MotivoVerificacion.TITULO_INVALIDO in interp.motivos_verificacion):
        return "empleada"
    if normalizar_texto_busqueda(interp.servicio or "") != normalizar_texto_busqueda(observacion or ""):
        return "observacion"
    return None


def titulo_del_turno(config: ConfigSistema, emp: Empleada, nombre: str, observacion: str | None) -> str:
    """Título estándar (RF14) que la sincronización va a leer igual: misma empleada y misma observación.

    Si no (por ejemplo, una observación que se parece al nombre de una empleada, o una clienta que se llama
    como un bloqueo), NoSePuedeAgendar con qué cambiar, para no dejar en el Calendar algo que después se
    interprete mal.
    """
    titulo = formatear_titulo_estandar(nombre, emp.nombre, observacion)
    problema = _problema_del_titulo(config, emp, titulo, observacion)
    if problema is None:
        return titulo
    if observacion and _problema_del_titulo(config, emp, formatear_titulo_estandar(nombre, emp.nombre), None) is None:
        if extraer_telefono_de_texto(observacion)[0]:
            raise NoSePuedeAgendar("La observación no puede llevar un teléfono: el sistema lo tomaría como el de la "
                                   "clienta.")
        raise NoSePuedeAgendar(f"«{observacion}» se confunde con el nombre de una empleada: escribí la observación "
                               "de otra forma.")
    if problema == "bloqueo":
        raise NoSePuedeAgendar(f"«{titulo}» en el Calendar se tomaría como LIBRE o como un bloqueo: escribí la "
                               "clienta con nombre y apellido.")
    raise NoSePuedeAgendar(f"«{nombre}» se confunde con el nombre de una empleada: escribí la clienta con nombre y "
                           "apellido.")


def _pedir_que_se_cargue(repo: Repositorio, config: ConfigSistema, g: TurnoGuardado, ahora: datetime) -> None:
    """Turno de una clienta que no está en la lista: queda en Verificación para cargarla cuando se pueda
    (hace falta para el recordatorio), igual que si se hubiera agendado desde el celular (RF16)."""
    interp = interpretar_evento_calendar(g.titulo, g.color, config.empleadas, repo.clientas())
    ya = {v.motivo for v in repo.verificaciones_de_turno(g.turno.id)}
    sugerida = interp.clientas_sugeridas[0].id if interp.clientas_sugeridas else None
    for motivo in interp.motivos_verificacion:
        if motivo in (MotivoVerificacion.NOMBRE_DESCONOCIDO, MotivoVerificacion.NOMBRE_COMPUESTO) and motivo not in ya:
            repo.crear_verificacion(motivo, ahora, turno_ids=[g.turno.id], titulo_original=g.titulo,
                                    clienta_sugerida_id=sugerida)
    repo.commit()


# ==================================================================== agendar
def revisar_turno(repo: Repositorio, config: ConfigSistema, *, clienta_id: int | None, empleada_id: int,
                  inicio: datetime, fin: datetime, controlar_ultimo: bool = True,
                  en_sobreturno: bool = False, excluir: int | None = None, solo_clienta: bool = False) -> list[str]:
    """Avisos que hay que confirmar antes de agendar (RF5, RF6). Si no se puede, NoSePuedeAgendar.

    Sobreturno es solo lo que queda fuera del horario del local. Que la empleada no trabaje a esa
    hora se avisa aparte y no es sobreturno.

    ``controlar_ultimo``: avisar si arranca fuera del horario del local o después del último turno
    del día (sobreturno). En dos turnos seguidos solo se controla el 1°, que es cuando llega la clienta.
    ``en_sobreturno``: el 2° de dos turnos seguidos cuando el 1° ya es sobreturno.
    ``excluir``: el turno que se está cambiando (no se pisa consigo mismo).
    ``solo_clienta``: el horario no cambia (ya estaba así): solo se mira que la clienta no tenga otro turno a la vez.
    """
    emp = _empleada(config, empleada_id)
    tz = config.zona_horaria
    dia = inicio.astimezone(tz).date()
    desde, hasta = _medianoche(dia, config), _medianoche(dia + timedelta(days=1), config)
    guardados = [g for g in repo.turnos_entre(desde, hasta) if g.turno.id != excluir]
    turnos = [g.turno for g in guardados]
    if solo_clienta:
        return _avisos_de_la_clienta(config, clienta_id, inicio, fin, turnos)
    titulos = {g.turno.id: g.titulo for g in guardados}
    bloqueos_g = repo.bloqueos_entre(desde, hasta)
    avisos: list[str] = []

    del_local = avisos_del_local(config, dia, inicio, fin, tz, controlar_inicio=controlar_ultimo)
    avisos += del_local
    cerrado = motivo_cerrado(config, dia) is not None
    # Con el local cerrado todo es sobreturno: el horario de cada una no suma nada. Dentro de un LIBRE suyo
    # (por ejemplo, un «Turno libre» puesto a mano un día que no trabaja) tampoco: avisó que va a estar.
    en_su_libre = any(g.bloque.inicio <= inicio and fin <= g.bloque.fin
                      for g in repo.libres_entre(inicio, fin, empleada_id=emp.id))
    libre = dia_sin_trabajar(config, emp.id, dia)  # vacaciones, un día libre (cargado en Nosotras)
    if libre is not None and not cerrado:
        avisos.append(f"{emp.nombre} no trabaja ese día" + (f" ({libre.motivo})" if libre.motivo else "") + ".")
    elif not cerrado and not en_su_libre:
        aviso = aviso_de_su_horario(emp, inicio, fin, tz, en_sobreturno=en_sobreturno or bool(del_local))
        if aviso:
            avisos.append(aviso)
    if libre is not None:  # su «NO DISPONIBLE» del Calendar es ese mismo día: ya se avisó
        bloqueos_g = [b for b in bloqueos_g if b.bloqueo.evento_google_id != libre.evento_google_id]
    choque = verificar_choque_empleada(emp.id, inicio, fin, turnos, [b.bloqueo for b in bloqueos_g])
    for t in choque.turnos_en_conflicto:
        avisos.append(f"Se pisa con «{titulos.get(t.id, 'otro turno')}» de {emp.nombre} "
                      f"({texto_hora(t.inicio.time())}–{texto_hora(t.fin.time())}): {_superposicion(inicio, fin, t.inicio, t.fin)}.")
    for b in bloqueos_g:
        if cerrado and b.bloqueo.empleada_id is None:
            continue  # el feriado ya se avisó como sobreturno
        if b.bloqueo in choque.bloqueos_en_conflicto:
            avisos.append(f"{emp.nombre} tiene un bloqueo «{b.titulo}» de "
                          f"{texto_hora(max(b.bloqueo.inicio, desde).time())} a {texto_hora(min(b.bloqueo.fin, hasta).time())}.")
    return avisos + _avisos_de_la_clienta(config, clienta_id, inicio, fin, turnos)


def _avisos_de_la_clienta(config: ConfigSistema, clienta_id: int | None, inicio: datetime, fin: datetime,
                          turnos: list[Turno]) -> list[str]:
    """La clienta ya tiene otro turno a esa hora (RF6): hasta 2 a la vez, con aviso; 3, no."""
    simultaneos = verificar_simultaneos_clienta(clienta_id, inicio, fin, turnos)
    if not simultaneos.permitido:
        raise NoSePuedeAgendar("La clienta ya tiene 2 servicios a esa hora: es el máximo al mismo tiempo.")
    nombres = {e.id: e.nombre for e in config.empleadas}
    return [f"La clienta ya tiene un turno con {nombres.get(t.empleada_id, 'otra empleada')} de "
            f"{texto_hora(t.inicio.time())} a {texto_hora(t.fin.time())}: {_superposicion(inicio, fin, t.inicio, t.fin)}."
            for t in simultaneos.turnos_superpuestos]


def agendar_turno(
    repo: Repositorio,
    cliente: ClienteCalendar | None,
    config: ConfigSistema,
    *,
    clienta_id: int | None = None,
    empleada_id: int,
    inicio: datetime,
    duracion_min: int,
    ahora: datetime,
    confirmado: bool = False,
    servicio: str | None = None,
    nombre_clienta: str | None = None,
    texto_previo: str | None = None,
) -> TurnoGuardado:
    """Agenda un turno: lo crea en Google Calendar y lo guarda (RF1). Devuelve el turno guardado.

    Sin ``clienta_id`` se agenda con ``nombre_clienta``; si no está en la lista, queda en Verificación.
    """
    try:
        validar_duracion_min(duracion_min)
    except ValueError as exc:
        raise NoSePuedeAgendar("Elegí una duración de 15 min a 2 h.") from exc
    emp = _empleada(config, empleada_id)
    para = para_quien(repo, clienta_id, nombre_clienta, texto_previo)
    fin = inicio + timedelta(minutes=duracion_min)
    servicio = limpiar_observacion(servicio)
    titulo_del_turno(config, emp, para.nombre, servicio)  # que la sincronización lo lea igual
    if inicio < ahora - timedelta(minutes=5):
        raise NoSePuedeAgendar("Ese horario ya pasó.")
    avisos = revisar_turno(repo, config, clienta_id=para.clienta_id, empleada_id=emp.id, inicio=inicio, fin=fin)
    if avisos and not confirmado:
        raise AvisosAlAgendar(avisos)
    if cliente is None:
        raise NoSePuedeAgendar("No hay conexión con Google Calendar configurada.")

    repo.sincronizar_empleadas(config.empleadas)  # por si todavía no corrió ninguna sincronización
    guardado = _crear_y_guardar(repo, cliente, emp, para, inicio, fin, servicio)
    if para.clienta is None:
        _pedir_que_se_cargue(repo, config, guardado, ahora)
    pedir_sincronizacion(repo, ahora)  # para que acomode los LIBRE de ese día (RF9)
    return guardado


class _Google:
    """Traduce los errores de Google a mensajes para la pantalla."""

    def __init__(self, que: str) -> None:
        self.que = que

    def __enter__(self) -> None:
        return None

    def __exit__(self, tipo, exc, _tb) -> bool:  # noqa: ANN001
        if exc is None or isinstance(exc, NoSePuedeAgendar):
            return False
        if isinstance(exc, ModoSoloLecturaError):
            raise NoSePuedeAgendar(f"El sistema está en modo solo lectura (config.json): {self.que}.") from exc
        if isinstance(exc, SinConexionError):
            raise NoSePuedeAgendar(f"Sin conexión con Google: {self.que}. Probá de nuevo en un rato.") from exc
        if isinstance(exc, SesionRequeridaError):
            raise NoSePuedeAgendar(f"Hay que volver a iniciar sesión con Google: {self.que}.") from exc
        if isinstance(exc, ErrorGoogle):
            raise NoSePuedeAgendar(f"Google no lo aceptó ({exc}): {self.que}.") from exc
        return False


def cliente_de(fabrica: Callable[[], ClienteCalendar] | None) -> ClienteCalendar | None:
    """Crea el cliente de Google. Si falta iniciar sesión o no hay conexión, lo avisa como los demás errores."""
    if fabrica is None:
        return None
    with _Google("no se hizo el cambio"):
        return fabrica()


def _crear_y_guardar(repo: Repositorio, cliente: ClienteCalendar | None, emp: Empleada, para: ParaQuien,
                     inicio: datetime, fin: datetime, servicio: str | None, grupo_id: str | None = None) -> TurnoGuardado:
    if cliente is None:
        raise NoSePuedeAgendar("No hay conexión con Google Calendar configurada.")
    titulo = formatear_titulo_estandar(para.nombre, emp.nombre, servicio)
    propiedades = {PROP_ORIGEN: ORIGEN_SISTEMA}
    if para.clienta_id is not None:
        propiedades[PROP_CLIENTA] = str(para.clienta_id)
    if grupo_id:
        propiedades[PROP_GRUPO] = grupo_id
    with _Google("el turno no se agendó"):
        ev = cliente.crear_evento(titulo, inicio, fin, color_id=emp.color_id, evento_id=nuevo_id_evento(),
                                  propiedades=propiedades)
    return _guardar(repo, ev, para.clienta_id, emp.id, servicio, grupo_id)


def _guardar(repo: Repositorio, ev: EventoCalendar, clienta_id: int | None, empleada_id: int,
             servicio: str | None, grupo_id: str | None = None) -> TurnoGuardado:
    existente = repo.turnos_con_evento().get(ev.id)
    if existente is None:
        try:
            existente = repo.insertar_turno(
                Turno(ev.inicio, ev.fin, clienta_id=clienta_id, empleada_id=empleada_id,
                      evento_google_id=ev.id, servicio=servicio, grupo_id=grupo_id),
                ev.titulo, ev.color, ORIGEN_SISTEMA,
            )
        except sqlite3.IntegrityError:
            repo.conexion.rollback()
            existente = repo.turnos_con_evento().get(ev.id)  # la sincronización lo registró justo en el medio
            if existente is None:
                raise
    if existente.turno.clienta_id is None and clienta_id is not None:
        existente = repo.actualizar_turno(replace(existente.turno, clienta_id=clienta_id),
                                          existente.titulo, existente.color, ORIGEN_SISTEMA)
    repo.commit()
    return existente


# ==================================================================== turnos seguidos con 2 empleadas (RF6)
def _fmt_seguido(o) -> dict:  # noqa: ANN001
    return {"inicio_a": f"{o.inicio_a:%H:%M}", "fin_a": f"{o.fin_a:%H:%M}", "inicio_b": f"{o.inicio_b:%H:%M}",
            "fin_b": f"{o.fin_b:%H:%M}", "aviso": o.aviso_simultaneo_clienta}


def opciones_seguidas(repo: Repositorio, config: ConfigSistema, *, empleada_a: int, duracion_a: int, empleada_b: int,
                      duracion_b: int, fecha: date, ahora: datetime,
                      clienta_id: int | None = None) -> tuple[list[dict], list[dict]]:
    """Opciones donde la 2° empleada está libre justo cuando termina la 1° (RF6)."""
    if empleada_a == empleada_b:
        raise NoSePuedeAgendar("Para dos juntos, elegí dos empleadas distintas.")
    emp_a, emp_b = _empleada(config, empleada_a), _empleada(config, empleada_b)
    for minutos in (duracion_a, duracion_b):
        try:
            validar_duracion_min(minutos)
        except ValueError as exc:
            raise NoSePuedeAgendar("Elegí la duración de cada turno.") from exc
    desde, hasta = _medianoche(fecha, config), _medianoche(fecha + timedelta(days=1), config)
    turnos = [g.turno for g in repo.turnos_entre(desde, hasta)]
    tz, ultimo = config.zona_horaria, ultimo_inicio_del_dia(config, fecha)
    bloqueos = [b.bloqueo for b in repo.bloqueos_entre(desde, hasta)] + cierres_del_local(config, fecha, tz)
    sugeridas = sugerir_turnos_seguidos(emp_a, duracion_a, emp_b, duracion_b, fecha, turnos, bloqueos, tz,
                                        ahora=ahora, clienta_id=clienta_id, ultimo_inicio=ultimo)
    ya = {o.inicio_a for o in sugeridas}
    otras = [o for o in sugerir_turnos_seguidos(emp_a, duracion_a, emp_b, duracion_b, fecha, turnos, bloqueos, tz,
                                                ahora=ahora, clienta_id=clienta_id, modo_otros=True,
                                                ultimo_inicio=ultimo)
             if o.inicio_a not in ya]
    return [_fmt_seguido(o) for o in sugeridas], [_fmt_seguido(o) for o in otras]


def agendar_turnos_seguidos(
    repo: Repositorio,
    cliente: ClienteCalendar | None,
    config: ConfigSistema,
    *,
    clienta_id: int | None = None,
    empleada_a: int,
    duracion_a: int,
    empleada_b: int,
    duracion_b: int,
    inicio_a: datetime,
    ahora: datetime,
    confirmado: bool = False,
    servicio: str | None = None,
    nombre_clienta: str | None = None,
    texto_previo: str | None = None,
) -> tuple[TurnoGuardado, TurnoGuardado]:
    """Agenda dos turnos seguidos de la misma clienta con dos empleadas, con un código de grupo (RF6).

    Si la clienta no está en la lista, el pendiente para cargarla va en el 1° turno: al resolverlo
    quedan los dos a su nombre.
    """
    if empleada_a == empleada_b:
        raise NoSePuedeAgendar("Para dos juntos, elegí dos empleadas distintas.")
    for minutos in (duracion_a, duracion_b):
        try:
            validar_duracion_min(minutos)
        except ValueError as exc:
            raise NoSePuedeAgendar("Elegí la duración de cada turno (de 15 min a 2 h).") from exc
    emp_a, emp_b = _empleada(config, empleada_a), _empleada(config, empleada_b)
    para = para_quien(repo, clienta_id, nombre_clienta, texto_previo)
    servicio = limpiar_observacion(servicio)
    for emp in (emp_a, emp_b):
        titulo_del_turno(config, emp, para.nombre, servicio)
    fin_a = inicio_a + timedelta(minutes=duracion_a)
    inicio_b, fin_b = fin_a, fin_a + timedelta(minutes=duracion_b)
    if inicio_a < ahora - timedelta(minutes=5):
        raise NoSePuedeAgendar("Ese horario ya pasó.")
    avisos = revisar_turno(repo, config, clienta_id=para.clienta_id, empleada_id=emp_a.id, inicio=inicio_a, fin=fin_a)
    avisos += revisar_turno(repo, config, clienta_id=para.clienta_id, empleada_id=emp_b.id, inicio=inicio_b, fin=fin_b,
                            controlar_ultimo=False, en_sobreturno=es_sobreturno(config, inicio_a, fin_a))
    if avisos and not confirmado:
        raise AvisosAlAgendar(avisos)
    repo.sincronizar_empleadas(config.empleadas)
    grupo_id = f"g{nuevo_id_evento()[:12]}"
    primero = _crear_y_guardar(repo, cliente, emp_a, para, inicio_a, fin_a, servicio, grupo_id)
    if para.clienta is None:
        _pedir_que_se_cargue(repo, config, primero, ahora)
    try:
        segundo = _crear_y_guardar(repo, cliente, emp_b, para, inicio_b, fin_b, servicio, grupo_id)
    except NoSePuedeAgendar as exc:
        pedir_sincronizacion(repo, ahora)
        raise NoSePuedeAgendar(
            f"Se agendó el 1° turno ({emp_a.nombre}, {texto_hora(inicio_a.time())}–{texto_hora(fin_a.time())}) "
            f"pero el 2° no. {exc} Agendá el 2° aparte o cancelá el 1° tocándolo en la vista del día."
        ) from exc
    pedir_sincronizacion(repo, ahora)
    return primero, segundo


# ==================================================================== cancelar desde la vista del día (RF7)
def cancelar_turno(repo: Repositorio, cliente: ClienteCalendar | None, *, turno_id: int, ahora: datetime,
                   con_grupo: bool = False, confirmado_pasado: bool = False) -> list[TurnoGuardado]:
    """Borra el turno del Calendar y lo cancela; con ``con_grupo``, también el otro de un turno seguido.

    Antes de borrar vuelve a leer el evento: si alguien lo cambió en el Calendar, no lo toca (RF12).
    Los LIBRE de ese rato los vuelve a crear la sincronización.

    Un turno que ya empezó (o ya pasó) solo se cancela a mano y confirmándolo (``confirmado_pasado``): «cancelan
    sobre la hora». El sistema nunca borra turnos viejos por su cuenta (RNF9).
    """
    try:
        g = repo.obtener_turno(turno_id)
    except KeyError as exc:
        raise NoSePuedeAgendar("Ese turno ya no existe.") from exc
    if g.turno.estado != EstadoTurno.ACTIVO:
        raise NoSePuedeAgendar("Ese turno ya estaba cancelado.")
    turnos = [g]
    if con_grupo and g.turno.grupo_id:
        turnos += [o for o in repo.turnos_del_grupo(g.turno.grupo_id) if o.turno.id != g.turno.id]
    if any(t.turno.inicio < ahora for t in turnos) and not confirmado_pasado:
        raise NoSePuedeAgendar("Ese turno ya empezó: confirmá que querés cancelarlo.")
    if cliente is None:
        raise NoSePuedeAgendar("No hay conexión con Google Calendar configurada.")
    for t in turnos:
        evento_id = t.turno.evento_google_id
        with _Google("el turno no se canceló"):
            try:
                actual = cliente.obtener_evento(evento_id) if evento_id else None
            except EventoNoEncontradoError:
                actual = None
            if actual is not None:
                if (actual.inicio, actual.fin, actual.titulo) != (t.turno.inicio, t.turno.fin, t.titulo):
                    raise NoSePuedeAgendar("Ese turno cambió en el Calendar hace un momento: esperá unos segundos "
                                           "a que se actualice y probá de nuevo.")
                try:
                    cliente.borrar_evento(actual.id, etag_esperado=actual.etag)
                except EventoCambiadoError as exc:
                    raise NoSePuedeAgendar("Ese turno cambió en el Calendar hace un momento: esperá unos segundos "
                                           "a que se actualice y probá de nuevo.") from exc
        repo.cancelar_turno(t.turno.id)
        for v in repo.verificaciones_de_turno(t.turno.id):
            repo.cambiar_estado_verificacion(v.id, EstadoVerificacion.RESUELTA)
        repo.commit()
    pedir_sincronizacion(repo, ahora)  # vuelven los LIBRE de ese rato (RF9)
    return turnos
