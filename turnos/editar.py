"""Cambiar un turno desde la vista del día: la clienta, la observación, la empleada, el día y el horario.

Se toca el turno y «Editar»: el formulario de arriba se llena con lo que tiene y se cambia lo que haga falta.
Al guardar, primero se cambia el evento en Google Calendar, si sigue como lo conoce el sistema (RF12), y
después la base, como al agendar. Los avisos para confirmar son los de agendar (RF5, RF6) para el lugar
nuevo, sin contar el turno mismo; si el horario no cambia, solo se mira que la clienta no tenga otro turno a
la vez. Lo que ya pasó no se cambia (RF12, RNF9); uno que ya empezó y no terminó sí (la clienta llega más
tarde). Los LIBRE de los dos días los acomoda la sincronización.

En un turno seguido (Dos juntos) se cambia solo el que se tocó: el otro queda como está.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

from turnos.agenda import validar_duracion_min
from turnos.agendar import (
    AvisosAlAgendar,
    NoSePuedeAgendar,
    _Google,
    _empleada,
    limpiar_observacion,
    opciones_de_horario,
    para_quien,
    revisar_turno,
    titulo_del_turno,
)
from turnos.calendario_google import ClienteCalendar, EventoCambiadoError, EventoNoEncontradoError
from turnos.clientas import ClientaNoEncontradaError, obtener_clienta
from turnos.empleadas import texto_hora
from turnos.modelos import Clienta, ConfigSistema, EstadoTurno, EstadoVerificacion, MotivoVerificacion
from turnos.proceso_sync import pedir_sincronizacion
from turnos.repositorio import ORIGEN_SISTEMA, PROP_CLIENTA, PROP_ORIGEN, Repositorio, TurnoGuardado
from turnos.telefonos import formatear_telefono_visual
from turnos.titulos import interpretar_evento_calendar, normalizar_texto_busqueda, separar_numero, separar_observacion
from turnos.verificacion import MOTIVOS_DE_CLIENTA, _completar_telefono

_CAMBIO_EN_EL_CALENDAR = ("Ese turno cambió en el Calendar hace un momento: esperá unos segundos a que se "
                          "actualice y probá de nuevo.")
# Con el lugar cambiado y los avisos confirmados, lo que decían ya no corre (si vuelve a pasar, la sincronización
# lo ve de nuevo en el día).
_DEL_LUGAR = frozenset({MotivoVerificacion.TURNOS_SUPERPUESTOS, MotivoVerificacion.CONFLICTO_BLOQUEO})


@dataclass(frozen=True)
class TurnoParaEditar:
    """Lo que se precarga en el formulario para cambiar un turno."""

    guardado: TurnoGuardado
    clienta_id: int | None
    clienta_nombre: str
    observacion: str
    empleada_id: int | None
    duracion_min: int
    manual: bool  # su hora no está entre las que se ofrecen (sobreturno, fuera de su horario, encima de otro…)
    duracion_rara: bool  # no es de 15 min a 2 h (cargado a mano en el Calendar): se puede dejar así
    seguido: str | None  # Dos juntos: «Nico 11:00–12:00», que no se mueve
    texto_previo: str = ""  # «viole»: el turno lo pidió la clienta para otra persona

    @property
    def fecha(self) -> date:
        return self.guardado.turno.inicio.date()

    @property
    def inicio(self) -> str:
        return f"{self.guardado.turno.inicio:%H:%M}"


@dataclass(frozen=True)
class TurnoEditado:
    antes: TurnoGuardado
    despues: TurnoGuardado
    nombre: str  # de la clienta, como quedó
    cambio_lugar: bool  # el día, el horario, la duración o la empleada
    sin_cambios: bool = False
    falta_cargar: bool = False  # la clienta no está en la lista: quedó en Verificación para cargarla
    telefono_guardado: bool = False  # el teléfono que traía el título pasó a su ficha
    seguido: str | None = None  # Dos juntos: el otro turno, que quedó como estaba


def turno_editable(repo: Repositorio, turno_id: int, ahora: datetime) -> TurnoGuardado:
    try:
        g = repo.obtener_turno(turno_id)
    except KeyError as exc:
        raise NoSePuedeAgendar("Ese turno ya no existe.") from exc
    if g.turno.estado != EstadoTurno.ACTIVO:
        raise NoSePuedeAgendar("Ese turno ya no está activo (se canceló o se ignoró).")
    if g.turno.fin <= ahora:
        raise NoSePuedeAgendar("Ese turno ya pasó: no se cambia desde el sistema.")
    if not g.turno.evento_google_id:
        raise NoSePuedeAgendar("Ese turno ya no está en el Calendar.")
    return g


def _minutos(g: TurnoGuardado) -> int:
    return int((g.turno.fin - g.turno.inicio).total_seconds() // 60)


def _duracion_valida(minutos: int) -> bool:
    try:
        validar_duracion_min(minutos)
    except ValueError:
        return False
    return True


@dataclass(frozen=True)
class _DelTitulo:
    clienta: Clienta | None  # de la lista
    nombre: str  # como va en el campo Clienta
    observacion: str
    telefono: str | None  # el que trae el título, si trae
    nombre_original: str  # el nombre tal como está en el título (con la observación pegada, si la hay)
    numero: str = ""  # un número que no se pudo leer como teléfono («15 4445 5676»): no va en el campo Clienta
    texto_previo: str = ""  # «viole»: el turno lo pidió la clienta para otra persona


def _del_titulo(repo: Repositorio, config: ConfigSistema, g: TurnoGuardado) -> _DelTitulo:
    """La clienta (de la lista o el nombre del título), la observación y el teléfono que trae el título.

    Si el título no separa la observación con guion («Jorgelina Lopez manos»), se propone igual (lo que va
    en minúscula después de un nombre con mayúscula).
    """
    interp = interpretar_evento_calendar(g.titulo, g.color, config.empleadas, repo.clientas())
    # Lo que dice el título ahora (la copia en la base puede ser de cómo se leía el título antes).
    observacion = _observacion_posible(repo, config, interp.servicio or "")
    original = interp.nombre_clienta_detectado or ""
    clienta = None
    if g.turno.clienta_id is not None:
        try:
            clienta = obtener_clienta(repo.conexion, g.turno.clienta_id)
        except ClientaNoEncontradaError:
            clienta = None
    if clienta is not None:
        previo = interp.texto_previo if clienta in interp.clientas_sugeridas else None
        return _DelTitulo(clienta, clienta.nombre_completo, observacion, interp.telefono_extraido, original,
                          texto_previo=previo or "")
    nombre, numero = (original, "") if interp.telefono_extraido else separar_numero(original)
    if not observacion:
        nombre, observacion, _ = separar_observacion(nombre)
    return _DelTitulo(None, nombre, observacion, interp.telefono_extraido, original, numero)


def _observacion_posible(repo: Repositorio, config: ConfigSistema, observacion: str) -> str:
    """La observación del título, salvo que sea (o se parezca a) el nombre de una empleada: «Ana Ruiz - Sofi»
    con Sofi borrada en Nosotras, o «Ana Ruiz - Juli» con el color de otra. Eso no se precarga."""
    if not observacion:
        return ""
    clave = normalizar_texto_busqueda(observacion)
    nombres = [*repo.nombres_de_empleadas().values(), *(n for e in config.empleadas for n in (e.nombre, *e.nombres_anteriores))]
    if any(normalizar_texto_busqueda(n) == clave for n in nombres):
        return ""
    if config.empleadas:
        try:
            titulo_del_turno(config, config.empleadas[0], "Clienta Prueba", observacion)
        except NoSePuedeAgendar:
            return ""
    return observacion


def _seguido(repo: Repositorio, config: ConfigSistema, g: TurnoGuardado) -> str | None:
    if not g.turno.grupo_id:
        return None
    nombres = {e.id: e.nombre for e in config.empleadas}
    otros = [o for o in repo.turnos_del_grupo(g.turno.grupo_id) if o.turno.id != g.turno.id]
    return " y ".join(f"{nombres.get(o.turno.empleada_id, 'otra empleada')} {texto_hora(o.turno.inicio.time())}–"
                      f"{texto_hora(o.turno.fin.time())}" for o in otros) or None


def turno_para_editar(repo: Repositorio, config: ConfigSistema, turno_id: int, ahora: datetime) -> TurnoParaEditar:
    """Lo que se precarga para cambiar el turno. NoSePuedeAgendar si no se puede (ya empezó, se canceló…)."""
    g = turno_editable(repo, turno_id, ahora)
    del_titulo = _del_titulo(repo, config, g)
    emp = next((e for e in config.empleadas if e.id == g.turno.empleada_id), None)
    minutos = _minutos(g)
    rara = not _duracion_valida(minutos)
    manual = True
    if emp is not None and not rara:
        sugeridos, otros = opciones_de_horario(repo, config, emp.id, g.turno.inicio.date(), minutos, ahora,
                                               excluir=g.turno.id)
        manual = f"{g.turno.inicio:%H:%M}" not in {o["inicio"] for o in (*sugeridos, *otros)}
    return TurnoParaEditar(
        guardado=g, clienta_id=del_titulo.clienta.id if del_titulo.clienta else None,
        clienta_nombre=del_titulo.nombre, observacion=del_titulo.observacion,
        empleada_id=emp.id if emp else None, duracion_min=minutos, manual=manual, duracion_rara=rara,
        seguido=_seguido(repo, config, g), texto_previo=del_titulo.texto_previo,
    )


def editar_turno(
    repo: Repositorio,
    cliente: ClienteCalendar | None,
    config: ConfigSistema,
    *,
    turno_id: int,
    empleada_id: int,
    inicio: datetime,
    duracion_min: int,
    ahora: datetime,
    clienta_id: int | None = None,
    nombre_clienta: str | None = None,
    observacion: str | None = None,
    confirmado: bool = False,
    texto_previo: str | None = None,
) -> TurnoEditado:
    """Cambia el turno: en el Calendar (título, color, día y horario) y en la base.

    Avisos para confirmar: AvisosAlAgendar. Si no se puede: NoSePuedeAgendar, sin cambiar nada.
    """
    g = turno_editable(repo, turno_id, ahora)
    t = g.turno
    if duracion_min != _minutos(g) and not _duracion_valida(duracion_min):
        raise NoSePuedeAgendar("Elegí una duración de 15 min a 2 h.")
    emp = _empleada(config, empleada_id)
    para = para_quien(repo, clienta_id, nombre_clienta, texto_previo)
    servicio = limpiar_observacion(observacion)
    fin = inicio + timedelta(minutes=duracion_min)
    cambio_lugar = (inicio, fin, emp.id) != (t.inicio, t.fin, t.empleada_id)
    # Uno que ya empezó puede quedar a la misma hora de inicio (cambiarle la duración o la empleada); moverlo, solo
    # a un horario que no haya pasado.
    if cambio_lugar and inicio != t.inicio and inicio < ahora - timedelta(minutes=5):
        raise NoSePuedeAgendar("Ese horario ya pasó.")
    if fin <= ahora and t.inicio < ahora:
        raise NoSePuedeAgendar("Así terminaría antes de ahora: elegí una duración más larga.")

    antes = _del_titulo(repo, config, g)
    if t.clienta_id is not None:
        misma_persona = para.clienta_id == t.clienta_id
    else:  # sin cargar: es la misma si el nombre no cambió (con o sin la observación pegada)
        misma_persona = para.clienta is None and normalizar_texto_busqueda(para.nombre) in {
            normalizar_texto_busqueda(antes.nombre), normalizar_texto_busqueda(antes.nombre_original)}
    # Sin cargar, el teléfono que traía el título queda (aunque no se haya podido leer), para cargárselo después.
    nombre_en_titulo = para.nombre
    if para.clienta is None and misma_persona and (antes.telefono or antes.numero):
        nombre_en_titulo = f"{para.nombre} {formatear_telefono_visual(antes.telefono) if antes.telefono else antes.numero}"
    titulo = titulo_del_turno(config, emp, nombre_en_titulo, servicio)
    cambio_clienta = not misma_persona
    color = emp.id != t.empleada_id or t.empleada_conflicto_id is not None or not g.color
    if not (cambio_lugar or cambio_clienta or color or titulo != g.titulo or (servicio or None) != (t.servicio or None)):
        return TurnoEditado(g, g, para.nombre, False, sin_cambios=True)

    if cambio_lugar or cambio_clienta:
        avisos = revisar_turno(repo, config, clienta_id=para.clienta_id, empleada_id=emp.id, inicio=inicio, fin=fin,
                               excluir=t.id, solo_clienta=not cambio_lugar)
        if avisos and not confirmado:
            raise AvisosAlAgendar(avisos)
    if cliente is None:
        raise NoSePuedeAgendar("No hay conexión con Google Calendar configurada.")

    with _Google("el turno no se cambió"):
        try:
            actual = cliente.obtener_evento(t.evento_google_id or "")
        except EventoNoEncontradoError as exc:
            raise NoSePuedeAgendar("Ese turno ya no está en el Calendar.") from exc
        if (actual.titulo, actual.inicio, actual.fin) != (g.titulo, t.inicio, t.fin):
            raise NoSePuedeAgendar(_CAMBIO_EN_EL_CALENDAR)
        cambios: dict = {}
        if titulo != actual.titulo:
            cambios["titulo"] = titulo
        if (inicio, fin) != (actual.inicio, actual.fin):
            cambios.update(inicio=inicio, fin=fin)
        if color:
            cambios["color_id"] = emp.color_id
        propia = str(para.clienta_id or "")
        if actual.propiedades.get(PROP_ORIGEN) == ORIGEN_SISTEMA and actual.propiedades.get(PROP_CLIENTA, "") != propia:
            # Si alguna vez se vuelve a registrar el evento, que no quede a nombre de la clienta de antes.
            cambios["propiedades"] = {**actual.propiedades, PROP_CLIENTA: propia}
        nuevo = actual
        if cambios:
            try:
                nuevo = cliente.actualizar_evento(actual.id, etag_esperado=actual.etag, **cambios)
            except EventoCambiadoError as exc:
                raise NoSePuedeAgendar(_CAMBIO_EN_EL_CALENDAR) from exc

    guardado = repo.actualizar_turno(
        replace(t, inicio=nuevo.inicio, fin=nuevo.fin, empleada_id=emp.id, empleada_conflicto_id=None,
                clienta_id=para.clienta_id, servicio=servicio),
        nuevo.titulo, nuevo.color, ORIGEN_SISTEMA,
    )
    for p in repo.verificaciones_de_turno(t.id):
        if p.motivo in MOTIVOS_DE_CLIENTA:
            cerrar = para.clienta is not None or nuevo.titulo != g.titulo  # si sigue sin cargar, vuelve con el título nuevo
        elif p.motivo in _DEL_LUGAR:
            cerrar = cambio_lugar or (cambio_clienta and p.motivo == MotivoVerificacion.TURNOS_SUPERPUESTOS)
        else:
            cerrar = True  # la empleada, el color y el título quedaron claros
        if cerrar:
            repo.cambiar_estado_verificacion(p.id, EstadoVerificacion.RESUELTA)
    if t.grupo_id:  # Dos juntos: al cambiar uno, ya se revisó el par
        for otro in repo.turnos_del_grupo(t.grupo_id):
            for p in repo.verificaciones_de_turno(otro.turno.id):
                if p.motivo == MotivoVerificacion.CAMBIO_TURNO_SEGUIDO:
                    repo.cambiar_estado_verificacion(p.id, EstadoVerificacion.RESUELTA)
    # Elegida de la lista para un turno sin cargar: si no tiene teléfono, se le guarda el del título (RF15).
    telefono_guardado = (para.clienta is not None and t.clienta_id is None
                         and _completar_telefono(repo, para.clienta, antes.telefono))
    repo.commit()
    if para.clienta is None:
        _pedir_que_se_cargue(repo, config, guardado, ahora)
    if cambio_lugar and t.empleada_id is not None and t.inicio < ahora:
        repo.registrar_liberado(t.empleada_id, t.inicio, t.fin)  # lo movieron sobre la hora: ese rato queda libre
        repo.commit()
    pedir_sincronizacion(repo, ahora)  # acomoda los LIBRE del día de antes y del nuevo (RF9)
    return TurnoEditado(g, repo.obtener_turno(t.id), para.nombre, cambio_lugar,
                        falta_cargar=para.clienta is None, telefono_guardado=telefono_guardado,
                        seguido=_seguido(repo, config, g) if cambio_lugar else None)


def _pedir_que_se_cargue(repo: Repositorio, config: ConfigSistema, g: TurnoGuardado, ahora: datetime) -> None:
    """La clienta no está en la lista: queda en Verificación para cargarla (hace falta para el recordatorio)."""
    interp = interpretar_evento_calendar(g.titulo, g.color, config.empleadas, repo.clientas())
    ya = {v.motivo for v in repo.verificaciones_de_turno(g.turno.id)}
    sugerida = interp.clientas_sugeridas[0].id if interp.clientas_sugeridas else None
    for motivo in interp.motivos_verificacion:
        if motivo in MOTIVOS_DE_CLIENTA and motivo not in ya:
            repo.crear_verificacion(motivo, ahora, turno_ids=[g.turno.id], titulo_original=g.titulo,
                                    clienta_sugerida_id=sugerida)
    repo.commit()
