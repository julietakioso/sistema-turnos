"""Panel de Verificación: agregar la clienta, elegir otra o ignorar el evento (RF16)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from turnos.base_datos import conectar
from turnos.calendario_google import ClienteCalendar
from turnos.clientas import DatosClientaInvalidosError, guardar_clienta, obtener_clienta
from turnos.config import cargar_config_desde_dict
from turnos.modelos import EstadoTurno, EstadoVerificacion, MotivoVerificacion
from turnos.pase import TABLAS_A_REINICIAR
from turnos.proceso_sync import CLAVE_PEDIDO
from turnos.repositorio import Repositorio
from turnos.sincronizacion import Sincronizador
from turnos.verificacion import (
    NoSePuedeResolver,
    agregar_clienta,
    clienta_del_pendiente,
    dejar_asi,
    ignorar_turno,
    vincular_clienta,
)

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
AHORA = datetime(2026, 12, 1, 15, 30, tzinfo=TZ)  # martes
MIE = date(2026, 12, 2)
LARA, NATI = "4", "2"


def h(hhmm: str, dia: date = MIE) -> datetime:
    return datetime.combine(dia, time.fromisoformat(hhmm), tzinfo=TZ)


CONFIG = cargar_config_desde_dict({
    "zona_horaria": "America/Argentina/Buenos_Aires",
    "fecha_implementacion": "2026-12-01",
    "modo_solo_lectura": False,
    "calendario_id": "cal-prueba",
    "password_local": "x",
    "semanas_de_libre": 1,
    "empleadas": [
        {"id": 1, "nombre": "Lara", "color_id": LARA, "bloque_habitual_min": 90,
         "horarios_por_dia": {"martes": {"inicio": "15:00", "fin": "19:30"},
                              "miercoles": {"inicio": "15:00", "fin": "19:30"}}},
        {"id": 2, "nombre": "Nati", "color_id": NATI, "bloque_habitual_min": 60,
         "horarios_por_dia": {"miercoles": {"inicio": "14:00", "fin": "19:00"}}},
    ],
})


class Entorno:
    def __init__(self, conexion, servicio) -> None:  # noqa: ANN001
        self.repo = Repositorio(conexion, TZ)
        self.servicio = servicio
        self.cliente = ClienteCalendar(servicio, "cal-prueba", TZ, solo_lectura=False)

    def evento(self, titulo: str, ini: datetime, fin: datetime, color: str | None = LARA) -> str:
        campos: dict[str, Any] = {"summary": titulo, "start": {"dateTime": ini.isoformat()},
                                  "end": {"dateTime": fin.isoformat()}}
        if color:
            campos["colorId"] = color
        return self.servicio.agregar_evento(**campos)["id"]

    def sync(self, ahora: datetime = AHORA):  # noqa: ANN201
        return Sincronizador(self.repo, self.cliente, CONFIG).sincronizar(ahora)

    def pendiente(self, motivo: MotivoVerificacion | None = MotivoVerificacion.NOMBRE_DESCONOCIDO):  # noqa: ANN201
        [v] = self.repo.verificaciones(motivo=motivo) if motivo else self.repo.verificaciones()
        return v

    def titulo(self, evento_id: str) -> str:
        return self.servicio.eventos[evento_id]["summary"]

    def vincular(self, v, clienta_id: int, ahora: datetime = AHORA):  # noqa: ANN001, ANN201
        return vincular_clienta(self.repo, self.cliente, CONFIG, verificacion_id=v.id, clienta_id=clienta_id,
                                ahora=ahora)

    def vincular_con(self, v, clienta_id: int, **kw: Any):  # noqa: ANN001, ANN201
        return vincular_clienta(self.repo, self.cliente, CONFIG, verificacion_id=v.id, clienta_id=clienta_id,
                                ahora=AHORA, **kw)

    def agregar(self, v, ahora: datetime = AHORA, **datos: Any):  # noqa: ANN001, ANN201
        return agregar_clienta(self.repo, self.cliente, CONFIG, verificacion_id=v.id, ahora=ahora,
                               **{"telefono": "", **datos})


@pytest.fixture
def e(tmp_path, servicio_falso):
    conexion = conectar(tmp_path / "turnos.db")
    yield Entorno(conexion, servicio_falso)
    conexion.close()


def test_agregar_clienta_corrige_el_nombre_en_el_calendar(e):
    evento = e.evento("jorgelina ioso 11 2233 4455 - Lara", h("15:00"), h("16:30"))
    e.sync()
    v = e.pendiente()
    datos = clienta_del_pendiente(e.repo, CONFIG, v)
    assert (datos.nombre, datos.apellido, datos.telefono) == ("Jorgelina", "Ioso", "11 2233-4455")

    r = e.agregar(v, nombre="Jorgelina", apellido="Kioso", telefono=datos.telefono)
    assert r.clienta.nombre_completo == "Jorgelina Kioso" and r.clienta.telefono == "5491122334455"
    assert e.titulo(evento) == "Jorgelina Kioso - Lara" and r.titulo_cambiado
    assert r.turno.turno.clienta_id == r.clienta.id and r.turno.titulo == "Jorgelina Kioso - Lara"
    assert e.repo.verificaciones() == []
    assert e.repo.leer_estado(CLAVE_PEDIDO)  # pide sincronizar enseguida
    # La sincronización siguiente lo deja como está: no vuelve el pendiente ni se desvincula.
    otra = e.sync(AHORA + timedelta(seconds=15))
    assert otra.verificaciones_nuevas == 0
    assert e.repo.obtener_turno(r.turno.turno.id).turno.clienta_id == r.clienta.id


def test_agregar_clienta_sin_apellido(e):
    evento = e.evento("bea 1122334455 - Lara", h("15:00"), h("16:30"))
    e.sync()
    v = e.pendiente()
    datos = clienta_del_pendiente(e.repo, CONFIG, v)
    assert (datos.nombre, datos.apellido) == ("Bea", "")
    r = e.agregar(v, nombre="Bea", apellido="", telefono="11 2233-4455", observacion="manos")
    assert r.clienta.nombre_completo == "Bea" and r.clienta.telefono == "5491122334455"
    assert e.titulo(evento) == "Bea - manos - Lara" and e.repo.verificaciones() == []
    assert e.sync(AHORA + timedelta(seconds=15)).verificaciones_nuevas == 0  # la sincronización la reconoce


def test_si_borra_el_telefono_del_formulario_no_se_toma_del_titulo(e):
    e.evento("Bea Sosa 11 2233 4455 - Lara", h("15:00"), h("16:30"))
    e.sync()
    r = e.agregar(e.pendiente(), nombre="Bea", apellido="Sosa", telefono="")
    assert r.clienta.telefono is None and not r.telefono_guardado


def test_elegir_una_clienta_de_la_lista(e):
    ana = guardar_clienta(e.repo.conexion, nombre="Ana", apellido="Ruiz", telefono=None)
    evento = e.evento("Ana R 11 2233 4455 - Lara", h("15:00"), h("16:30"))
    e.sync()
    v = e.pendiente()
    assert [c.id for c in clienta_del_pendiente(e.repo, CONFIG, v).sugeridas] == [ana.id]

    r = e.vincular(v, ana.id)
    assert e.titulo(evento) == "Ana Ruiz - Lara"
    assert r.telefono_guardado and obtener_clienta(e.repo.conexion, ana.id).telefono == "5491122334455"
    assert e.repo.verificaciones() == []
    assert e.sync(AHORA + timedelta(seconds=15)).verificaciones_nuevas == 0


def test_con_servicio_lo_conserva_y_no_pisa_otro_telefono(e):
    ana = guardar_clienta(e.repo.conexion, nombre="Ana", apellido="Ruiz", telefono="1162345678")
    evento = e.evento("Anita - Uñas - Lara", h("15:00"), h("16:30"))
    e.sync()
    r = e.vincular(e.pendiente(), ana.id)
    assert e.titulo(evento) == "Ana Ruiz - Uñas - Lara" and not r.telefono_guardado
    assert obtener_clienta(e.repo.conexion, ana.id).telefono == "5491162345678"


def test_turno_que_ya_empezo_no_se_toca_en_el_calendar(e):
    evento = e.evento("Bea Sosa - Lara", h("15:00", MIE), h("16:30", MIE))
    e.sync()
    v = e.pendiente()
    r = e.agregar(v, ahora=h("15:10", MIE), nombre="Beatriz", apellido="Sosa")
    assert e.titulo(evento) == "Bea Sosa - Lara" and not r.titulo_cambiado
    assert r.turno.turno.clienta_id == r.clienta.id and e.repo.verificaciones() == []


def test_si_cambio_en_el_calendar_no_toca_nada(e):
    evento = e.evento("Bea Sosa - Lara", h("15:00"), h("16:30"))
    e.sync()
    v = e.pendiente()
    e.servicio.eventos[evento]["summary"] = "Bea Sosa - Uñas - Lara"
    e.servicio._sellar(e.servicio.eventos[evento])
    ana = guardar_clienta(e.repo.conexion, nombre="Ana", apellido="Ruiz", telefono=None)
    with pytest.raises(NoSePuedeResolver, match="cambió en el Calendar"):
        e.vincular(v, ana.id)
    assert e.titulo(evento) == "Bea Sosa - Uñas - Lara"
    assert e.repo.obtener_turno(v.turno_ids[0]).turno.clienta_id is None and e.repo.verificaciones() == [v]


def test_datos_invalidos_no_crean_nada(e):
    guardar_clienta(e.repo.conexion, nombre="Ana", apellido="Ruiz", telefono="1122334455")
    e.evento("Bea Sosa - Lara", h("15:00"), h("16:30"))
    e.sync()
    v = e.pendiente()
    with pytest.raises(DatosClientaInvalidosError) as exc:
        e.agregar(v, nombre="", apellido="Sosa", telefono="11 2233-4455")
    assert set(exc.value.errores) == {"nombre", "telefono"}
    assert exc.value.clienta_con_mismo_telefono.nombre_completo == "Ana Ruiz"
    assert len(e.repo.clientas()) == 1 and e.repo.verificaciones() == [v]


def test_sin_conexion_la_clienta_queda_y_el_pendiente_sigue(e):
    e.evento("Bea Sosa - Lara", h("15:00"), h("16:30"))
    e.sync()
    v = e.pendiente()
    with pytest.raises(NoSePuedeResolver, match="Se agregó a Beatriz Sosa"):
        agregar_clienta(e.repo, None, CONFIG, verificacion_id=v.id, nombre="Beatriz", apellido="Sosa",
                        telefono="", ahora=AHORA)
    assert [c.nombre_completo for c in e.repo.clientas()] == ["Beatriz Sosa"] and e.repo.verificaciones() == [v]


def test_nombre_compuesto_propone_la_division(e):
    e.evento("María José Pérez - Lara", h("15:00"), h("16:30"))
    e.sync()
    v = e.pendiente(MotivoVerificacion.NOMBRE_COMPUESTO)
    datos = clienta_del_pendiente(e.repo, CONFIG, v)
    assert (datos.nombre, datos.apellido) == ("María", "José Pérez")
    r = e.agregar(v, nombre="María José", apellido="Pérez")
    assert r.clienta.nombre == "María José" and e.repo.verificaciones() == []


def test_si_la_empleada_no_esta_clara_no_cambia_el_titulo(e):
    evento = e.evento("Bea Sosa - Nati", h("15:00"), h("16:30"), color=LARA)  # color de Lara, nombre de Nati
    e.sync()
    v = e.pendiente()
    r = e.agregar(v, nombre="Beatriz", apellido="Sosa")
    assert e.titulo(evento) == "Bea Sosa - Nati" and not r.titulo_cambiado
    assert [p.motivo for p in e.repo.verificaciones()] == [MotivoVerificacion.CONFLICTO_EMPLEADA]


def test_ignorar_libera_el_horario(e):
    e.evento("Comprar esmaltes - Lara", h("15:00"), h("16:30"))
    e.sync()
    v = e.pendiente()
    g = ignorar_turno(e.repo, verificacion_id=v.id, ahora=AHORA)
    assert g.turno.estado == EstadoTurno.IGNORADO
    assert [x.estado for x in e.repo.verificaciones(estados=list(EstadoVerificacion))] == [EstadoVerificacion.IGNORADA]
    e.sync(AHORA + timedelta(seconds=15))
    libres = [(f"{x.bloque.inicio:%H:%M}") for x in e.repo.libres_entre(h("00:00"), h("23:59")) if x.bloque.empleada_id == 1]
    assert "15:00" in libres and e.repo.verificaciones() == []  # ya no ocupa el horario ni vuelve a verificación


def test_un_pendiente_resuelto_no_se_resuelve_dos_veces(e):
    ana = guardar_clienta(e.repo.conexion, nombre="Ana", apellido="Ruiz", telefono=None)
    e.evento("Ana R - Lara", h("15:00"), h("16:30"))
    e.sync()
    v = e.pendiente()
    e.vincular(v, ana.id)
    with pytest.raises(NoSePuedeResolver, match="ya se resolvió"):
        e.vincular(v, ana.id)
    with pytest.raises(NoSePuedeResolver, match="ya se resolvió"):
        ignorar_turno(e.repo, verificacion_id=v.id, ahora=AHORA)


# --- Turnos agendados en la Agenda sin cargar a la clienta (RF1) ---------------------------


def test_agendado_sin_cargar_a_la_clienta_queda_un_pendiente(e):
    from turnos.agendar import agendar_turno
    g = agendar_turno(e.repo, e.cliente, CONFIG, nombre_clienta="micaela paz", empleada_id=1, inicio=h("15:00"),
                      duracion_min=90, ahora=AHORA)
    assert e.titulo(g.turno.evento_google_id) == "Micaela Paz - Lara" and g.turno.clienta_id is None
    e.sync(AHORA + timedelta(seconds=15))  # la sincronización no agrega otro
    [v] = e.repo.verificaciones()
    assert v.motivo == MotivoVerificacion.NOMBRE_DESCONOCIDO and v.turno_ids == (g.turno.id,)
    r = e.agregar(v, nombre="Micaela", apellido="Paz", telefono="11 5566 7788")
    assert r.turno.turno.clienta_id == r.clienta.id and not r.titulo_cambiado and e.repo.verificaciones() == []


def test_dos_juntos_sin_cargar_a_la_clienta_se_resuelve_una_vez_para_los_dos(e):
    from turnos.agendar import agendar_turnos_seguidos
    primero, segundo = agendar_turnos_seguidos(
        e.repo, e.cliente, CONFIG, nombre_clienta="mica", empleada_a=2, duracion_a=60, empleada_b=1, duracion_b=90,
        inicio_a=h("15:00"), ahora=AHORA)
    e.sync(AHORA + timedelta(seconds=15))
    [v] = e.repo.verificaciones()
    assert v.turno_ids == (primero.turno.id,)
    r = e.agregar(v, nombre="Micaela", apellido="Paz")
    assert r.seguidos == 1
    assert e.titulo(primero.turno.evento_google_id) == "Micaela Paz - Nati"
    assert e.titulo(segundo.turno.evento_google_id) == "Micaela Paz - Lara"
    assert {e.repo.obtener_turno(x.turno.id).turno.clienta_id for x in (primero, segundo)} == {r.clienta.id}
    assert e.repo.verificaciones() == []


def test_si_la_sincronizacion_lo_ve_primero_no_pide_revisarlo(e):
    e.servicio.agregar_evento(summary="Mica - Lara", colorId=LARA, start={"dateTime": h("15:00").isoformat()},
                              end={"dateTime": h("16:30").isoformat()},
                              extendedProperties={"private": {"origen": "sistema"}})
    e.sync()
    [g] = e.repo.turnos_con_evento().values()
    assert g.turno.clienta_id is None and e.repo.verificaciones() == []  # el pendiente lo pone quien agenda


# --- Dejar así y pasar a bloqueo -----------------------------------------------------------


def test_dejar_asi_una_clienta_que_no_se_carga(e):
    e.evento("Señora de la calle - Lara", h("15:00"), h("16:30"))
    e.sync()
    from turnos.verificacion import dejar_asi
    g = dejar_asi(e.repo, verificacion_id=e.pendiente(None).id, ahora=AHORA)  # «nombre compuesto»
    assert g.turno.estado == EstadoTurno.ACTIVO and e.repo.verificaciones() == []
    e.sync(AHORA + timedelta(seconds=15))
    assert e.repo.verificaciones() == [] and len(e.repo.turnos_entre(h("00:00"), h("23:59"))) == 1  # sigue ocupando


def _bloqueo(e, v, **datos):
    from turnos.verificacion import pasar_a_bloqueo
    campos = {"empleada": "1", "todo_el_dia": False, "fecha": MIE, "fecha_hasta": None, "desde": time(15),
              "hasta": time(16, 30), "motivo": "Tengo médico", **datos}
    return pasar_a_bloqueo(e.repo, e.cliente, CONFIG, verificacion_id=v.id, ahora=AHORA, **campos)


def test_pasar_a_bloqueo_con_otro_horario(e):
    from turnos.verificacion import bloqueo_del_pendiente
    original = e.evento("tengo médico - Lara", h("15:00"), h("16:30"))
    e.sync()
    v = e.pendiente()
    propuesto = bloqueo_del_pendiente(e.repo, CONFIG, v)
    assert (propuesto.empleada_id, propuesto.fecha, propuesto.desde, propuesto.motivo) == (1, MIE, time(15), "Tengo médico")
    r = _bloqueo(e, v, hasta=time(18))
    assert r.titulo == "NO DISPONIBLE - Tengo médico - Lara" and r.descripcion == "Lara, mié 2/12 de 15:00 a 18:00"
    assert e.servicio.eventos[original]["status"] == "cancelled"
    assert e.repo.verificaciones() == [] and e.repo.turnos_entre(h("00:00"), h("23:59")) == []
    e.sync(AHORA + timedelta(seconds=15))  # la sincronización lo registra como bloqueo y saca los LIBRE
    [b] = e.repo.bloqueos_entre(h("00:00"), h("23:59"))
    assert (b.bloqueo.empleada_id, b.bloqueo.inicio, b.bloqueo.fin) == (1, h("15:00"), h("18:00"))
    libres = [x.bloque.inicio for x in e.repo.libres_entre(h("00:00"), h("23:59")) if x.bloque.empleada_id == 1]
    assert libres == [h("18:00")]
    assert e.repo.verificaciones() == []


def test_bloqueo_de_todo_el_dia_y_turnos_que_quedan_abajo(e):
    e.evento("Ana Ruiz - Lara", h("17:00"), h("18:00"))
    guardar_clienta(e.repo.conexion, nombre="Ana", apellido="Ruiz", telefono=None)
    e.evento("no estoy - Lara", h("15:00"), h("16:00"))
    e.sync()
    r = _bloqueo(e, e.pendiente(), todo_el_dia=True, fecha_hasta=MIE + timedelta(days=1), motivo="")
    assert r.titulo == "NO DISPONIBLE - Lara" and r.descripcion == "Lara, del mié 2/12 al jue 3/12"
    assert r.turnos_debajo == 1  # el de Ana no se borra
    [nuevo] = [x for x in e.servicio.eventos_activos() if x["summary"] == "NO DISPONIBLE - Lara"]
    assert nuevo["start"] == {"date": "2026-12-02"} and nuevo["end"] == {"date": "2026-12-04"}
    e.sync(AHORA + timedelta(seconds=15))
    assert [v.motivo for v in e.repo.verificaciones()] == [MotivoVerificacion.CONFLICTO_BLOQUEO]


def test_lo_que_ya_empezo_no_se_pasa_a_bloqueo(e):
    # Pasar a bloqueo borra el evento original: si ya empezó, no se hace (lo que pasó no se borra).
    from turnos.verificacion import NoSePuedeResolver, pasar_a_bloqueo
    evento = e.evento("tengo médico - Lara", h("15:00"), h("16:30"))
    e.sync()
    v = e.pendiente()
    with pytest.raises(NoSePuedeResolver, match="lo que ya pasó no se borra del Calendar"):
        pasar_a_bloqueo(e.repo, e.cliente, CONFIG, verificacion_id=v.id, empleada="1", todo_el_dia=False,
                        fecha=MIE + timedelta(days=7), fecha_hasta=None, desde=time(15), hasta=time(16, 30),
                        motivo="Tengo médico", ahora=h("15:10"))
    assert e.servicio.eventos[evento]["status"] == "confirmed" and e.servicio.llamadas_de("events.delete") == []
    assert e.pendiente().id == v.id  # sigue para revisar: se puede dejar así o ignorar


def test_libre_fuera_de_horario_si_esta_libre_o_borrar(e):
    from turnos.verificacion import NoSePuedeResolver, borrar_libre, confirmar_libre
    jue = MIE + timedelta(days=1)  # Lara no trabaja los jueves
    queda = e.evento("Turno libre", h("10:00", jue), h("12:00", jue))
    se_va = e.evento("Turno libre", h("15:00", jue), h("17:00", jue))
    e.sync()
    pendientes = {v.firma.split("|")[1]: v for v in e.repo.verificaciones(motivo=MotivoVerificacion.LIBRE_FUERA_DE_HORARIO)}
    assert set(pendientes) == {queda, se_va}
    g = confirmar_libre(e.repo, verificacion_id=pendientes[queda].id)
    assert g.bloque.evento_google_id == queda and e.servicio.eventos[queda]["status"] == "confirmed"
    borrar_libre(e.repo, e.cliente, verificacion_id=pendientes[se_va].id, ahora=AHORA)
    assert e.servicio.eventos[se_va]["status"] == "cancelled" and se_va not in e.repo.libres_con_evento()
    assert e.repo.verificaciones(motivo=MotivoVerificacion.LIBRE_FUERA_DE_HORARIO) == []
    assert e.sync(AHORA + timedelta(seconds=15)).verificaciones_nuevas == 0  # no vuelve a preguntar
    with pytest.raises(NoSePuedeResolver, match="ya se resolvió"):
        confirmar_libre(e.repo, verificacion_id=pendientes[queda].id)


def test_un_libre_que_ya_empezo_no_se_borra(e):
    from turnos.verificacion import NoSePuedeResolver, borrar_libre
    jue = MIE + timedelta(days=1)
    evento = e.evento("Turno libre", h("10:00", jue), h("12:00", jue))
    e.sync()
    [v] = e.repo.verificaciones(motivo=MotivoVerificacion.LIBRE_FUERA_DE_HORARIO)
    with pytest.raises(NoSePuedeResolver, match="ya empezó"):
        borrar_libre(e.repo, e.cliente, verificacion_id=v.id, ahora=h("10:30", jue))
    assert e.servicio.eventos[evento]["status"] == "confirmed"


def test_bloqueo_de_todo_el_local_y_datos_para_corregir(e):
    from turnos.verificacion import DatosBloqueoInvalidosError
    e.evento("cerramos temprano - Lara", h("17:00"), h("18:00"))
    e.sync()
    v = e.pendiente()
    with pytest.raises(DatosBloqueoInvalidosError) as exc:
        _bloqueo(e, v, desde=time(18), hasta=time(17), motivo="Nati")
    assert set(exc.value.errores) == {"horario", "motivo"}
    with pytest.raises(DatosBloqueoInvalidosError, match="ya pasó"):
        _bloqueo(e, v, fecha=date(2026, 11, 30))
    r = _bloqueo(e, v, empleada="local", desde=time(17), hasta=time(19, 30), motivo="cerramos - temprano")
    assert r.titulo == "CERRADO - Cerramos temprano" and r.descripcion.startswith("Todo el local")
    e.sync(AHORA + timedelta(seconds=15))
    [b] = e.repo.bloqueos_entre(h("00:00"), h("23:59"))
    assert b.bloqueo.empleada_id is None


# --- Observación del turno (lo que va en el título entre la clienta y la empleada) ----------


def test_la_observacion_pegada_al_nombre_se_propone_y_queda_en_el_titulo(e):
    evento = e.evento("Jorgelina Lopez manos", h("15:00"), h("16:30"))
    e.sync()
    v = e.pendiente(MotivoVerificacion.NOMBRE_COMPUESTO)
    datos = clienta_del_pendiente(e.repo, CONFIG, v)
    assert (datos.nombre, datos.apellido, datos.observacion) == ("Jorgelina", "Lopez", "manos")

    r = e.agregar(v, nombre="Jorgelina", apellido="Lopez", observacion="manos")
    assert e.titulo(evento) == "Jorgelina Lopez - manos - Lara"
    assert r.turno.turno.servicio == "manos" and r.turno.turno.clienta_id == r.clienta.id
    assert e.repo.verificaciones() == []
    assert e.sync(AHORA + timedelta(seconds=15)).verificaciones_nuevas == 0


def test_al_elegir_una_de_la_lista_lo_que_sigue_a_su_nombre_es_la_observacion(e):
    jorge = guardar_clienta(e.repo.conexion, nombre="Jorgelina", apellido="López", telefono=None)
    # Por parecido iría primero esta; pero el título empieza justo con el nombre de la otra.
    guardar_clienta(e.repo.conexion, nombre="Jorgelina", apellido="Lopez Manes", telefono=None)
    evento = e.evento("jorgelina lopez manos", h("15:00"), h("16:30"))
    e.sync()
    v = e.pendiente(MotivoVerificacion.NOMBRE_COMPUESTO)
    datos = clienta_del_pendiente(e.repo, CONFIG, v)
    assert datos.sugeridas[0].id == jorge.id and datos.observacion_otra == "manos"
    assert datos.observacion == ""  # todo en minúscula: para una clienta nueva no se sabe qué es el nombre

    e.vincular_con(v, jorge.id, observacion="manos")
    assert e.titulo(evento) == "Jorgelina López - manos - Lara"
    assert e.repo.obtener_turno(v.turno_ids[0]).turno.servicio == "manos"


def test_sin_observacion_se_deja_la_que_tenia(e):
    ana = guardar_clienta(e.repo.conexion, nombre="Ana", apellido="Ruiz", telefono=None)
    evento = e.evento("Ana R - uñas - Lara", h("15:00"), h("16:30"))
    e.sync()
    v = e.pendiente()
    assert clienta_del_pendiente(e.repo, CONFIG, v).observacion == "uñas"
    e.vincular(v, ana.id)  # el botón de la clienta duplicada no manda la observación
    assert e.titulo(evento) == "Ana Ruiz - uñas - Lara"


def test_una_observacion_con_guion_no_crea_a_la_clienta(e):
    e.evento("Bea Sosa - Lara", h("15:00"), h("16:30"))
    e.sync()
    with pytest.raises(DatosClientaInvalidosError) as error:
        e.agregar(e.pendiente(), nombre="Bea", apellido="Sosa", observacion="manos - pies")
    assert "sin guiones" in error.value.errores["observacion"]
    assert e.repo.clientas() == []


def test_sin_observacion_nueva_vale_la_del_titulo_y_no_una_copia_vieja(e):
    bea = guardar_clienta(e.repo.conexion, nombre="Bea", apellido="Sosa", telefono=None)
    evento = e.evento("Bea S - Lara", h("15:00"), h("16:30"))
    e.sync()
    v = e.pendiente()
    e.repo.conexion.execute("UPDATE turnos SET servicio = 'Lara' WHERE id = ?", (v.turno_ids[0],))
    e.repo.commit()
    assert clienta_del_pendiente(e.repo, CONFIG, v).observacion == ""
    e.vincular(v, bea.id)
    assert e.titulo(evento) == "Bea Sosa - Lara"


# --- Teléfono en el título que no está en la ficha de la clienta ---------------------------


def test_clienta_de_la_lista_con_un_telefono_nuevo_va_a_verificacion(e):
    julieta = guardar_clienta(e.repo.conexion, nombre="Julieta", apellido="Martínez", telefono=None)
    evento = e.evento("Julieta Martinez 1144455676", h("15:00"), h("16:30"))
    r = e.sync()
    assert r.verificaciones_nuevas == 1 and e.titulo(evento) == "Julieta Martinez 1144455676"  # no se pierde el número
    v = e.pendiente(MotivoVerificacion.TELEFONO_NUEVO)
    datos = clienta_del_pendiente(e.repo, CONFIG, v)
    assert datos.misma.id == julieta.id and datos.sugeridas[0].id == julieta.id
    assert (datos.nombre, datos.apellido, datos.telefono) == ("Julieta", "Martinez", "11 4445-5676")  # por si es otra

    r = e.vincular_con(v, julieta.id, reemplazar_telefono=True)
    assert r.telefono_guardado and obtener_clienta(e.repo.conexion, julieta.id).telefono == "5491144455676"
    assert e.titulo(evento) == "Julieta Martínez - Lara" and e.repo.verificaciones() == []
    assert e.sync(AHORA + timedelta(seconds=15)).verificaciones_nuevas == 0


def test_es_ella_con_otro_numero_se_lo_cambia(e):
    julieta = guardar_clienta(e.repo.conexion, nombre="Julieta", apellido="Martínez", telefono="1122334455")
    e.evento("Julieta Martinez 1144455676", h("15:00"), h("16:30"))
    e.sync()
    v = e.pendiente(MotivoVerificacion.TELEFONO_NUEVO)
    # Eligiéndola en «Es otra clienta» se queda con el número que tenía; con «Es ella: cambiarle…», el nuevo.
    e.vincular_con(v, julieta.id, reemplazar_telefono=True)
    assert obtener_clienta(e.repo.conexion, julieta.id).telefono == "5491144455676"


def test_si_le_cargan_el_numero_en_clientas_el_pendiente_se_cierra_solo(e):
    julieta = guardar_clienta(e.repo.conexion, nombre="Julieta", apellido="Martínez", telefono=None)
    evento = e.evento("Julieta Martinez 1144455676", h("15:00"), h("16:30"))
    e.sync()
    guardar_clienta(e.repo.conexion, nombre="Julieta", apellido="Martínez", telefono="11 4445 5676",
                    clienta_id=julieta.id)
    e.sync(AHORA + timedelta(seconds=15))
    assert e.repo.verificaciones() == [] and e.titulo(evento) == "Julieta Martínez - Lara"


def test_es_otra_persona_que_se_llama_igual(e):
    guardar_clienta(e.repo.conexion, nombre="Julieta", apellido="Martínez", telefono="1122334455")
    evento = e.evento("Julieta Martinez 1144455676", h("15:00"), h("16:30"))
    e.sync()
    r = e.agregar(e.pendiente(MotivoVerificacion.TELEFONO_NUEVO), nombre="Julieta", apellido="Martinez",
                  telefono="11 4445-5676")
    assert r.clienta.telefono == "5491144455676" and len(e.repo.clientas()) == 2
    assert e.titulo(evento) == "Julieta Martinez - Lara" and e.repo.verificaciones() == []


def test_un_numero_sin_caracteristica_va_al_telefono_y_pide_corregirlo(e):
    e.evento("Julieta Martinez 15 4445 5676", h("15:00"), h("16:30"))
    e.sync()
    v = e.pendiente(None)
    datos = clienta_del_pendiente(e.repo, CONFIG, v)
    assert (datos.nombre, datos.apellido, datos.telefono, datos.observacion) == ("Julieta", "Martinez", "15 4445 5676", "")
    with pytest.raises(DatosClientaInvalidosError) as error:
        e.agregar(v, nombre="Julieta", apellido="Martinez", telefono=datos.telefono)
    assert "característica" in error.value.errores["telefono"]
    r = e.agregar(v, nombre="Julieta", apellido="Martinez", telefono="11 4445 5676")
    assert r.clienta.telefono == "5491144455676"


def test_confirmar_a_quien_lo_pidio_conserva_el_texto_de_antes(e):
    """«viole Ana Ruiz» escrito a mano va a Verificación con Ana sugerida; al confirmarla, el título no pierde «viole»
    y el turno queda de Ana (sin volver a preguntar, aunque después le cambien algo en el Calendar)."""
    ana = guardar_clienta(e.repo.conexion, nombre="Ana", apellido="Ruiz", telefono=None)
    evento = e.evento("viole Ana Ruiz", h("15:00"), h("16:30"))
    e.sync()
    v = e.pendiente(MotivoVerificacion.NOMBRE_COMPUESTO)
    assert v.clienta_sugerida_id == ana.id
    e.vincular(v, ana.id)
    assert e.titulo(evento) == "viole Ana Ruiz - Lara" and e.repo.verificaciones() == []
    assert e.sync(AHORA + timedelta(seconds=15)).verificaciones_nuevas == 0
    # Le agregan la observación a mano en el Calendar: sigue siendo de Ana y no vuelve a Verificación.
    e.servicio.eventos[evento]["summary"] = "viole Ana Ruiz - manos - Lara"
    e.servicio._sellar(e.servicio.eventos[evento])
    assert e.sync(AHORA + timedelta(seconds=30)).verificaciones_nuevas == 0
    [g] = e.repo.turnos_con_evento().values()
    assert g.turno.clienta_id == ana.id and g.turno.servicio == "manos"


def test_si_es_otra_clienta_el_titulo_queda_con_su_nombre(e):
    guardar_clienta(e.repo.conexion, nombre="Ana", apellido="Ruiz", telefono=None)
    bea = guardar_clienta(e.repo.conexion, nombre="Bea", apellido="Sosa", telefono=None)
    evento = e.evento("debe mil Ana Ruiz", h("15:00"), h("16:30"))
    e.sync()
    e.vincular(e.pendiente(MotivoVerificacion.NOMBRE_COMPUESTO), bea.id)
    assert e.titulo(evento) == "Bea Sosa - Lara"


# --- En solo lectura (antes del Pase al local) ---------------------------------------------------------------------

CONFIG_LECTURA = replace(CONFIG, modo_solo_lectura=True)


class EnLectura(Entorno):
    """El sistema en solo lectura: Verificación no toca el Calendar y lo que se elige se recuerda para el Pase."""

    def __init__(self, conexion, servicio) -> None:  # noqa: ANN001
        super().__init__(conexion, servicio)
        self.cliente = ClienteCalendar(servicio, "cal-prueba", TZ, solo_lectura=True)

    def sync(self, ahora: datetime = AHORA, config=CONFIG_LECTURA):  # noqa: ANN001, ANN201
        return Sincronizador(self.repo, self.cliente if config.modo_solo_lectura else
                             ClienteCalendar(self.servicio, "cal-prueba", TZ), config).sincronizar(ahora)

    def vincular(self, v, clienta_id: int, ahora: datetime = AHORA):  # noqa: ANN001, ANN201
        return vincular_clienta(self.repo, self.cliente, CONFIG_LECTURA, verificacion_id=v.id, clienta_id=clienta_id,
                                ahora=ahora)

    def agregar(self, v, ahora: datetime = AHORA, **datos: Any):  # noqa: ANN001, ANN201
        return agregar_clienta(self.repo, self.cliente, CONFIG_LECTURA, verificacion_id=v.id, ahora=ahora,
                               **{"telefono": "", **datos})

    def fijar_la_fecha(self) -> None:
        """Lo que hace «Fijar la fecha» del Pase al local: reinicia lo que el sistema anotó mientras miraba."""
        for tabla in TABLAS_A_REINICIAR:
            self.repo.conexion.execute(f"DELETE FROM {tabla}")  # noqa: S608
        self.repo.commit()


@pytest.fixture
def lectura(tmp_path, servicio_falso):
    conexion = conectar(tmp_path / "turnos.db")
    yield EnLectura(conexion, servicio_falso)
    conexion.close()


def test_en_solo_lectura_se_agrega_la_clienta_sin_tocar_el_calendar(lectura):
    e = lectura
    evento = e.evento("Vero R - Lara", h("15:00"), h("16:30"))
    e.sync()
    v = e.pendiente()
    r = e.agregar(v, nombre="Verónica", apellido="Rossi", telefono="11 2233-4455", observacion="manos")
    assert r.solo_lectura and not r.titulo_cambiado
    assert e.titulo(evento) == "Vero R - Lara" and e.servicio.llamadas_de("patch") == []
    assert r.turno.turno.clienta_id == r.clienta.id and r.turno.turno.servicio == "manos"
    assert e.repo.verificaciones() == [] and e.sync(AHORA + timedelta(seconds=15)).verificaciones_nuevas == 0

    # Al fijar la fecha del Pase se reinician turnos y verificaciones: el turno vuelve a leerse con su clienta.
    e.fijar_la_fecha()
    assert e.sync(AHORA + timedelta(seconds=30)).verificaciones_nuevas == 0
    [g] = e.repo.turnos_entre(h("00:00"), h("23:59"))
    assert (g.turno.clienta_id, g.turno.servicio, g.titulo) == (r.clienta.id, "manos", "Vero R - Lara")
    # Ya con escritura tampoco vuelve, y el Calendar sigue como lo escribieron.
    assert e.sync(AHORA + timedelta(seconds=45), config=CONFIG).verificaciones_nuevas == 0
    assert e.titulo(evento) == "Vero R - Lara" and e.repo.verificaciones() == []


def test_en_solo_lectura_elegir_otra_clienta_y_si_cambia_el_titulo_vuelve_a_preguntar(lectura):
    e = lectura
    ana = guardar_clienta(e.repo.conexion, nombre="Ana", apellido="Ruiz", telefono=None)
    evento = e.evento("Anita 11 2233 4455 - Lara", h("15:00"), h("16:30"))
    e.sync()
    r = e.vincular(e.pendiente(), ana.id)
    assert r.solo_lectura and r.turno.turno.clienta_id == ana.id and e.titulo(evento) == "Anita 11 2233 4455 - Lara"
    assert r.telefono_guardado and obtener_clienta(e.repo.conexion, ana.id).telefono == "5491122334455"

    # Lo cambiaron en el Calendar: lo elegido era para el título de antes.
    e.servicio.eventos[evento]["summary"] = "Anita - Uñas - Lara"
    e.servicio._sellar(e.servicio.eventos[evento])
    e.fijar_la_fecha()
    e.sync(AHORA + timedelta(seconds=15))
    assert e.pendiente().titulo_original == "Anita - Uñas - Lara"


def test_en_solo_lectura_dejar_asi_e_ignorar_tambien_se_recuerdan(lectura):
    e = lectura
    calle = e.evento("Señora Calle - Lara", h("15:00"), h("16:00"))
    cumple = e.evento("Cumple Tía Marta - Nati", h("16:00"), h("17:00"), color=NATI)
    e.sync()
    por_evento = {e.repo.obtener_turno(v.turno_ids[0]).turno.evento_google_id: v for v in e.repo.verificaciones()}
    dejar_asi(e.repo, verificacion_id=por_evento[calle].id, ahora=AHORA, solo_lectura=True)
    ignorar_turno(e.repo, verificacion_id=por_evento[cumple].id, ahora=AHORA, solo_lectura=True)
    assert e.repo.verificaciones() == []

    e.fijar_la_fecha()
    assert e.sync(AHORA + timedelta(seconds=15)).verificaciones_nuevas == 0
    turnos = {g.turno.evento_google_id: g.turno for g in e.repo.turnos_entre(h("00:00"), h("23:59"),
                                                                             estados=tuple(EstadoTurno))}
    assert turnos[calle].estado == EstadoTurno.ACTIVO and turnos[calle].clienta_id is None
    assert turnos[cumple].estado == EstadoTurno.IGNORADO


def test_con_escritura_no_se_recuerda_nada_y_lo_viejo_se_borra(lectura):
    e = lectura
    e.evento("Vero R - Lara", h("15:00"), h("16:30"))
    e.sync()
    e.agregar(e.pendiente(), nombre="Verónica", apellido="Rossi")
    assert list(e.repo.decisiones_solo_lectura(AHORA)) != []
    assert e.repo.decisiones_solo_lectura(h("16:31")) == {}  # el turno ya terminó: no hace falta

    escritura = Entorno(e.repo.conexion, e.servicio)
    escritura.evento("Bea S - Lara", h("17:00"), h("18:00"))
    escritura.sync()
    escritura.agregar(escritura.pendiente(), nombre="Beatriz", apellido="Sosa")
    assert e.repo.decisiones_solo_lectura(AHORA) == {}
