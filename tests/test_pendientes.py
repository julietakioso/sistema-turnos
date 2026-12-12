"""Verificación: los pendientes de los turnos (empleada, bloqueos, bajas, encimados, seguidos, título)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from turnos.agendar import AvisosAlAgendar, NoSePuedeAgendar, agendar_turno, agendar_turnos_seguidos
from turnos.base_datos import conectar
from turnos.calendario_google import ClienteCalendar
from turnos.clientas import guardar_clienta
from turnos.config import cargar_config_desde_dict
from turnos.editar import editar_turno
from turnos.modelos import EstadoTurno, MotivoVerificacion
from turnos.pendientes import cancelar, dejar_asi, elegir_empleada, opciones_del_pendiente
from turnos.repositorio import Repositorio
from turnos.sincronizacion import Sincronizador
from turnos.verificacion import bloqueo_del_pendiente, pasar_a_bloqueo

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
AHORA = datetime(2026, 12, 1, 15, 30, tzinfo=TZ)  # martes
MIE = date(2026, 12, 2)
LARA, NATI, SOFI = "4", "2", "9"
M = MotivoVerificacion


def h(hhmm: str, dia: date = MIE) -> datetime:
    return datetime.combine(dia, time.fromisoformat(hhmm), tzinfo=TZ)


def _config(con_sofi: bool = False):
    empleadas: list[dict[str, Any]] = [
        {"id": 1, "nombre": "Lara", "color_id": LARA, "bloque_habitual_min": 60,
         "horarios_por_dia": {"miercoles": {"inicio": "15:00", "fin": "19:30"}}},
        {"id": 2, "nombre": "Nati", "color_id": NATI, "bloque_habitual_min": 60,
         "horarios_por_dia": {"miercoles": {"inicio": "14:00", "fin": "19:00"}}},
    ]
    if con_sofi:
        empleadas.append({"id": 3, "nombre": "Sofi", "color_id": SOFI, "bloque_habitual_min": 60,
                          "horarios_por_dia": {"miercoles": {"inicio": "14:00", "fin": "19:00"}}})
    return cargar_config_desde_dict({
        "zona_horaria": "America/Argentina/Buenos_Aires", "fecha_implementacion": "2026-12-01",
        "modo_solo_lectura": False, "calendario_id": "cal-prueba", "password_local": "x",
        "semanas_de_libre": 1, "empleadas": empleadas,
    })


CONFIG = _config()


class Entorno:
    def __init__(self, conexion, servicio) -> None:  # noqa: ANN001
        self.repo = Repositorio(conexion, TZ)
        self.repo.sincronizar_empleadas(CONFIG.empleadas)
        self.servicio = servicio
        self.cliente = ClienteCalendar(servicio, "cal-prueba", TZ, solo_lectura=False)
        self.ana = guardar_clienta(conexion, nombre="Ana", apellido="Ruiz", telefono=None)
        self.bea = guardar_clienta(conexion, nombre="Bea", apellido="Sosa", telefono=None)

    def a_mano(self, titulo: str, ini: datetime, fin: datetime, color: str | None = LARA) -> str:
        campos: dict[str, Any] = {"summary": titulo, "start": {"dateTime": ini.isoformat()},
                                  "end": {"dateTime": fin.isoformat()}}
        if color:
            campos["colorId"] = color
        return self.servicio.agregar_evento(**campos)["id"]

    def sync(self, ahora: datetime = AHORA, config=CONFIG):  # noqa: ANN001, ANN201
        return Sincronizador(self.repo, self.cliente, config).sincronizar(ahora)

    def pendiente(self, motivo: MotivoVerificacion):  # noqa: ANN201
        [v] = self.repo.verificaciones(motivo=motivo)
        return v

    def opciones(self, v, ahora: datetime = AHORA):  # noqa: ANN001, ANN201
        return opciones_del_pendiente(self.repo, CONFIG, v, ahora)

    def elegir(self, v, empleada_id: int, **kw: Any):  # noqa: ANN001, ANN201
        return elegir_empleada(self.repo, self.cliente, CONFIG, verificacion_id=v.id, empleada_id=empleada_id,
                               ahora=kw.pop("ahora", AHORA), **kw)

    def evento(self, evento_id: str) -> dict:
        return self.servicio.eventos[evento_id]


@pytest.fixture
def e(tmp_path, servicio_falso):
    conexion = conectar(tmp_path / "turnos.db")
    yield Entorno(conexion, servicio_falso)
    conexion.close()


def test_color_y_nombre_que_no_coinciden_se_elige_de_quien_es(e):
    evento = e.a_mano("Ana Ruiz - Nati", h("16:00"), h("17:00"), color=LARA)
    e.sync()
    v = e.pendiente(M.CONFLICTO_EMPLEADA)
    o = e.opciones(v)
    assert [x.nombre for x in o.elegir] == ["Lara", "Nati"] and o.nota == "No queda claro si es de Lara o de Nati."
    assert not (o.pasar or o.dejar_asi or o.cancelar)

    r = e.elegir(v, 2)
    assert (e.evento(evento)["summary"], e.evento(evento)["colorId"]) == ("Ana Ruiz - Nati", NATI)
    assert (r.despues.turno.empleada_id, r.despues.turno.empleada_conflicto_id) == (2, None)
    assert e.repo.verificaciones() == []
    assert e.sync(AHORA + timedelta(seconds=15)).verificaciones_nuevas == 0


def test_sin_color_se_elige_y_si_no_trabaja_a_esa_hora_avisa(e):
    evento = e.a_mano("Bea Sosa", h("10:00"), h("11:00"), color=None)
    e.sync()
    v = e.pendiente(M.SIN_COLOR)
    assert [x.nombre for x in e.opciones(v).elegir] == ["Lara", "Nati"]
    with pytest.raises(AvisosAlAgendar) as avisos:
        e.elegir(v, 2)
    assert avisos.value.avisos == ["Nati no trabaja a esa hora: el miércoles está de 14:00 a 19:00."]
    assert e.evento(evento)["summary"] == "Bea Sosa" and e.repo.verificaciones()  # sin confirmar no cambia nada
    e.elegir(v, 2, confirmado=True)
    assert e.evento(evento)["summary"] == "Bea Sosa - Nati" and e.repo.verificaciones() == []


def test_bajo_un_bloqueo_se_pasa_a_otra_que_este_libre(e):
    g = agendar_turno(e.repo, e.cliente, CONFIG, clienta_id=e.ana.id, empleada_id=1, inicio=h("16:00"),
                      duracion_min=60, ahora=AHORA)
    e.a_mano("NO DISPONIBLE - médico - Lara", h("15:30"), h("17:30"))
    e.sync()
    v = e.pendiente(M.CONFLICTO_BLOQUEO)
    o = e.opciones(v)
    assert o.nota == "Queda debajo del bloqueo «NO DISPONIBLE - médico - Lara»."
    assert [x.nombre for x in o.pasar] == ["Nati"] and o.dejar_asi and o.cancelar and not o.elegir

    e.elegir(v, 2)
    evento = e.evento(g.turno.evento_google_id)
    assert (evento["summary"], evento["colorId"]) == ("Ana Ruiz - Nati", NATI)
    assert e.repo.verificaciones() == []
    assert e.sync(AHORA + timedelta(seconds=15)).verificaciones_nuevas == 0  # ya no queda debajo


def test_bajo_un_bloqueo_se_puede_dejar_asi_y_no_vuelve(e):
    agendar_turno(e.repo, e.cliente, CONFIG, clienta_id=e.ana.id, empleada_id=1, inicio=h("16:00"), duracion_min=60,
                  ahora=AHORA)
    e.a_mano("NO DISPONIBLE - Lara", h("15:30"), h("17:30"))
    e.sync()
    dejar_asi(e.repo, verificacion_id=e.pendiente(M.CONFLICTO_BLOQUEO).id)
    assert e.repo.verificaciones() == []
    e.a_mano("Bea Sosa - Nati", h("17:00"), h("18:00"), color=NATI)  # otro cambio ese día: se revisa el día
    assert e.sync(AHORA + timedelta(seconds=15)).verificaciones_nuevas == 0


def test_bajo_un_bloqueo_se_puede_cancelar(e):
    g = agendar_turno(e.repo, e.cliente, CONFIG, clienta_id=e.ana.id, empleada_id=1, inicio=h("16:00"),
                      duracion_min=60, ahora=AHORA)
    e.a_mano("CERRADO - inventario", h("15:00"), h("19:00"))
    e.sync()
    v = e.pendiente(M.CONFLICTO_BLOQUEO)
    assert e.opciones(v).pasar == ()  # con el local cerrado nadie está libre
    with pytest.raises(NoSePuedeAgendar, match="no es de este pendiente"):
        cancelar(e.repo, e.cliente, verificacion_id=v.id, turno_id=999, ahora=AHORA)
    cancelar(e.repo, e.cliente, verificacion_id=v.id, turno_id=g.turno.id, ahora=AHORA)
    assert e.servicio.eventos[g.turno.evento_google_id]["status"] == "cancelled"
    assert e.repo.obtener_turno(g.turno.id).turno.estado == EstadoTurno.CANCELADO and e.repo.verificaciones() == []


def test_turno_de_una_empleada_que_se_borro_pasa_a_otra(e):
    con_sofi = _config(con_sofi=True)
    e.repo.sincronizar_empleadas(con_sofi.empleadas)
    evento = e.a_mano("Ana Ruiz - Sofi", h("16:00"), h("17:00"), color=SOFI)
    e.sync(config=con_sofi)
    e.sync(AHORA + timedelta(seconds=15))  # Sofi ya no está en Nosotras
    v = e.pendiente(M.EMPLEADA_DE_BAJA)
    o = e.opciones(v)
    assert o.nota == "Sofi ya no está en Nosotras." and [x.nombre for x in o.pasar] == ["Lara", "Nati"]
    e.elegir(v, 1)
    assert e.evento(evento)["summary"] == "Ana Ruiz - Lara"  # sin «Sofi» como observación
    assert e.repo.verificaciones() == []


def test_turnos_encimados_dejar_asi_o_cancelar_uno(e):
    e.a_mano("Ana Ruiz - Lara", h("16:00"), h("17:00"))
    bea = e.a_mano("Bea Sosa - Lara", h("16:30"), h("17:30"))
    e.sync()
    v = e.pendiente(M.TURNOS_SUPERPUESTOS)
    o = e.opciones(v)
    assert [g.titulo for g in o.turnos] == ["Ana Ruiz - Lara", "Bea Sosa - Lara"]
    assert o.nota == "Se pisan 30 min, de 16:30 a 17:00." and o.dejar_asi and o.cancelar and not o.pasar
    turno_bea = e.repo.turnos_con_evento()[bea].turno.id
    cancelar(e.repo, e.cliente, verificacion_id=v.id, turno_id=turno_bea, ahora=AHORA)
    assert e.servicio.eventos[bea]["status"] == "cancelled" and e.repo.verificaciones() == []


def test_turno_seguido_cambiado_muestra_los_dos_y_cambiar_el_otro_lo_cierra(e):
    primero, segundo = agendar_turnos_seguidos(e.repo, e.cliente, CONFIG, clienta_id=e.ana.id, empleada_a=1,
                                               duracion_a=60, empleada_b=2, duracion_b=60, inicio_a=h("15:00"),
                                               ahora=AHORA)
    ev = e.servicio.eventos[primero.turno.evento_google_id]  # alguien corrió el 1° en el Calendar
    ev["start"], ev["end"] = {"dateTime": h("15:30").isoformat()}, {"dateTime": h("16:30").isoformat()}
    e.sync()
    v = e.pendiente(M.CAMBIO_TURNO_SEGUIDO)
    o = e.opciones(v)
    assert [g.turno.id for g in o.turnos] == [primero.turno.id, segundo.turno.id]
    assert o.dejar_asi and not o.cancelar
    # Se corre el 2° para que siga pegado: el par ya está revisado.
    editar_turno(e.repo, e.cliente, CONFIG, turno_id=segundo.turno.id, empleada_id=2, inicio=h("16:30"),
                 duracion_min=60, ahora=AHORA, clienta_id=e.ana.id)
    assert e.repo.verificaciones() == []


def test_un_titulo_que_no_se_entiende_se_puede_pasar_a_bloqueo(e):
    evento = e.a_mano("Lara - médico", h("16:00"), h("17:00"))
    e.sync()
    v = e.pendiente(M.TITULO_INVALIDO)
    assert e.opciones(v).nota.startswith("No se entiende el título")
    propuesto = bloqueo_del_pendiente(e.repo, CONFIG, v)
    assert propuesto is not None and propuesto.empleada_id == 1
    pasar_a_bloqueo(e.repo, e.cliente, CONFIG, verificacion_id=v.id, empleada="1", todo_el_dia=False, fecha=MIE,
                    fecha_hasta=None, desde=time(16), hasta=time(17), motivo="médico", ahora=AHORA)
    assert e.servicio.eventos[evento]["status"] == "cancelled"
    assert "NO DISPONIBLE - Médico - Lara" in [x["summary"] for x in e.servicio.eventos_activos()]
    assert e.repo.verificaciones() == []


def test_lo_que_ya_empezo_no_se_cambia_ni_se_cancela(e):
    e.a_mano("Ana Ruiz - Nati", h("16:00"), h("17:00"), color=LARA)
    e.sync()
    v = e.pendiente(M.CONFLICTO_EMPLEADA)
    o = e.opciones(v, ahora=h("16:10"))
    assert o.empezado and not (o.elegir or o.cancelar)
    with pytest.raises(NoSePuedeAgendar, match="ya empezó"):
        e.elegir(v, 2, ahora=h("16:10"))


def test_elegir_la_empleada_conserva_el_texto_de_quien_lo_pidio(e):
    """Turno que pidió Ana para su hija («viole Ana Ruiz»): resolver de quién es no le saca «viole» al título."""
    g = agendar_turno(e.repo, e.cliente, CONFIG, clienta_id=e.ana.id, empleada_id=1, inicio=h("16:00"),
                      duracion_min=60, ahora=AHORA, texto_previo="viole")
    e.sync()
    evento = e.evento(g.turno.evento_google_id)
    evento["colorId"] = NATI  # alguien le cambió el color en el Calendar: ¿es de Lara o de Nati?
    e.servicio._sellar(evento)
    e.sync(AHORA + timedelta(seconds=15))
    assert [v.motivo for v in e.repo.verificaciones()] == [M.CONFLICTO_EMPLEADA]  # no pregunta por la clienta
    e.elegir(e.pendiente(M.CONFLICTO_EMPLEADA), 2, confirmado=True)
    assert e.evento(g.turno.evento_google_id)["summary"] == "viole Ana Ruiz - Nati"
    assert e.repo.obtener_turno(g.turno.id).turno.clienta_id == e.ana.id
