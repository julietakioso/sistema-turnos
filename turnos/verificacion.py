"""Resolver pendientes del panel de Verificación desde la Agenda (RF16).

Por ahora, los de la clienta del turno: «clienta que no está en la lista», «nombre compuesto» y
«el teléfono es de otra clienta». Se puede agregar la clienta (corrigiendo el nombre si hace falta),
elegir una que ya está en la lista, dejarlo como turno sin cargar a la clienta («señora de la calle»),
pasarlo a bloqueo («tengo médico», «no estoy») o ignorarlo si no ocupa a nadie («cumple»).

Al elegir la clienta, el título del Calendar pasa al formato estándar con su nombre (RF14): el nombre
solo se cambia cuando alguien lo confirma acá (RF16). Los turnos que ya empezaron no se tocan en el
Calendar (RF12): solo quedan vinculados en la base.

En solo lectura (14/12/2026) también se puede agregar o elegir la clienta, dejarlo así o ignorarlo: queda en el
sistema sin tocar el Calendar, y se recuerda por evento (``decisiones_solo_lectura``) para que, al fijar la fecha del
Pase al local, esos turnos no vuelvan a Verificación mientras el título siga igual.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta

from turnos.agendar import NoSePuedeAgendar, _Google, limpiar_observacion, titulo_del_turno
from turnos.calendario_google import ClienteCalendar, EventoCambiadoError, EventoNoEncontradoError
from turnos.clientas import (
    ClientaNoEncontradaError,
    DatosClientaInvalidosError,
    guardar_clienta,
    limpiar_nombre,
    obtener_clienta,
)
from turnos.modelos import Clienta, ConfigSistema, EstadoTurno, EstadoVerificacion, MotivoVerificacion
from turnos.proceso_sync import pedir_sincronizacion
from turnos.repositorio import (
    DECISION_CLIENTA,
    DECISION_DEJAR,
    DECISION_IGNORAR,
    LibreGuardado,
    Repositorio,
    TurnoGuardado,
    VerificacionGuardada,
)
from turnos.telefonos import buscar_duplicado_telefono, separar_telefono_para_formulario
from turnos.titulos import (
    clienta_que_lo_pidio,
    interpretar_evento_calendar,
    normalizar_texto_busqueda,
    separar_nombre_apellido,
    separar_numero,
    separar_observacion,
)

NoSePuedeResolver = NoSePuedeAgendar  # mismos mensajes y mismo manejo en la pantalla

MOTIVOS_DE_CLIENTA = frozenset({
    MotivoVerificacion.NOMBRE_DESCONOCIDO,
    MotivoVerificacion.NOMBRE_COMPUESTO,
    MotivoVerificacion.TELEFONO_EXISTENTE,
    MotivoVerificacion.TELEFONO_NUEVO,
})
# Mientras alguno de estos siga abierto, la empleada del turno no está clara: el título no se toca.
_EMPLEADA_SIN_CONFIRMAR = frozenset({
    MotivoVerificacion.CONFLICTO_EMPLEADA,
    MotivoVerificacion.SIN_COLOR,
    MotivoVerificacion.TITULO_INVALIDO,
})
# Lo que dice el título de un turno: se puede pasar a bloqueo o ignorar si no es un turno de una clienta.
MOTIVOS_DEL_TITULO = MOTIVOS_DE_CLIENTA | _EMPLEADA_SIN_CONFIRMAR
_CAMBIO_EN_EL_CALENDAR = ("Ese turno cambió en el Calendar hace un momento: esperá unos segundos a que se "
                          "actualice y probá de nuevo.")


@dataclass(frozen=True)
class ClientaDelPendiente:
    """Lo que trae el título del turno, para precargar el alta o sugerir clientas."""

    nombre: str
    apellido: str
    telefono: str  # como va en el formulario (sin el +54 9); vacío si el título no traía
    pais: str
    telefono_titulo: str | None  # normalizado, para completar la ficha al elegir una clienta sin teléfono
    sugeridas: tuple[Clienta, ...]
    duena_telefono: Clienta | None  # el teléfono del título ya es de esta clienta
    observacion: str = ""  # para el turno al agregarla («manos» de «Jorgelina Lopez manos»)
    observacion_otra: str = ""  # al elegir una de la lista: lo que sigue a su nombre en el título
    misma: Clienta | None = None  # se llama así y está en la lista, pero sin este teléfono: ¿es ella?


def clienta_del_pendiente(repo: Repositorio, config: ConfigSistema,
                          v: VerificacionGuardada) -> ClientaDelPendiente | None:
    """Datos para las opciones de un pendiente de clienta (None si el pendiente es de otro tipo).

    Si el título no separa la observación con guion («Jorgelina Lopez manos»), se propone igual: lo que
    sigue al nombre de una clienta de la lista, o lo que va en minúscula después de un nombre con mayúscula.
    """
    if v.motivo not in MOTIVOS_DE_CLIENTA or len(v.turno_ids) != 1:
        return None
    try:
        g = repo.obtener_turno(v.turno_ids[0])
    except KeyError:
        return None
    clientas = repo.clientas()
    interp = interpretar_evento_calendar(g.titulo or v.titulo_original, g.color, config.empleadas, clientas)
    detectado, suelto = interp.nombre_clienta_detectado or "", ""
    if not interp.telefono_extraido:  # un número que no se pudo leer («15 4445 5676») va al teléfono, no al nombre
        detectado, suelto = separar_numero(detectado)
    nombre, apellido = interp.nombre_sugerido, interp.apellido_sugerido
    if suelto or (nombre is None and apellido is None):
        nombre, apellido, _ = separar_nombre_apellido(detectado)
    sugeridas = interp.clientas_sugeridas
    misma = interp.clienta_exacta if MotivoVerificacion.TELEFONO_NUEVO in interp.motivos_verificacion else None
    observacion = observacion_otra = interp.servicio or ""  # lo que dice el título ahora
    if not observacion:
        solo_nombre, observacion, _ = separar_observacion(detectado)
        if observacion:
            nombre, apellido, _ = separar_nombre_apellido(solo_nombre)
        _, observacion_otra, de_la_lista = separar_observacion(detectado, clientas)
        if de_la_lista is not None:  # «Jorgelina López» está en la lista: va primera
            sugeridas = (de_la_lista, *(c for c in sugeridas if c.id != de_la_lista.id))
            if (interp.telefono_extraido and interp.clienta_por_telefono is None
                    and de_la_lista.telefono != interp.telefono_extraido):
                misma = de_la_lista  # «Jorgelina Lopez 1144455676 manos»: ¿es ella con este número?
    if misma is not None:
        sugeridas = (misma, *(c for c in sugeridas if c.id != misma.id))
    pais, numero = separar_telefono_para_formulario(interp.telefono_extraido)
    if suelto and not numero:
        numero = suelto  # sin la característica no se puede leer: al guardar pide corregirlo
    if interp.clienta_por_telefono is not None and interp.clienta_por_telefono not in sugeridas:
        sugeridas = (interp.clienta_por_telefono, *sugeridas)
    return ClientaDelPendiente(
        nombre=limpiar_nombre(nombre), apellido=limpiar_nombre(apellido), telefono=numero, pais=pais,
        telefono_titulo=interp.telefono_extraido, sugeridas=tuple(sugeridas[:4]),
        duena_telefono=interp.clienta_por_telefono, observacion=observacion, observacion_otra=observacion_otra,
        misma=misma,
    )


def _pendiente_de_clienta(repo: Repositorio, verificacion_id: int) -> tuple[VerificacionGuardada, TurnoGuardado]:
    v = next((x for x in repo.verificaciones() if x.id == verificacion_id), None)
    if v is None:
        raise NoSePuedeResolver("Ese pendiente ya se resolvió.")
    if v.motivo not in MOTIVOS_DE_CLIENTA or len(v.turno_ids) != 1:
        raise NoSePuedeResolver("Ese pendiente no es de la clienta del turno.")
    return v, _turno_activo(repo, v.turno_ids[0])


def _turno_activo(repo: Repositorio, turno_id: int) -> TurnoGuardado:
    try:
        g = repo.obtener_turno(turno_id)
    except KeyError as exc:
        raise NoSePuedeResolver("Ese turno ya no existe.") from exc
    if g.turno.estado != EstadoTurno.ACTIVO:
        raise NoSePuedeResolver("Ese turno ya no está activo (se canceló o se ignoró).")
    return g


def _empleada_clara(repo: Repositorio, config: ConfigSistema, g: TurnoGuardado):  # noqa: ANN202
    """La empleada del turno, o None si no está clara (color y título no coinciden, sin color…)."""
    emp = next((e for e in config.empleadas if e.id == g.turno.empleada_id), None)
    if emp is None or g.turno.empleada_conflicto_id is not None:
        return None
    if any(p.motivo in _EMPLEADA_SIN_CONFIRMAR for p in repo.verificaciones_de_turno(g.turno.id)):
        return None
    return emp


def _titulo_con_clienta(repo: Repositorio, config: ConfigSistema, g: TurnoGuardado, clienta: Clienta,
                        observacion: str | None) -> str | None:
    """Título estándar con el nombre de la clienta, o None si la empleada del turno no está clara.

    Si el título era «viole Vero Rossi» y se confirma que es de Vero (lo pidió para otra persona), queda el texto
    de antes: «viole Vero Rossi - Empleada»."""
    emp = _empleada_clara(repo, config, g)
    if emp is None:
        return None
    interp = interpretar_evento_calendar(g.titulo, g.color, config.empleadas, repo.clientas())
    pidio = clienta_que_lo_pidio(interp)
    nombre = clienta.nombre_completo
    if pidio is not None and pidio.id == clienta.id:
        nombre = f"{interp.texto_previo} {nombre}"
    return titulo_del_turno(config, emp, nombre, observacion)


def _cambiar_titulo(cliente: ClienteCalendar | None, g: TurnoGuardado, titulo: str) -> TurnoGuardado:
    """Cambia el título en el Calendar si el evento sigue como lo conoce el sistema (RF12)."""
    if cliente is None:
        raise NoSePuedeResolver("No hay conexión con Google Calendar configurada.")
    with _Google("el turno no se cambió"):
        try:
            actual = cliente.obtener_evento(g.turno.evento_google_id or "")
        except EventoNoEncontradoError:
            actual = None
        if actual is None or actual.estado == "cancelled":
            raise NoSePuedeResolver("Ese turno ya no está en el Calendar.")
        if (actual.titulo, actual.inicio, actual.fin) != (g.titulo, g.turno.inicio, g.turno.fin):
            raise NoSePuedeResolver(_CAMBIO_EN_EL_CALENDAR)
        try:
            nuevo = cliente.actualizar_evento(actual.id, titulo=titulo, etag_esperado=actual.etag)
        except EventoCambiadoError as exc:
            raise NoSePuedeResolver(_CAMBIO_EN_EL_CALENDAR) from exc
    return replace(g, titulo=nuevo.titulo, color=nuevo.color)


def _completar_telefono(repo: Repositorio, clienta: Clienta, telefono: str | None, *, reemplazar: bool = False) -> bool:
    """Si la ficha no tiene teléfono y el turno traía uno que no es de nadie, queda guardado (RF15).

    Con ``reemplazar`` (confirmó que es su número nuevo) también si tenía otro.
    """
    if not telefono or telefono == clienta.telefono or (clienta.telefono and not reemplazar):
        return False
    if buscar_duplicado_telefono(telefono, repo.clientas(), excluir_clienta_id=clienta.id) is not None:
        return False
    consulta = "UPDATE clientas SET telefono = ? WHERE id = ?" + ("" if reemplazar else " AND telefono IS NULL")
    try:
        cursor = repo.conexion.execute(consulta, (telefono, clienta.id))
    except sqlite3.IntegrityError:
        return False
    return cursor.rowcount == 1


@dataclass(frozen=True)
class Vinculado:
    turno: TurnoGuardado
    clienta: Clienta
    titulo_cambiado: bool
    telefono_guardado: bool
    seguidos: int = 0  # en Dos juntos, cuántos turnos más quedaron a su nombre
    solo_lectura: bool = False  # quedó en el sistema sin tocar el Calendar (y se recuerda para el Pase)


def vincular_clienta(repo: Repositorio, cliente: ClienteCalendar | None, config: ConfigSistema, *,
                     verificacion_id: int, clienta_id: int, ahora: datetime,
                     completar_telefono: bool = True, observacion: str | None = None,
                     reemplazar_telefono: bool = False) -> Vinculado:
    """El turno es de una clienta que ya está en la lista: queda a su nombre (también en el Calendar).

    Con ``completar_telefono``, si la clienta no tiene teléfono y el título traía uno, se le guarda; con
    ``reemplazar_telefono`` («Es ella: cambiarle el teléfono»), aunque tuviera otro.
    ``observacion`` («manos») queda en el turno y en el título; None deja la que tenía.
    En solo lectura el título no se cambia: queda vinculado en la base y se recuerda para el Pase.
    """
    v, g = _pendiente_de_clienta(repo, verificacion_id)
    try:
        clienta = obtener_clienta(repo.conexion, clienta_id)
    except ClientaNoEncontradaError as exc:
        raise NoSePuedeResolver("Elegí una clienta de la lista.") from exc
    nueva_observacion = limpiar_observacion(observacion) if observacion is not None else None
    datos = clienta_del_pendiente(repo, config, v)

    # Dos juntos es de una sola clienta: el otro turno, si todavía no tiene clienta, queda con la misma.
    seguidos = [o for o in repo.turnos_del_grupo(g.turno.grupo_id)
                if o.turno.id != g.turno.id and o.turno.clienta_id is None] if g.turno.grupo_id else []
    turnos = [g, *seguidos]
    # Sin observación nueva queda la que dice el título (la copia en la base puede ser de cómo se leía antes).
    servicios = {t.turno.id: nueva_observacion if observacion is not None else
                 interpretar_evento_calendar(t.titulo, t.color, config.empleadas, ()).servicio for t in turnos}
    titulos = {t.turno.id: _titulo_con_clienta(repo, config, t, clienta, servicios[t.turno.id]) for t in turnos}
    listos: list[TurnoGuardado] = []
    cambiado = False
    solo_lectura = config.modo_solo_lectura
    for i, t in enumerate(turnos):
        titulo = titulos[t.turno.id]
        if not solo_lectura and titulo and titulo != t.titulo and t.turno.inicio >= ahora and t.turno.evento_google_id:
            t = _cambiar_titulo(cliente, t, titulo)  # primero el Calendar: si falla, no cambia nada en la base
            cambiado = cambiado or i == 0
        listos.append(t)
    for t in listos:
        repo.actualizar_turno(replace(t.turno, clienta_id=clienta.id, servicio=servicios[t.turno.id]),
                              t.titulo, t.color, t.origen)
        for p in repo.verificaciones_de_turno(t.turno.id):
            if p.motivo in MOTIVOS_DE_CLIENTA:
                repo.cambiar_estado_verificacion(p.id, EstadoVerificacion.RESUELTA)
        if solo_lectura:
            repo.guardar_decision_solo_lectura(t, DECISION_CLIENTA, ahora, clienta_id=clienta.id,
                                               servicio=servicios[t.turno.id])
    telefono = completar_telefono and _completar_telefono(repo, clienta, datos.telefono_titulo if datos else None,
                                                          reemplazar=reemplazar_telefono)
    repo.commit()
    pedir_sincronizacion(repo, ahora)
    return Vinculado(repo.obtener_turno(g.turno.id), obtener_clienta(repo.conexion, clienta.id), cambiado, telefono,
                     len(seguidos), solo_lectura)


def agregar_clienta(repo: Repositorio, cliente: ClienteCalendar | None, config: ConfigSistema, *,
                    verificacion_id: int, nombre: str, apellido: str, telefono: str | None, pais: str = "AR",
                    ahora: datetime, observacion: str | None = None) -> Vinculado:
    """Da de alta a la clienta (mismas validaciones que la pestaña Clientas) y le vincula el turno.

    Errores de los datos (también de la observación): DatosClientaInvalidosError, sin crear nada. Si la
    clienta se crea pero el turno no se puede vincular (por ejemplo, sin conexión), la clienta queda en la
    lista igual.
    """
    _, g = _pendiente_de_clienta(repo, verificacion_id)  # antes de crear nada
    try:
        limpia = limpiar_observacion(observacion)
        emp = _empleada_clara(repo, config, g)
        if limpia and emp and limpiar_nombre(nombre):
            completo = " ".join(x for x in (limpiar_nombre(nombre), limpiar_nombre(apellido)) if x)
            titulo_del_turno(config, emp, completo, limpia)
    except NoSePuedeResolver as exc:
        raise DatosClientaInvalidosError({"observacion": str(exc)}) from exc
    nueva = guardar_clienta(repo.conexion, nombre=nombre, apellido=apellido, telefono=telefono, pais=pais)
    try:
        # El teléfono es el que quedó en el formulario: si lo borró, no se vuelve a tomar del título.
        return vincular_clienta(repo, cliente, config, verificacion_id=verificacion_id, clienta_id=nueva.id,
                                ahora=ahora, completar_telefono=False, observacion=observacion)
    except NoSePuedeResolver as exc:
        raise NoSePuedeResolver(f"Se agregó a {nueva.nombre_completo}, pero el turno no quedó a su nombre: {exc} "
                                "Después elegila con «Es otra clienta».") from exc


def ignorar_turno(repo: Repositorio, *, verificacion_id: int, ahora: datetime,
                  solo_lectura: bool = False) -> TurnoGuardado:
    """No es el turno de una clienta (por ejemplo, una nota): deja de ocupar el horario y de pedir revisión.

    El evento queda en el Calendar como está (RF16). En solo lectura se recuerda para el Pase.
    """
    v = next((x for x in repo.verificaciones() if x.id == verificacion_id), None)
    if v is None:
        raise NoSePuedeResolver("Ese pendiente ya se resolvió.")
    if len(v.turno_ids) != 1:
        raise NoSePuedeResolver("Ese pendiente tiene varios turnos: se resuelve de otra forma.")
    g = _turno_activo(repo, v.turno_ids[0])
    g = repo.actualizar_turno(replace(g.turno, estado=EstadoTurno.IGNORADO), g.titulo, g.color, g.origen)
    for p in repo.verificaciones_de_turno(g.turno.id):
        repo.cambiar_estado_verificacion(p.id, EstadoVerificacion.IGNORADA)
    if solo_lectura:
        repo.guardar_decision_solo_lectura(g, DECISION_IGNORAR, ahora)
    repo.commit()
    pedir_sincronizacion(repo, ahora)  # para que acomode los LIBRE de ese rato
    return g


def dejar_asi(repo: Repositorio, *, verificacion_id: int, ahora: datetime, solo_lectura: bool = False) -> TurnoGuardado:
    """Es una clienta que no se va a cargar (por ejemplo «señora de la calle»): el turno queda como está.

    Sigue ocupando el horario; el pendiente no vuelve salvo que alguien cambie el evento en el Calendar.
    En solo lectura se recuerda para el Pase.
    """
    _, g = _pendiente_de_clienta(repo, verificacion_id)
    for p in repo.verificaciones_de_turno(g.turno.id):
        if p.motivo in MOTIVOS_DE_CLIENTA:
            repo.cambiar_estado_verificacion(p.id, EstadoVerificacion.RESUELTA)
    if solo_lectura:
        repo.guardar_decision_solo_lectura(g, DECISION_DEJAR, ahora)
    repo.commit()
    return g


# ==================================================================== LIBRE fuera de horario
def libre_del_pendiente(repo: Repositorio, v: VerificacionGuardada) -> LibreGuardado | None:
    """El LIBRE puesto a mano fuera de horario al que se refiere el pendiente (None si ya no está)."""
    if v.motivo != MotivoVerificacion.LIBRE_FUERA_DE_HORARIO or not (v.firma or "").startswith("libre_extra|"):
        return None
    return repo.libres_con_evento().get(v.firma.split("|", 1)[1])


def _pendiente_de_libre(repo: Repositorio, verificacion_id: int) -> VerificacionGuardada:
    v = next((x for x in repo.verificaciones() if x.id == verificacion_id), None)
    if v is None:
        raise NoSePuedeResolver("Ese pendiente ya se resolvió.")
    if v.motivo != MotivoVerificacion.LIBRE_FUERA_DE_HORARIO:
        raise NoSePuedeResolver("Ese pendiente no es de un LIBRE.")
    return v


def confirmar_libre(repo: Repositorio, *, verificacion_id: int) -> LibreGuardado | None:
    """«Sí, está libre»: ese día u horario la empleada sí va a estar. El LIBRE queda como está."""
    v = _pendiente_de_libre(repo, verificacion_id)
    g = libre_del_pendiente(repo, v)
    repo.cambiar_estado_verificacion(v.id, EstadoVerificacion.RESUELTA)
    repo.commit()
    return g


def borrar_libre(repo: Repositorio, cliente: ClienteCalendar | None, *, verificacion_id: int,
                 ahora: datetime) -> LibreGuardado | None:
    """«Borrar»: no va a estar. Se borra el LIBRE del Calendar (si todavía no empezó: lo que pasó no se borra)."""
    v = _pendiente_de_libre(repo, verificacion_id)
    g = libre_del_pendiente(repo, v)
    if g is not None:
        if g.bloque.inicio < ahora:
            raise NoSePuedeResolver(f"«{g.titulo}» ya empezó, y lo que ya pasó no se borra del Calendar: "
                                    "usá «Sí, está libre» para dejarlo.")
        if cliente is None:
            raise NoSePuedeResolver("No hay conexión con Google Calendar configurada.")
        with _Google("el LIBRE no se borró"):
            try:
                actual = cliente.obtener_evento(g.bloque.evento_google_id or "")
            except EventoNoEncontradoError:
                actual = None
            if actual is not None and actual.estado != "cancelled":
                if (actual.titulo, actual.inicio, actual.fin) != (g.titulo, g.bloque.inicio, g.bloque.fin):
                    raise NoSePuedeResolver("Ese LIBRE cambió en el Calendar hace un momento: esperá unos segundos "
                                            "a que se actualice y probá de nuevo.")
                try:
                    cliente.borrar_evento(actual.id, etag_esperado=actual.etag)
                except EventoCambiadoError as exc:
                    raise NoSePuedeResolver("Ese LIBRE cambió en el Calendar hace un momento: esperá unos segundos "
                                            "a que se actualice y probá de nuevo.") from exc
        repo.borrar_libre(g.bloque.id)
    repo.cambiar_estado_verificacion(v.id, EstadoVerificacion.RESUELTA)
    repo.commit()
    pedir_sincronizacion(repo, ahora)  # si hace falta, la sincronización acomoda los LIBRE de ese día
    return g


# ==================================================================== pasarlo a bloqueo
MAX_DIAS_BLOQUEO = 60


class DatosBloqueoInvalidosError(ValueError):
    """Hay campos del bloqueo para corregir. ``errores`` va de nombre de campo a mensaje."""

    def __init__(self, errores: dict[str, str]) -> None:
        super().__init__(" ".join(errores.values()))
        self.errores = errores


@dataclass(frozen=True)
class BloqueoPropuesto:
    """Lo que el panel precarga para pasar un evento a bloqueo: lo que dice el evento."""

    empleada_id: int | None
    fecha: date
    desde: time
    hasta: time
    motivo: str


def bloqueo_del_pendiente(repo: Repositorio, config: ConfigSistema, v: VerificacionGuardada) -> BloqueoPropuesto | None:
    if v.motivo not in MOTIVOS_DEL_TITULO or len(v.turno_ids) != 1:
        return None
    try:
        g = repo.obtener_turno(v.turno_ids[0])
    except KeyError:
        return None
    interp = interpretar_evento_calendar(g.titulo or v.titulo_original, g.color, config.empleadas, repo.clientas())
    texto = " ".join(x for x in (interp.nombre_clienta_detectado, interp.servicio) if x)
    tz = config.zona_horaria
    inicio, fin = g.turno.inicio.astimezone(tz), g.turno.fin.astimezone(tz)
    return BloqueoPropuesto(
        empleada_id=g.turno.empleada_id if any(e.id == g.turno.empleada_id for e in config.empleadas) else None,
        fecha=inicio.date(), desde=inicio.time(), hasta=fin.time() if fin.date() == inicio.date() else time(23, 59),
        motivo=_limpiar_motivo(texto),
    )


def _limpiar_motivo(texto: str | None) -> str:
    """Sin guiones (en el Calendar separan las partes del título) y con mayúscula al principio."""
    limpio = " ".join(re.sub(r"[-–—]", " ", texto or "").split())[:60]
    return limpio[:1].upper() + limpio[1:]


@dataclass(frozen=True)
class BloqueoCreado:
    titulo: str
    descripcion: str  # «Nico, mié 2/12 de 15:00 a 16:30»
    turnos_debajo: int  # turnos de clientas que quedan bajo el bloqueo (pasan a Verificación)


def pasar_a_bloqueo(repo: Repositorio, cliente: ClienteCalendar | None, config: ConfigSistema, *,
                    verificacion_id: int, empleada: str, todo_el_dia: bool, fecha: date | None,
                    fecha_hasta: date | None, desde: time | None, hasta: time | None, motivo: str,
                    ahora: datetime) -> BloqueoCreado:
    """No es una clienta: alguien no está («tengo médico», «no estoy»). El evento pasa a ser un bloqueo.

    Se crea el bloqueo en el Calendar con el formato que reconoce la sincronización («NO DISPONIBLE -
    motivo - Empleada», o «CERRADO - motivo» para todo el local), con el día y el horario elegidos, y
    se borra el evento original. Los turnos que queden debajo no se borran: la sincronización los
    manda a Verificación (RF7).

    Si el evento ya empezó no se hace: lo que ya pasó nunca se borra del Calendar (RNF9).
    """
    v = next((x for x in repo.verificaciones() if x.id == verificacion_id), None)
    if v is None:
        raise NoSePuedeResolver("Ese pendiente ya se resolvió.")
    if v.motivo not in MOTIVOS_DEL_TITULO or len(v.turno_ids) != 1:
        raise NoSePuedeResolver("Ese pendiente no se pasa a bloqueo.")
    g = _turno_activo(repo, v.turno_ids[0])
    if g.turno.inicio < ahora:
        raise NoSePuedeResolver(f"«{g.titulo}» ya empezó, y lo que ya pasó no se borra del Calendar: "
                                "usá «Dejar así» o «Ignorar».")
    tz = config.zona_horaria
    errores: dict[str, str] = {}
    emp = None
    if empleada != "local":
        emp = next((e for e in config.empleadas if str(e.id) == str(empleada)), None)
        if emp is None:
            errores["empleada"] = "Elegí quién no está (o todo el local)."
    motivo = _limpiar_motivo(motivo)
    if any(normalizar_texto_busqueda(motivo) == normalizar_texto_busqueda(e.nombre) for e in config.empleadas):
        errores["motivo"] = "El motivo no puede ser el nombre de una empleada."
    if fecha is None:
        errores["fecha"] = "Elegí el día."
    inicio = fin = None
    if fecha is not None and todo_el_dia:
        ultimo = fecha_hasta or fecha
        if ultimo < fecha:
            errores["fecha_hasta"] = "El último día no puede ser antes del primero."
        elif (ultimo - fecha).days >= MAX_DIAS_BLOQUEO:
            errores["fecha_hasta"] = f"Como mucho {MAX_DIAS_BLOQUEO} días seguidos."
        else:
            inicio = datetime.combine(fecha, time(0), tzinfo=tz)
            fin = datetime.combine(ultimo + timedelta(days=1), time(0), tzinfo=tz)
    elif fecha is not None:
        if desde is None or hasta is None:
            errores["horario"] = "Escribí desde y hasta qué hora (por ejemplo 15:00 y 16:30)."
        elif hasta <= desde:
            errores["horario"] = "La hora de fin tiene que ser después de la de inicio."
        else:
            inicio, fin = datetime.combine(fecha, desde, tzinfo=tz), datetime.combine(fecha, hasta, tzinfo=tz)
    if fin is not None and fin <= ahora:
        errores["fecha"] = "Ese horario ya pasó."
    if errores:
        raise DatosBloqueoInvalidosError(errores)
    assert inicio is not None and fin is not None and fecha is not None

    if emp is not None:
        titulo = f"NO DISPONIBLE - {motivo} - {emp.nombre}" if motivo else f"NO DISPONIBLE - {emp.nombre}"
    else:
        titulo = f"CERRADO - {motivo}" if motivo else "CERRADO"
    quien = emp.nombre if emp else "Todo el local"
    dia = f"{_DIAS[fecha.weekday()]} {fecha.day}/{fecha.month}"
    if todo_el_dia:
        ultimo = (fin - timedelta(days=1)).date()
        cuando = f"{dia}, todo el día" if ultimo == fecha else f"del {dia} al {_DIAS[ultimo.weekday()]} {ultimo.day}/{ultimo.month}"
    else:
        cuando = f"{dia} de {_hora(inicio)} a {_hora(fin)}"

    if cliente is None:
        raise NoSePuedeResolver("No hay conexión con Google Calendar configurada.")
    with _Google("no se pasó a bloqueo"):
        # Primero se mira que el evento siga como lo conoce el sistema; después se crea el bloqueo y
        # recién ahí se borra el original (si algo falla, el turno original no se pierde).
        try:
            actual = cliente.obtener_evento(g.turno.evento_google_id or "")
        except EventoNoEncontradoError:
            actual = None
        if actual is not None and actual.estado != "cancelled" and \
                (actual.titulo, actual.inicio, actual.fin) != (g.titulo, g.turno.inicio, g.turno.fin):
            raise NoSePuedeResolver(_CAMBIO_EN_EL_CALENDAR)
        color = emp.color_id if emp else None
        if todo_el_dia:
            cliente.crear_evento_dia_completo(titulo, fecha, (fin - timedelta(days=1)).date(), color_id=color)
        else:
            cliente.crear_evento(titulo, inicio, fin, color_id=color)
        if actual is not None and actual.estado != "cancelled":
            try:
                cliente.borrar_evento(actual.id, etag_esperado=actual.etag)
            except EventoCambiadoError as exc:
                raise NoSePuedeResolver(f"Se creó el bloqueo, pero «{g.titulo}» cambió en el Calendar hace un "
                                        "momento: revisalo ahí.") from exc
    repo.cancelar_turno(g.turno.id)
    for p in repo.verificaciones_de_turno(g.turno.id):
        repo.cambiar_estado_verificacion(p.id, EstadoVerificacion.RESUELTA)
    repo.commit()
    debajo = [x for x in repo.turnos_entre(inicio, fin)
              if x.turno.id != g.turno.id and (emp is None or x.turno.afecta_a_empleada(emp.id))]
    pedir_sincronizacion(repo, ahora)  # registra el bloqueo, saca los LIBRE de ese rato y revisa los turnos de abajo
    return BloqueoCreado(titulo, f"{quien}, {cuando}", len(debajo))


_DIAS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")


def _hora(momento: datetime) -> str:
    return f"{momento.hour}:{momento.minute:02d}"
