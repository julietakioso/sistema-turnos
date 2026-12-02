"""Resolver pendientes del panel de Verificación desde la Agenda (RF16).

Por ahora, los de la clienta del turno: «clienta que no está en la lista», «nombre compuesto» y
«el teléfono es de otra clienta». Se puede agregar la clienta (corrigiendo el nombre si hace falta),
elegir una que ya está en la lista o ignorar el evento si no es el turno de una clienta.

Al elegir la clienta, el título del Calendar pasa al formato estándar con su nombre (RF14): el nombre
solo se cambia cuando alguien lo confirma acá (RF16). Los turnos que ya empezaron no se tocan en el
Calendar (RF12): solo quedan vinculados en la base.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from datetime import datetime

from turnos.agendar import NoSePuedeAgendar, _Google
from turnos.calendario_google import ClienteCalendar, EventoCambiadoError, EventoNoEncontradoError
from turnos.clientas import ClientaNoEncontradaError, guardar_clienta, limpiar_nombre, obtener_clienta
from turnos.modelos import Clienta, ConfigSistema, EstadoTurno, EstadoVerificacion, MotivoVerificacion
from turnos.proceso_sync import pedir_sincronizacion
from turnos.repositorio import Repositorio, TurnoGuardado, VerificacionGuardada
from turnos.telefonos import buscar_duplicado_telefono, separar_telefono_para_formulario
from turnos.titulos import formatear_titulo_estandar, interpretar_evento_calendar, separar_nombre_apellido

NoSePuedeResolver = NoSePuedeAgendar  # mismos mensajes y mismo manejo en la pantalla

MOTIVOS_DE_CLIENTA = frozenset({
    MotivoVerificacion.NOMBRE_DESCONOCIDO,
    MotivoVerificacion.NOMBRE_COMPUESTO,
    MotivoVerificacion.TELEFONO_EXISTENTE,
})
# Mientras alguno de estos siga abierto, la empleada del turno no está clara: el título no se toca.
_EMPLEADA_SIN_CONFIRMAR = frozenset({
    MotivoVerificacion.CONFLICTO_EMPLEADA,
    MotivoVerificacion.SIN_COLOR,
    MotivoVerificacion.TITULO_INVALIDO,
})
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


def clienta_del_pendiente(repo: Repositorio, config: ConfigSistema,
                          v: VerificacionGuardada) -> ClientaDelPendiente | None:
    """Datos para las opciones de un pendiente de clienta (None si el pendiente es de otro tipo)."""
    if v.motivo not in MOTIVOS_DE_CLIENTA or len(v.turno_ids) != 1:
        return None
    try:
        g = repo.obtener_turno(v.turno_ids[0])
    except KeyError:
        return None
    interp = interpretar_evento_calendar(g.titulo or v.titulo_original, g.color, config.empleadas, repo.clientas())
    nombre, apellido = interp.nombre_sugerido, interp.apellido_sugerido
    if nombre is None and apellido is None:
        nombre, apellido, _ = separar_nombre_apellido(interp.nombre_clienta_detectado or "")
    pais, numero = separar_telefono_para_formulario(interp.telefono_extraido)
    sugeridas = interp.clientas_sugeridas
    if interp.clienta_por_telefono is not None and interp.clienta_por_telefono not in sugeridas:
        sugeridas = (interp.clienta_por_telefono, *sugeridas)
    return ClientaDelPendiente(
        nombre=limpiar_nombre(nombre), apellido=limpiar_nombre(apellido), telefono=numero, pais=pais,
        telefono_titulo=interp.telefono_extraido, sugeridas=tuple(sugeridas[:4]),
        duena_telefono=interp.clienta_por_telefono,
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


def _titulo_con_clienta(repo: Repositorio, config: ConfigSistema, g: TurnoGuardado, clienta: Clienta) -> str | None:
    """Título estándar con el nombre de la clienta, o None si la empleada del turno no está clara."""
    emp = next((e for e in config.empleadas if e.id == g.turno.empleada_id), None)
    if emp is None or g.turno.empleada_conflicto_id is not None:
        return None
    if any(p.motivo in _EMPLEADA_SIN_CONFIRMAR for p in repo.verificaciones_de_turno(g.turno.id)):
        return None
    return formatear_titulo_estandar(clienta.nombre_completo, emp.nombre, g.turno.servicio)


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


def _completar_telefono(repo: Repositorio, clienta: Clienta, telefono: str | None) -> bool:
    """Si la ficha no tiene teléfono y el turno traía uno que no es de nadie, queda guardado (RF15)."""
    if not telefono or clienta.telefono or buscar_duplicado_telefono(telefono, repo.clientas()) is not None:
        return False
    try:
        repo.conexion.execute("UPDATE clientas SET telefono = ? WHERE id = ? AND telefono IS NULL",
                              (telefono, clienta.id))
    except sqlite3.IntegrityError:
        return False
    return True


@dataclass(frozen=True)
class Vinculado:
    turno: TurnoGuardado
    clienta: Clienta
    titulo_cambiado: bool
    telefono_guardado: bool
    seguidos: int = 0  # en Dos juntos, cuántos turnos más quedaron a su nombre


def vincular_clienta(repo: Repositorio, cliente: ClienteCalendar | None, config: ConfigSistema, *,
                     verificacion_id: int, clienta_id: int, ahora: datetime,
                     completar_telefono: bool = True) -> Vinculado:
    """El turno es de una clienta que ya está en la lista: queda a su nombre (también en el Calendar).

    Con ``completar_telefono``, si la clienta no tiene teléfono y el título traía uno, se le guarda.
    """
    v, g = _pendiente_de_clienta(repo, verificacion_id)
    try:
        clienta = obtener_clienta(repo.conexion, clienta_id)
    except ClientaNoEncontradaError as exc:
        raise NoSePuedeResolver("Elegí una clienta de la lista.") from exc
    datos = clienta_del_pendiente(repo, config, v)

    # Dos juntos es de una sola clienta: el otro turno, si todavía no tiene clienta, queda con la misma.
    seguidos = [o for o in repo.turnos_del_grupo(g.turno.grupo_id)
                if o.turno.id != g.turno.id and o.turno.clienta_id is None] if g.turno.grupo_id else []
    listos: list[TurnoGuardado] = []
    cambiado = False
    for i, t in enumerate([g, *seguidos]):
        titulo = _titulo_con_clienta(repo, config, t, clienta)
        if titulo and titulo != t.titulo and t.turno.inicio >= ahora and t.turno.evento_google_id:
            t = _cambiar_titulo(cliente, t, titulo)  # primero el Calendar: si falla, no cambia nada en la base
            cambiado = cambiado or i == 0
        listos.append(t)
    for t in listos:
        repo.actualizar_turno(replace(t.turno, clienta_id=clienta.id), t.titulo, t.color, t.origen)
        for p in repo.verificaciones_de_turno(t.turno.id):
            if p.motivo in MOTIVOS_DE_CLIENTA:
                repo.cambiar_estado_verificacion(p.id, EstadoVerificacion.RESUELTA)
    telefono = completar_telefono and _completar_telefono(repo, clienta, datos.telefono_titulo if datos else None)
    repo.commit()
    pedir_sincronizacion(repo, ahora)
    return Vinculado(repo.obtener_turno(g.turno.id), obtener_clienta(repo.conexion, clienta.id), cambiado, telefono,
                     len(seguidos))


def agregar_clienta(repo: Repositorio, cliente: ClienteCalendar | None, config: ConfigSistema, *,
                    verificacion_id: int, nombre: str, apellido: str, telefono: str | None, pais: str = "AR",
                    ahora: datetime) -> Vinculado:
    """Da de alta a la clienta (mismas validaciones que la pestaña Clientas) y le vincula el turno.

    Errores de los datos: DatosClientaInvalidosError, sin crear nada. Si la clienta se crea pero el
    turno no se puede vincular (por ejemplo, sin conexión), la clienta queda en la lista igual.
    """
    _pendiente_de_clienta(repo, verificacion_id)  # antes de crear nada
    nueva = guardar_clienta(repo.conexion, nombre=nombre, apellido=apellido, telefono=telefono, pais=pais)
    try:
        # El teléfono es el que quedó en el formulario: si lo borró, no se vuelve a tomar del título.
        return vincular_clienta(repo, cliente, config, verificacion_id=verificacion_id, clienta_id=nueva.id,
                                ahora=ahora, completar_telefono=False)
    except NoSePuedeResolver as exc:
        raise NoSePuedeResolver(f"Se agregó a {nueva.nombre_completo}, pero el turno no quedó a su nombre: {exc} "
                                "Después elegila con «Es otra clienta».") from exc


def ignorar_turno(repo: Repositorio, *, verificacion_id: int, ahora: datetime) -> TurnoGuardado:
    """No es el turno de una clienta (por ejemplo, una nota): deja de ocupar el horario y de pedir revisión.

    El evento queda en el Calendar como está (RF16).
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
    repo.commit()
    pedir_sincronizacion(repo, ahora)  # para que acomode los LIBRE de ese rato
    return g
