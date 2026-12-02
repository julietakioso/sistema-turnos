"""Agendar desde la Agenda (RF1-RF5, RF9) contra el Google Calendar falso en memoria."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from turnos.agendar import (
    AvisosAlAgendar,
    NoSePuedeAgendar,
    _guardar,
    agendar_turno,
    armar_dia,
    opciones_de_horario,
)
from turnos.base_datos import conectar
from turnos.calendario_google import ClienteCalendar
from turnos.clientas import guardar_clienta
from turnos.config import cargar_config_desde_dict
from turnos.modelos import Bloqueo, MotivoVerificacion, Turno
from turnos.proceso_sync import CLAVE_PEDIDO
from turnos.repositorio import ORIGEN_CALENDAR, ORIGEN_SISTEMA, PROP_CLIENTA, PROP_ORIGEN, Repositorio
from turnos.sincronizacion import Sincronizador

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
AHORA = datetime(2026, 12, 1, 15, 30, tzinfo=TZ)  # martes
MIE = date(2026, 12, 2)
LARA, NATI = "4", "2"


def h(hhmm: str, dia: date = MIE) -> datetime:
    return datetime.combine(dia, time.fromisoformat(hhmm), tzinfo=TZ)


def _config(**cambios: Any):
    datos: dict[str, Any] = {
        "zona_horaria": "America/Argentina/Buenos_Aires",
        "fecha_implementacion": "2026-12-01",
        "modo_solo_lectura": False,
        "calendario_id": "cal-prueba",
        "password_local": "x",
        "semanas_libre_adelante": 1,
        "empleadas": [
            {"id": 1, "nombre": "Lara", "color_id": LARA, "bloque_habitual_min": 90,
             "horarios_por_dia": {"miercoles": {"inicio": "15:00", "fin": "19:30"}}},
            {"id": 2, "nombre": "Nati", "color_id": NATI, "bloque_habitual_min": 60,
             "horarios_por_dia": {"miercoles": [{"inicio": "09:00", "fin": "13:00"}, {"inicio": "14:00", "fin": "19:00"}]}},
        ],
    }
    datos.update(cambios)
    return cargar_config_desde_dict(datos)


@pytest.fixture
def entorno(tmp_path, servicio_falso):
    conexion = conectar(tmp_path / "turnos.db")
    repo = Repositorio(conexion, TZ)
    config = _config()
    repo.sincronizar_empleadas(config.empleadas)
    ana = guardar_clienta(conexion, nombre="Ana", apellido="Ruiz", telefono=None)
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False)
    yield {"repo": repo, "config": config, "cliente": cliente, "servicio": servicio_falso, "ana": ana}
    conexion.close()


def _agendar(e, inicio: datetime, dur: int = 90, empleada: int = 1, **kw):
    return agendar_turno(e["repo"], e["cliente"], e["config"], clienta_id=kw.pop("clienta_id", e["ana"].id),
                         empleada_id=empleada, inicio=inicio, duracion_min=dur, ahora=AHORA, **kw)


# --- Agendar -------------------------------------------------------------------------------


def test_agendar_crea_el_evento_y_guarda_el_turno(entorno):
    g = _agendar(entorno, h("15:00"))
    [evento] = entorno["servicio"].eventos_activos()
    assert evento["summary"] == "Ana Ruiz - Lara" and evento["colorId"] == LARA
    assert evento["extendedProperties"]["private"] == {PROP_ORIGEN: ORIGEN_SISTEMA, PROP_CLIENTA: str(entorno["ana"].id)}
    assert (g.turno.clienta_id, g.turno.empleada_id, g.origen) == (entorno["ana"].id, 1, ORIGEN_SISTEMA)
    assert (g.turno.inicio, g.turno.fin, g.turno.evento_google_id) == (h("15:00"), h("16:30"), evento["id"])
    assert entorno["repo"].leer_estado(CLAVE_PEDIDO)  # la sincronización acomoda los LIBRE enseguida


def test_despues_la_sincronizacion_acomoda_los_libre_y_no_pide_revisar(entorno):
    repo, cliente, config = entorno["repo"], entorno["cliente"], entorno["config"]
    Sincronizador(repo, cliente, config).sincronizar(AHORA)
    assert len([e for e in entorno["servicio"].eventos_activos() if e.get("colorId") == LARA]) == 3
    _agendar(entorno, h("16:00"), dur=60)
    r = Sincronizador(repo, cliente, config).sincronizar(AHORA + timedelta(seconds=15))
    libres = sorted(e["start"]["dateTime"][11:16] for e in entorno["servicio"].eventos_activos()
                    if e.get("summary") == "LIBRE" and e.get("colorId") == LARA)
    # Bloques de 1h30: entra uno de 17:00 a 18:30. 15:00-16:00 y 18:30-19:30 quedan como tiempo libre en la app (RF4).
    assert libres == ["17:00"]
    assert r.turnos_nuevos == 0 and repo.verificaciones() == []


@pytest.mark.parametrize(
    ("inicio", "dur", "empleada", "texto"),
    [
        ("10:00", 60, 1, "Es fuera del horario de Lara: el miércoles atiende de 15:00–19:30."),
        ("13:00", 60, 2, "Es fuera del horario de Nati"),
    ],
)
def test_fuera_de_horario_pide_confirmar(entorno, inicio, dur, empleada, texto):
    with pytest.raises(AvisosAlAgendar) as exc:
        _agendar(entorno, h(inicio), dur=dur, empleada=empleada)
    assert any(a.startswith(texto) for a in exc.value.avisos)
    assert entorno["servicio"].eventos_activos() == []
    assert _agendar(entorno, h(inicio), dur=dur, empleada=empleada, confirmado=True).turno.inicio == h(inicio)


def test_dia_que_no_atiende(entorno):
    with pytest.raises(AvisosAlAgendar) as exc:
        _agendar(entorno, h("16:00", date(2026, 12, 3)), dur=60)
    assert exc.value.avisos == ["Lara no atiende los jueves."]


def test_sobreturno_avisa_cuanto_se_pisan(entorno):
    _agendar(entorno, h("15:00"))
    bea = guardar_clienta(entorno["repo"].conexion, nombre="Bea", apellido="Sosa", telefono=None)
    with pytest.raises(AvisosAlAgendar) as exc:
        _agendar(entorno, h("16:00"), dur=60, clienta_id=bea.id)
    assert exc.value.avisos == ["Se pisa con «Ana Ruiz - Lara» de Lara (15:00–16:30): se pisan 30 min, de 16:00 a 16:30."]
    with pytest.raises(AvisosAlAgendar) as exc:
        _agendar(entorno, h("15:00"), dur=60, clienta_id=bea.id)
    assert exc.value.avisos[0].endswith("arrancan a la misma hora.")


def test_misma_clienta_dos_servicios_a_la_vez_y_no_tres(entorno):
    _agendar(entorno, h("15:00"))
    with pytest.raises(AvisosAlAgendar) as exc:
        _agendar(entorno, h("15:00"), dur=60, empleada=2)
    assert exc.value.avisos == ["La clienta ya tiene un turno con Lara de 15:00 a 16:30: arrancan a la misma hora."]
    _agendar(entorno, h("15:00"), dur=60, empleada=2, confirmado=True)
    with pytest.raises(NoSePuedeAgendar, match="máximo"):
        _agendar(entorno, h("15:30"), dur=30, empleada=2, confirmado=True)


def test_bloqueo_pide_confirmar(entorno):
    entorno["repo"].insertar_bloqueo(Bloqueo(h("17:00"), h("18:00"), empleada_id=1, evento_google_id="b1"),
                                     "NO DISPONIBLE - Lara")
    with pytest.raises(AvisosAlAgendar) as exc:
        _agendar(entorno, h("16:30"), dur=60)
    assert exc.value.avisos == ["Lara tiene un bloqueo «NO DISPONIBLE - Lara» de 17:00 a 18:00."]


@pytest.mark.parametrize(
    ("cambios", "texto"),
    [
        ({"inicio": h("10:00", date(2026, 12, 1))}, "ya pasó"),
        ({"dur": 135}, "duración"),
        ({"empleada": 9}, "empleada"),
        ({"clienta_id": 999}, "clienta"),
    ],
)
def test_no_se_puede_agendar(entorno, cambios, texto):
    inicio = cambios.pop("inicio", h("15:00"))
    with pytest.raises(NoSePuedeAgendar, match=texto):
        _agendar(entorno, inicio, **cambios)
    assert entorno["servicio"].eventos_activos() == []


def test_en_solo_lectura_no_agenda(entorno, servicio_falso):
    entorno["cliente"] = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=True)
    with pytest.raises(NoSePuedeAgendar, match="solo lectura"):
        _agendar(entorno, h("15:00"))
    assert entorno["repo"].turnos_con_evento() == {}


def test_si_la_sincronizacion_lo_registra_antes_no_se_duplica(entorno):
    repo, cliente = entorno["repo"], entorno["cliente"]
    # Dos clientas con el mismo nombre: por el título no se sabría cuál es; por las propiedades, sí.
    guardar_clienta(repo.conexion, nombre="Ana", apellido="Ruiz", telefono="1122334455")
    ev = cliente.crear_evento("Ana Ruiz - Lara", h("15:00"), h("16:30"), color_id=LARA,
                              propiedades={PROP_ORIGEN: ORIGEN_SISTEMA, PROP_CLIENTA: str(entorno["ana"].id)})
    Sincronizador(repo, cliente, entorno["config"]).sincronizar(AHORA)
    [registrado] = repo.turnos_con_evento().values()
    assert (registrado.turno.clienta_id, registrado.origen) == (entorno["ana"].id, ORIGEN_SISTEMA)
    assert repo.verificaciones() == []
    guardado = _guardar(repo, ev, entorno["ana"].id, 1, None)
    assert guardado.turno.id == registrado.turno.id and len(repo.turnos_con_evento()) == 1


# --- Vista del día y horarios ----------------------------------------------------------------


def test_vista_del_dia_con_turnos_libre_huecos_y_bloqueos(entorno):
    repo = entorno["repo"]
    repo.insertar_turno(Turno(h("15:00"), h("16:00"), empleada_id=1, evento_google_id="t1"), "Bea Sosa - Lara",
                        LARA, ORIGEN_CALENDAR)
    repo.insertar_bloqueo(Bloqueo(h("09:00"), h("10:00"), empleada_id=2, evento_google_id="b1"), "FRANCO - Nati")
    repo.crear_verificacion(MotivoVerificacion.NOMBRE_DESCONOCIDO, AHORA, turno_ids=[1])
    dia = armar_dia(repo, entorno["config"], MIE, AHORA)
    lara = [(b.tipo, f"{b.inicio:%H:%M}-{b.fin:%H:%M}") for b in dia.bloques if b.empleada_id == 1]
    assert lara == [("turno", "15:00-16:00"), ("libre", "16:00-17:30"), ("libre", "17:30-19:00"),
                    ("hueco", "19:00-19:30")]
    nati = [(b.tipo, f"{b.inicio:%H:%M}-{b.fin:%H:%M}") for b in dia.bloques if b.empleada_id == 2]
    assert ("bloqueo", "09:00-10:00") in nati and ("libre", "10:00-11:00") in nati
    turno = next(b for b in dia.bloques if b.tipo == "turno")
    assert turno.alerta and turno.color == LARA
    # Lo que se superpone se reparte el ancho: Lara a la izquierda, Nati a la derecha.
    assert (turno.col, turno.ancho) == (0, 50)
    nati_1500 = next(b for b in dia.bloques if b.empleada_id == 2 and b.inicio == h("15:00"))
    assert (nati_1500.col, nati_1500.ancho) == (50, 50)
    assert (dia.desde, dia.hasta) == (time(9), time(19, 30))


def test_hoy_no_muestra_tiempo_libre_que_ya_paso(entorno):
    dia = armar_dia(entorno["repo"], entorno["config"], MIE, h("16:10"))
    lara = [(b.tipo, f"{b.inicio:%H:%M}-{b.fin:%H:%M}") for b in dia.bloques if b.empleada_id == 1]
    # Lo que ya pasó no se muestra; los 15 min que quedan antes del LIBRE son un hueco corto (RF4).
    assert lara == [("hueco", "16:15-16:30"), ("libre", "16:30-18:00"), ("libre", "18:00-19:30")]


def test_horarios_sugeridos_y_otros(entorno):
    repo, config = entorno["repo"], entorno["config"]
    repo.insertar_turno(Turno(h("15:00"), h("16:00"), empleada_id=1, evento_google_id="t1"), "Bea Sosa - Lara",
                        LARA, ORIGEN_CALENDAR)
    sugeridos, otros = opciones_de_horario(repo, config, 1, MIE, 60, AHORA)
    assert [s["inicio"] for s in sugeridos] == ["16:00", "17:30"]
    assert [o["inicio"] for o in otros][:3] == ["16:15", "16:30", "16:45"]
    assert not {s["inicio"] for s in sugeridos} & {o["inicio"] for o in otros}
    sugeridos, _ = opciones_de_horario(repo, config, 1, MIE, 30, AHORA)
    assert sugeridos[-1] == {"inicio": "19:00", "fin": "19:30", "hueco": True}
    with pytest.raises(NoSePuedeAgendar):
        opciones_de_horario(repo, config, 7, MIE, 60, AHORA)



def test_bloqueo_de_todo_el_dia_no_estira_la_vista(entorno):
    entorno["repo"].insertar_bloqueo(Bloqueo(h("00:00"), h("00:00", MIE + timedelta(days=1)), empleada_id=2,
                                             evento_google_id="b1"), "FRANCO - Nati")
    dia = armar_dia(entorno["repo"], entorno["config"], MIE, AHORA)
    assert (dia.desde, dia.hasta) == (time(9), time(19, 30))
    assert not [b for b in dia.bloques if b.empleada_id == 2 and b.tipo != "bloqueo"]  # ese día no atiende
