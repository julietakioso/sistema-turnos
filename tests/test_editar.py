"""Cambiar un turno desde la vista del día: clienta, observación, empleada, día y horario."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from turnos.agendar import AvisosAlAgendar, NoSePuedeAgendar, agendar_turno, agendar_turnos_seguidos, opciones_de_horario
from turnos.base_datos import conectar
from turnos.calendario_google import ClienteCalendar
from turnos.clientas import guardar_clienta, obtener_clienta
from turnos.config import cargar_config_desde_dict
from turnos.editar import editar_turno, turno_para_editar
from turnos.modelos import EstadoVerificacion, MotivoVerificacion
from turnos.proceso_sync import CLAVE_PEDIDO
from turnos.repositorio import ORIGEN_SISTEMA, PROP_CLIENTA, Repositorio
from turnos.sincronizacion import Sincronizador
from turnos.verificacion import clienta_del_pendiente

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
AHORA = datetime(2026, 12, 1, 15, 30, tzinfo=TZ)  # martes
MIE = date(2026, 12, 2)
MAR_SIGUIENTE = date(2026, 12, 8)
LARA, NATI = "4", "2"


def h(hhmm: str, dia: date = MIE) -> datetime:
    return datetime.combine(dia, time.fromisoformat(hhmm), tzinfo=TZ)


CONFIG = cargar_config_desde_dict({
    "zona_horaria": "America/Argentina/Buenos_Aires",
    "fecha_implementacion": "2026-12-01",
    "modo_solo_lectura": False,
    "calendario_id": "cal-prueba",
    "password_local": "x",
    "semanas_de_libre": 2,
    "empleadas": [
        {"id": 1, "nombre": "Lara", "color_id": LARA, "bloque_habitual_min": 60,
         "horarios_por_dia": {"martes": {"inicio": "15:00", "fin": "19:30"},
                              "miercoles": {"inicio": "15:00", "fin": "19:30"}}},
        {"id": 2, "nombre": "Nati", "color_id": NATI, "bloque_habitual_min": 60,
         "horarios_por_dia": {"miercoles": {"inicio": "14:00", "fin": "19:00"}}},
    ],
})


class Entorno:
    def __init__(self, conexion, servicio) -> None:  # noqa: ANN001
        self.repo = Repositorio(conexion, TZ)
        self.repo.sincronizar_empleadas(CONFIG.empleadas)
        self.servicio = servicio
        self.cliente = ClienteCalendar(servicio, "cal-prueba", TZ, solo_lectura=False)
        self.ana = guardar_clienta(conexion, nombre="Ana", apellido="Ruiz", telefono=None)
        self.bea = guardar_clienta(conexion, nombre="Bea", apellido="Sosa", telefono="1155667788")

    def agendar(self, inicio: datetime, dur: int = 60, empleada: int = 1, **kw: Any):  # noqa: ANN201
        return agendar_turno(self.repo, self.cliente, CONFIG, clienta_id=kw.pop("clienta_id", self.ana.id),
                             empleada_id=empleada, inicio=inicio, duracion_min=dur, ahora=AHORA, **kw)

    def a_mano(self, titulo: str, ini: datetime, fin: datetime, color: str | None = LARA) -> str:
        campos: dict[str, Any] = {"summary": titulo, "start": {"dateTime": ini.isoformat()},
                                  "end": {"dateTime": fin.isoformat()}}
        if color:
            campos["colorId"] = color
        return self.servicio.agregar_evento(**campos)["id"]

    def sync(self, ahora: datetime = AHORA):  # noqa: ANN201
        return Sincronizador(self.repo, self.cliente, CONFIG).sincronizar(ahora)

    def editar(self, turno_id: int, inicio: datetime, *, dur: int = 60, empleada: int = 1,
               ahora: datetime = AHORA, **kw: Any):  # noqa: ANN201
        if "clienta_id" not in kw and "nombre_clienta" not in kw:
            kw["clienta_id"] = self.ana.id  # la de los turnos que agenda la prueba
        return editar_turno(self.repo, self.cliente, CONFIG, turno_id=turno_id, empleada_id=empleada, inicio=inicio,
                            duracion_min=dur, ahora=ahora, **kw)

    def evento(self, evento_id: str) -> dict:
        return self.servicio.eventos[evento_id]

    def turno_de(self, evento_id: str):  # noqa: ANN201
        return self.repo.turnos_con_evento()[evento_id]


@pytest.fixture
def e(tmp_path, servicio_falso):
    conexion = conectar(tmp_path / "turnos.db")
    yield Entorno(conexion, servicio_falso)
    conexion.close()


def test_cambiar_la_clienta_y_agregar_una_observacion(e):
    g = e.agendar(h("15:00"))
    r = e.editar(g.turno.id, h("15:00"), clienta_id=e.bea.id, observacion=" manos ")
    evento = e.evento(g.turno.evento_google_id)
    assert evento["summary"] == "Bea Sosa - manos - Lara"
    assert evento["extendedProperties"]["private"][PROP_CLIENTA] == str(e.bea.id)  # por si se vuelve a registrar
    t = r.despues.turno
    assert (t.clienta_id, t.servicio, r.despues.origen) == (e.bea.id, "manos", ORIGEN_SISTEMA)
    assert not r.cambio_lugar and not r.falta_cargar and r.nombre == "Bea Sosa"
    assert e.repo.leer_estado(CLAVE_PEDIDO)  # pide sincronizar enseguida
    # La sincronización lo ve como un cambio propio: no lo toca ni manda nada a revisar.
    despues = e.sync(AHORA + timedelta(seconds=15))
    assert (despues.turnos_modificados, despues.verificaciones_nuevas) == (0, 0)
    assert e.evento(g.turno.evento_google_id)["summary"] == "Bea Sosa - manos - Lara"


def test_moverlo_un_rato_no_se_pisa_consigo_mismo(e):
    g = e.agendar(h("15:00"))
    e.sync()  # quedan los LIBRE alrededor del turno
    # Su propio lugar se ofrece (no lo ocupa él mismo); sin excluirlo, no.
    con, otros = opciones_de_horario(e.repo, CONFIG, 1, MIE, 60, AHORA, excluir=g.turno.id)
    assert "15:00" in {o["inicio"] for o in con} and "15:30" in {o["inicio"] for o in otros}
    sin, _ = opciones_de_horario(e.repo, CONFIG, 1, MIE, 60, AHORA)
    assert "15:00" not in {o["inicio"] for o in sin}

    r = e.editar(g.turno.id, h("15:30"))  # se pisa 30 min con donde estaba: no es un aviso
    evento = e.evento(g.turno.evento_google_id)
    assert evento["start"]["dateTime"].startswith("2026-12-02T15:30") and evento["summary"] == "Ana Ruiz - Lara"
    assert (r.despues.turno.inicio, r.despues.turno.fin) == (h("15:30"), h("16:30")) and r.cambio_lugar
    # Los LIBRE de Lara se acomodan al lugar nuevo en la pasada siguiente.
    e.sync(AHORA + timedelta(seconds=15))
    libres = [(x.bloque.inicio, x.bloque.fin) for x in e.repo.libres_entre(h("00:00"), h("23:59"), empleada_id=1)]
    assert (h("16:30"), h("17:30")) in libres
    assert not any(i < h("16:30") and f > h("15:30") for i, f in libres)


def test_cambiarlo_de_dia_y_de_empleada_avisa_y_se_confirma(e):
    g = e.agendar(h("15:00"))
    with pytest.raises(AvisosAlAgendar) as avisos:
        e.editar(g.turno.id, h("16:00", MAR_SIGUIENTE), empleada=2)
    assert avisos.value.avisos == ["Nati no trabaja los martes."]
    assert e.evento(g.turno.evento_google_id)["summary"] == "Ana Ruiz - Lara"  # sin confirmar no cambia nada

    r = e.editar(g.turno.id, h("16:00", MAR_SIGUIENTE), empleada=2, confirmado=True)
    evento = e.evento(g.turno.evento_google_id)
    assert evento["summary"] == "Ana Ruiz - Nati" and evento["colorId"] == NATI
    assert evento["start"]["dateTime"].startswith("2026-12-08T16:00")
    assert (r.despues.turno.empleada_id, r.despues.color) == (2, NATI)


def test_avisa_si_se_pisa_con_otro_turno(e):
    g = e.agendar(h("15:00"))
    e.agendar(h("17:00"), clienta_id=e.bea.id)
    with pytest.raises(AvisosAlAgendar) as avisos:
        e.editar(g.turno.id, h("16:30"))
    assert avisos.value.avisos == ["Se pisa con «Bea Sosa - Lara» de Lara (17:00–18:00): se pisan 30 min, de 17:00 a 17:30."]


def test_lo_que_ya_paso_o_se_cancelo_no_se_cambia(e):
    g = e.agendar(h("15:00"), dur=60)
    with pytest.raises(NoSePuedeAgendar, match="ya pasó: no se cambia"):
        e.editar(g.turno.id, h("17:00"), ahora=h("16:05"))
    with pytest.raises(NoSePuedeAgendar, match="ya pasó: no se cambia"):
        turno_para_editar(e.repo, CONFIG, g.turno.id, h("16:05"))
    with pytest.raises(NoSePuedeAgendar, match="Ese horario ya pasó"):
        e.editar(g.turno.id, h("15:00", date(2026, 12, 1)))
    e.repo.cancelar_turno(g.turno.id)
    with pytest.raises(NoSePuedeAgendar, match="ya no está activo"):
        e.editar(g.turno.id, h("16:00"))


def test_si_cambio_en_el_calendar_no_lo_pisa(e):
    g = e.agendar(h("15:00"))
    e.servicio.eventos[g.turno.evento_google_id]["summary"] = "Ana Ruiz - pies - Lara"  # alguien lo cambió recién
    with pytest.raises(NoSePuedeAgendar, match="cambió en el Calendar"):
        e.editar(g.turno.id, h("16:00"))
    assert e.evento(g.turno.evento_google_id)["start"]["dateTime"].startswith("2026-12-02T15:00")
    assert e.repo.obtener_turno(g.turno.id).turno.inicio == h("15:00")


def test_sin_cambios_no_escribe_en_el_calendar(e):
    g = e.agendar(h("15:00"))
    antes = len(e.servicio.llamadas_de("patch"))
    r = e.editar(g.turno.id, h("15:00"), clienta_id=e.ana.id)
    assert r.sin_cambios and len(e.servicio.llamadas_de("patch")) == antes


def test_observacion_que_se_confunde(e):
    g = e.agendar(h("15:00"))
    with pytest.raises(NoSePuedeAgendar, match="sin guiones"):
        e.editar(g.turno.id, h("15:00"), observacion="manos - pies")
    with pytest.raises(NoSePuedeAgendar, match="se confunde con el nombre de una empleada"):
        e.editar(g.turno.id, h("15:00"), observacion="Nati")
    with pytest.raises(NoSePuedeAgendar, match="no puede llevar un teléfono"):
        e.editar(g.turno.id, h("15:00"), observacion="avisar al 11 2233 4455")
    assert e.evento(g.turno.evento_google_id)["summary"] == "Ana Ruiz - Lara"
    # Al agendar, lo mismo.
    with pytest.raises(NoSePuedeAgendar, match="se confunde con el nombre de una empleada"):
        e.agendar(h("17:00"), servicio="Nati")


def test_cargado_a_mano_con_la_observacion_pegada(e):
    evento = e.a_mano("Jorgelina Lopez manos", h("16:00"), h("17:00"))
    e.sync()
    [v] = e.repo.verificaciones()
    assert v.motivo == MotivoVerificacion.NOMBRE_COMPUESTO
    g = e.turno_de(evento)

    p = turno_para_editar(e.repo, CONFIG, g.turno.id, AHORA)
    assert (p.clienta_id, p.clienta_nombre, p.observacion) == (None, "Jorgelina Lopez", "manos")
    assert (p.empleada_id, p.duracion_min, p.inicio, p.manual) == (1, 60, "16:00", False)

    r = e.editar(g.turno.id, h("16:00"), nombre_clienta=p.clienta_nombre, observacion=p.observacion)
    assert e.evento(evento)["summary"] == "Jorgelina Lopez - manos - Lara" and r.falta_cargar
    # El pendiente es con el título nuevo: sigue faltando cargarla, y ahora el nombre está claro.
    [nuevo] = e.repo.verificaciones()
    assert (nuevo.motivo, nuevo.titulo_original) == (MotivoVerificacion.NOMBRE_DESCONOCIDO, "Jorgelina Lopez - manos - Lara")
    assert e.repo.verificaciones(estados=(EstadoVerificacion.RESUELTA,))[0].id == v.id
    assert e.sync(AHORA + timedelta(seconds=15)).verificaciones_nuevas == 0


def test_el_telefono_del_titulo_no_se_pierde(e):
    evento = e.a_mano("Cami R 11 2233 4455 - Lara", h("16:00"), h("17:00"))
    e.sync()
    g = e.turno_de(evento)
    p = turno_para_editar(e.repo, CONFIG, g.turno.id, AHORA)
    assert p.clienta_nombre == "Cami R"
    e.editar(g.turno.id, h("17:00"), nombre_clienta="Cami R")
    assert e.evento(evento)["summary"] == "Cami R +54 9 11 2233-4455 - Lara"
    [v] = e.repo.verificaciones()
    assert clienta_del_pendiente(e.repo, CONFIG, v).telefono == "11 2233-4455"  # para cargarla después

    # Si se elige una clienta de la lista sin teléfono, se le guarda.
    r = e.editar(g.turno.id, h("17:00"), clienta_id=e.ana.id)
    assert r.telefono_guardado and obtener_clienta(e.repo.conexion, e.ana.id).telefono == "5491122334455"
    assert e.evento(evento)["summary"] == "Ana Ruiz - Lara" and e.repo.verificaciones() == []


def test_elegir_la_empleada_de_un_turno_sin_color(e):
    evento = e.a_mano("Bea Sosa", h("16:00"), h("17:00"), color=None)
    e.sync()
    assert [v.motivo for v in e.repo.verificaciones()] == [MotivoVerificacion.SIN_COLOR]
    g = e.turno_de(evento)
    p = turno_para_editar(e.repo, CONFIG, g.turno.id, AHORA)
    assert (p.empleada_id, p.clienta_id, p.manual) == (None, e.bea.id, True)

    e.editar(g.turno.id, h("16:00"), empleada=2, clienta_id=e.bea.id)
    assert (e.evento(evento)["summary"], e.evento(evento)["colorId"]) == ("Bea Sosa - Nati", NATI)
    assert e.repo.verificaciones() == []
    assert e.sync(AHORA + timedelta(seconds=15)).verificaciones_nuevas == 0


def test_moverlo_cierra_el_pendiente_de_turnos_encimados(e):
    e.a_mano("Ana Ruiz - Lara", h("16:00"), h("17:00"))
    bea = e.a_mano("Bea Sosa - Lara", h("16:30"), h("17:30"))
    e.sync()
    assert [v.motivo for v in e.repo.verificaciones()] == [MotivoVerificacion.TURNOS_SUPERPUESTOS]
    e.editar(e.turno_de(bea).turno.id, h("17:00"), clienta_id=e.bea.id)
    assert e.repo.verificaciones() == []
    assert e.sync(AHORA + timedelta(seconds=15)).verificaciones_nuevas == 0


def test_en_dos_juntos_se_cambia_solo_el_que_se_toco(e):
    primero, segundo = agendar_turnos_seguidos(e.repo, e.cliente, CONFIG, clienta_id=e.ana.id, empleada_a=1,
                                               duracion_a=60, empleada_b=2, duracion_b=60, inicio_a=h("15:00"),
                                               ahora=AHORA)
    p = turno_para_editar(e.repo, CONFIG, primero.turno.id, AHORA)
    assert p.seguido == "Nati 16:00–17:00"
    r = e.editar(primero.turno.id, h("17:00"))
    assert r.seguido == "Nati 16:00–17:00"
    assert e.repo.obtener_turno(segundo.turno.id).turno.inicio == h("16:00")
    assert e.sync(AHORA + timedelta(seconds=15)).verificaciones_nuevas == 0  # no es «cambió un turno seguido»


def test_una_duracion_cargada_a_mano_se_puede_dejar(e):
    evento = e.a_mano("Ana Ruiz - Lara", h("15:00"), h("17:30"))
    e.sync()
    g = e.turno_de(evento)
    p = turno_para_editar(e.repo, CONFIG, g.turno.id, AHORA)
    assert (p.duracion_min, p.duracion_rara, p.manual) == (150, True, True)
    e.editar(g.turno.id, h("15:00"), dur=150, clienta_id=e.ana.id, observacion="alisado")
    assert e.evento(evento)["summary"] == "Ana Ruiz - alisado - Lara"
    assert e.evento(evento)["end"]["dateTime"].startswith("2026-12-02T17:30")
    with pytest.raises(NoSePuedeAgendar, match="duración de 15 min a 2 h"):
        e.editar(g.turno.id, h("15:00"), dur=135, clienta_id=e.ana.id)


def test_la_observacion_sale_del_titulo_y_no_de_una_copia_vieja(e):
    # En la base de Julieta, un turno registrado con otras reglas quedó con «Juli» como servicio.
    g = e.agendar(h("15:00"))
    e.repo.conexion.execute("UPDATE turnos SET servicio = 'Lara' WHERE id = ?", (g.turno.id,))
    e.repo.commit()
    assert turno_para_editar(e.repo, CONFIG, g.turno.id, AHORA).observacion == ""
    e.editar(g.turno.id, h("16:00"))
    assert e.evento(g.turno.evento_google_id)["summary"] == "Ana Ruiz - Lara"
    assert e.repo.obtener_turno(g.turno.id).turno.servicio is None


def test_un_numero_que_no_se_pudo_leer_queda_en_el_titulo(e):
    evento = e.a_mano("Cami R 15 4445 5676 - Lara", h("16:00"), h("17:00"))
    e.sync()
    g = e.turno_de(evento)
    p = turno_para_editar(e.repo, CONFIG, g.turno.id, AHORA)
    assert (p.clienta_nombre, p.observacion) == ("Cami R", "")  # el número no va en el campo Clienta
    e.editar(g.turno.id, h("17:00"), nombre_clienta="Cami R")
    assert e.evento(evento)["summary"] == "Cami R 15 4445 5676 - Lara"


def test_se_puede_agregar_y_sacar_el_texto_de_quien_lo_pidio(e):
    g = e.agendar(h("15:00"))
    e.editar(g.turno.id, h("15:00"), texto_previo="viole")
    assert e.evento(g.turno.evento_google_id)["summary"] == "viole Ana Ruiz - Lara"
    assert turno_para_editar(e.repo, CONFIG, g.turno.id, AHORA).texto_previo == "viole"
    e.editar(g.turno.id, h("15:00"))
    assert e.evento(g.turno.evento_google_id)["summary"] == "Ana Ruiz - Lara"


def test_uno_que_ya_empezo_se_pasa_a_mas_tarde_y_su_rato_vuelve_a_quedar_libre(e):
    """La clienta avisa que llega en media hora o más tarde: se mueve aunque ya haya empezado."""
    g = e.agendar(h("15:00"), dur=60)
    ahora = h("15:10")
    assert turno_para_editar(e.repo, CONFIG, g.turno.id, ahora).guardado.turno.id == g.turno.id
    r = e.editar(g.turno.id, h("17:30"), ahora=ahora)
    assert r.cambio_lugar and e.evento(g.turno.evento_google_id)["start"]["dateTime"][11:16] == "17:30"
    e.sync(ahora + timedelta(seconds=15))
    libres = [e_["start"]["dateTime"][11:16] for e_ in e.servicio.eventos_activos() if e_.get("summary") == "LIBRE"]
    assert "15:00" in libres  # el rato que dejó, que ya estaba en curso, vuelve a quedar libre
    # Y solo cambiarle la observación a uno que empezó también se puede.
    g2 = e.agendar(h("16:30", date(2026, 12, 2)), dur=60)
    e.editar(g2.turno.id, h("16:30"), ahora=h("16:40"), observacion="manos")
    assert e.evento(g2.turno.evento_google_id)["summary"] == "Ana Ruiz - manos - Lara"


def test_uno_que_ya_empezo_puede_cambiar_de_duracion_o_de_empleada_sin_mover_el_inicio(e):
    g = e.agendar(h("15:00"), dur=60)
    ahora = h("15:10")
    r = e.editar(g.turno.id, h("15:00"), dur=90, ahora=ahora)  # se va a quedar más: termina 16:30
    assert r.despues.turno.fin == h("16:30")
    r = e.editar(g.turno.id, h("15:00"), dur=90, empleada=2, ahora=ahora, confirmado=True)  # la atiende Nati
    assert r.despues.turno.empleada_id == 2
    with pytest.raises(NoSePuedeAgendar, match="terminaría antes de ahora"):
        e.editar(g.turno.id, h("15:00"), dur=15, empleada=2, ahora=h("15:20"), confirmado=True)
    with pytest.raises(NoSePuedeAgendar, match="Ese horario ya pasó"):
        e.editar(g.turno.id, h("14:30"), dur=90, empleada=2, ahora=ahora, confirmado=True)
