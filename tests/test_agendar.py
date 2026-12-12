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
    agendar_turnos_seguidos,
    armar_dia,
    cancelar_turno,
    opciones_de_horario,
    opciones_seguidas,
)
from turnos.base_datos import conectar
from turnos.calendario_google import ClienteCalendar
from turnos.clientas import guardar_clienta
from turnos.config import cargar_config_desde_dict
from turnos.modelos import BloqueLibre, Bloqueo, MotivoVerificacion, Turno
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
        "semanas_de_libre": 1,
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
        ("10:00", 60, 1, "Lara no trabaja a esa hora: el miércoles está de 15:00 a 19:30."),
        ("13:00", 60, 2, "Nati no trabaja a esa hora: el miércoles está de 9:00 a 13:00 y de 14:00 a 19:00."),
        ("12:30", 60, 2, "Nati se va antes de que termine el turno: el miércoles está de 9:00 a 13:00 y de 14:00 a 19:00."),
    ],
)
def test_fuera_de_su_horario_avisa_sin_ser_sobreturno(entorno, inicio, dur, empleada, texto):
    # Sobreturno es solo lo que queda fuera del horario del local: esto se avisa y se confirma, nada más.
    with pytest.raises(AvisosAlAgendar) as exc:
        _agendar(entorno, h(inicio), dur=dur, empleada=empleada)
    assert exc.value.avisos == [texto]
    assert entorno["servicio"].eventos_activos() == []
    assert _agendar(entorno, h(inicio), dur=dur, empleada=empleada, confirmado=True).turno.inicio == h(inicio)


def test_dia_que_no_atiende(entorno):
    with pytest.raises(AvisosAlAgendar) as exc:
        _agendar(entorno, h("16:00", date(2026, 12, 3)), dur=60)
    assert exc.value.avisos == ["Lara no trabaja los jueves."]


def test_libre_puesto_a_mano_fuera_de_horario_en_la_agenda(entorno):
    # Lara no trabaja los jueves, pero puso un «Turno libre» de 10 a 12: se ve y se agenda ahí sin aviso.
    jue = date(2026, 12, 3)
    repo = entorno["repo"]
    repo.insertar_libre(BloqueLibre(1, h("10:00", jue), h("12:00", jue), evento_google_id="extra1"), "Turno libre", "4")
    repo.crear_verificacion(MotivoVerificacion.LIBRE_FUERA_DE_HORARIO, AHORA, titulo_original="Turno libre",
                            firma="libre_extra|extra1")
    repo.commit()
    dia = armar_dia(repo, entorno["config"], jue, AHORA)
    [libre] = [b for b in dia.bloques if b.empleada_id == 1]
    assert (libre.tipo, libre.titulo, libre.inicio, libre.fin, libre.alerta) == \
        ("libre", "Turno libre", h("10:00", jue), h("12:00", jue), True)  # marcado: está para revisar
    assert _agendar(entorno, h("10:30", jue), dur=60).turno.inicio == h("10:30", jue)  # sin «no trabaja»
    with pytest.raises(AvisosAlAgendar) as exc:
        _agendar(entorno, h("12:30", jue), dur=60)  # fuera del «Turno libre»: avisa como siempre
    assert exc.value.avisos == ["Lara no trabaja los jueves."]

    # Si en parte cae dentro de su horario (el miércoles entra a las 15), se ve solo lo de afuera: adentro
    # están los LIBRE de siempre.
    repo.insertar_libre(BloqueLibre(1, h("13:00"), h("16:00"), evento_google_id="extra2"), "Turno libre", "4")
    repo.commit()
    lara = sorted((b.tipo, b.inicio, b.fin) for b in armar_dia(repo, entorno["config"], MIE, AHORA).bloques
                  if b.empleada_id == 1 and b.tipo == "libre")
    assert lara[:2] == [("libre", h("13:00"), h("15:00")), ("libre", h("15:00"), h("16:30"))]


def test_en_un_sobreturno_no_avisa_que_la_empleada_se_va(entorno):
    # Arranca después del último turno (18:30): es sobreturno y ya se sabe que se queda.
    with pytest.raises(AvisosAlAgendar) as exc:
        _agendar(entorno, h("18:45"), dur=60, empleada=2)  # Nati está hasta las 19:00
    assert exc.value.avisos == ["Es sobreturno: el último turno se da a las 18:30."]
    # Si la clienta llega cuando la empleada ya no está, eso sí se avisa (además del sobreturno).
    with pytest.raises(AvisosAlAgendar) as exc:
        _agendar(entorno, h("19:00"), dur=60, empleada=2)
    assert exc.value.avisos == ["Es sobreturno: el último turno se da a las 18:30.",
                                "Nati no trabaja a esa hora: el miércoles está de 9:00 a 13:00 y de 14:00 a 19:00."]


def test_dos_juntos_en_sobreturno_no_avisa_que_la_2da_se_va(entorno):
    def avisos(inicio_a: str, duracion_a: int) -> list[str]:
        with pytest.raises(AvisosAlAgendar) as exc:
            agendar_turnos_seguidos(entorno["repo"], entorno["cliente"], entorno["config"], clienta_id=entorno["ana"].id,
                                    empleada_a=2, duracion_a=duracion_a, empleada_b=1, duracion_b=60,
                                    inicio_a=h(inicio_a), ahora=AHORA)
        return exc.value.avisos

    # El 2° turno (Lara, de 19:00 a 20:00) termina después de que ella se va (19:30).
    assert avisos("18:30", 30) == ["Lara se va antes de que termine el turno: el miércoles está de 15:00 a 19:30."]
    # Si el 1° ya es sobreturno, el grupo entero lo es: no se agrega lo de Lara.
    assert avisos("18:45", 15) == ["Es sobreturno: el último turno se da a las 18:30."]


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
    # Los 30 min de 19:00 a 19:30 no se ofrecen: después de las 18:30 es sobreturno.
    assert lara == [("turno", "15:00-16:00"), ("libre", "16:00-17:30"), ("libre", "17:30-19:00")]
    nati = [(b.tipo, f"{b.inicio:%H:%M}-{b.fin:%H:%M}") for b in dia.bloques if b.empleada_id == 2]
    assert ("bloqueo", "09:00-10:00") in nati and ("libre", "10:00-11:00") in nati
    turno = next(b for b in dia.bloques if b.tipo == "turno")
    assert turno.alerta and turno.color == LARA
    # Lo que se superpone se reparte el ancho: Lara a la izquierda, Nati a la derecha.
    assert (turno.col, turno.ancho) == (0, 50)
    nati_1500 = next(b for b in dia.bloques if b.empleada_id == 2 and b.inicio == h("15:00"))
    assert (nati_1500.col, nati_1500.ancho) == (50, 50)
    assert (dia.desde, dia.hasta) == (time(9), time(19, 30))


def test_despues_del_ultimo_turno_no_se_ofrece_tiempo_libre(entorno):
    repo = entorno["repo"]
    repo.insertar_turno(Turno(h("15:00"), h("16:00"), empleada_id=1, evento_google_id="t1"), "Bea Sosa - Lara",
                        LARA, ORIGEN_CALENDAR)
    repo.insertar_turno(Turno(h("16:30"), h("18:45"), empleada_id=1, evento_google_id="t2"), "Eva Paz - Lara",
                        LARA, ORIGEN_CALENDAR)
    dia = armar_dia(repo, entorno["config"], MIE, AHORA)
    lara = [(b.tipo, f"{b.inicio:%H:%M}-{b.fin:%H:%M}") for b in dia.bloques if b.empleada_id == 1]
    # El hueco de 16:00 sí; lo que queda de 18:45 a 19:30 sería un sobreturno.
    assert lara == [("turno", "15:00-16:00"), ("hueco", "16:00-16:30"), ("turno", "16:30-18:45")]
    tarde = armar_dia(repo, _config(ultimo_turno="19:00"), MIE, AHORA)
    assert ("tiempo", "18:45-19:30") in [(b.tipo, f"{b.inicio:%H:%M}-{b.fin:%H:%M}") for b in tarde.bloques]


def test_horarios_hasta_el_ultimo_turno(entorno):
    sugeridos, otros = opciones_de_horario(entorno["repo"], entorno["config"], 2, MIE, 30, AHORA)
    inicios = [s["inicio"] for s in sugeridos] + [o["inicio"] for o in otros]
    assert "18:30" in inicios and "18:45" not in inicios and "19:00" not in inicios
    sugeridos, otros = opciones_de_horario(entorno["repo"], _config(ultimo_turno="18:00"), 2, MIE, 30, AHORA)
    assert max(s["inicio"] for s in sugeridos + otros) == "18:00"


def test_despues_del_ultimo_turno_avisa_sobreturno(entorno):
    with pytest.raises(AvisosAlAgendar) as exc:
        _agendar(entorno, h("18:45"), dur=15, empleada=2)
    assert exc.value.avisos == ["Es sobreturno: el último turno se da a las 18:30."]
    assert _agendar(entorno, h("18:30"), dur=30, empleada=2).turno.inicio == h("18:30")
    guardado = _agendar(entorno, h("18:45"), dur=30, empleada=1, confirmado=True)
    assert guardado.turno.inicio == h("18:45")


def test_dos_juntos_solo_el_primero_tiene_tope(entorno):
    sugeridas, otras = opciones_seguidas(entorno["repo"], entorno["config"], empleada_a=2, duracion_a=30,
                                         empleada_b=1, duracion_b=30, fecha=MIE, ahora=AHORA)
    opciones = {o["inicio_a"]: o["inicio_b"] for o in sugeridas + otras}
    assert opciones["18:30"] == "19:00" and "18:45" not in opciones
    primero, segundo = agendar_turnos_seguidos(
        entorno["repo"], entorno["cliente"], entorno["config"], clienta_id=entorno["ana"].id, empleada_a=2,
        duracion_a=30, empleada_b=1, duracion_b=30, inicio_a=h("18:30"), ahora=AHORA)
    assert (primero.turno.inicio, segundo.turno.inicio) == (h("18:30"), h("19:00"))  # sin avisos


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
    assert [s["inicio"] for s in sugeridos] == ["16:00", "17:30"]  # 19:00 sería sobreturno
    repo.insertar_turno(Turno(h("16:30"), h("18:00"), empleada_id=1, evento_google_id="t2"), "Eva Paz - Lara",
                        LARA, ORIGEN_CALENDAR)
    sugeridos, _ = opciones_de_horario(repo, config, 1, MIE, 30, AHORA)
    assert sugeridos[0] == {"inicio": "16:00", "fin": "16:30", "hueco": True}
    with pytest.raises(NoSePuedeAgendar):
        opciones_de_horario(repo, config, 7, MIE, 60, AHORA)



def test_bloqueo_de_todo_el_dia_no_estira_la_vista(entorno):
    entorno["repo"].insertar_bloqueo(Bloqueo(h("00:00"), h("00:00", MIE + timedelta(days=1)), empleada_id=2,
                                             evento_google_id="b1"), "FRANCO - Nati")
    dia = armar_dia(entorno["repo"], entorno["config"], MIE, AHORA)
    assert (dia.desde, dia.hasta) == (time(9), time(19, 30))
    assert not [b for b in dia.bloques if b.empleada_id == 2 and b.tipo != "bloqueo"]  # ese día no atiende


# --- Turnos seguidos con 2 empleadas (RF6) -----------------------------------------------------


def test_opciones_seguidas_la_segunda_arranca_cuando_termina_la_primera(entorno):
    sugeridas, otras = opciones_seguidas(entorno["repo"], entorno["config"], empleada_a=2, duracion_a=60,
                                         empleada_b=1, duracion_b=90, fecha=MIE, ahora=AHORA)
    assert sugeridas[0] == {"inicio_a": "14:00", "fin_a": "15:00", "inicio_b": "15:00", "fin_b": "16:30", "aviso": False}
    assert all(o["fin_a"] == o["inicio_b"] for o in sugeridas + otras)
    assert not {o["inicio_a"] for o in sugeridas} & {o["inicio_a"] for o in otras}
    with pytest.raises(NoSePuedeAgendar, match="dos empleadas distintas"):
        opciones_seguidas(entorno["repo"], entorno["config"], empleada_a=1, duracion_a=60, empleada_b=1,
                          duracion_b=60, fecha=MIE, ahora=AHORA)


def test_agendar_turnos_seguidos_con_codigo_de_grupo(entorno):
    primero, segundo = agendar_turnos_seguidos(
        entorno["repo"], entorno["cliente"], entorno["config"], clienta_id=entorno["ana"].id, empleada_a=2,
        duracion_a=60, empleada_b=1, duracion_b=90, inicio_a=h("14:00"), ahora=AHORA, servicio="Uñas")
    assert (primero.turno.inicio, primero.turno.fin, segundo.turno.inicio, segundo.turno.fin) == (
        h("14:00"), h("15:00"), h("15:00"), h("16:30"))
    assert primero.turno.grupo_id and primero.turno.grupo_id == segundo.turno.grupo_id
    eventos = sorted(entorno["servicio"].eventos_activos(), key=lambda e: e["start"]["dateTime"])
    assert [e["summary"] for e in eventos] == ["Ana Ruiz - Uñas - Nati", "Ana Ruiz - Uñas - Lara"]
    assert {e["extendedProperties"]["private"]["grupo_id"] for e in eventos} == {primero.turno.grupo_id}
    # La sincronización no los toma como turnos superpuestos ni pide revisarlos.
    Sincronizador(entorno["repo"], entorno["cliente"], entorno["config"]).sincronizar(AHORA)
    assert entorno["repo"].verificaciones() == []


def test_turnos_seguidos_con_avisos(entorno):
    _agendar(entorno, h("15:00"), dur=60, empleada=2)  # Nati ya tiene a Ana de 15 a 16
    with pytest.raises(AvisosAlAgendar) as exc:
        agendar_turnos_seguidos(entorno["repo"], entorno["cliente"], entorno["config"], clienta_id=entorno["ana"].id,
                                empleada_a=1, duracion_a=60, empleada_b=2, duracion_b=60, inicio_a=h("14:00"),
                                ahora=AHORA)
    assert any(a.startswith("Lara no trabaja a esa hora") for a in exc.value.avisos)
    assert any("Se pisa con «Ana Ruiz - Nati»" in a for a in exc.value.avisos)
    assert len(entorno["servicio"].eventos_activos()) == 1


# --- Cancelar desde la vista del día (RF7) -------------------------------------------------------


def test_cancelar_borra_el_evento_y_vuelve_el_libre(entorno):
    repo, cliente, config = entorno["repo"], entorno["cliente"], entorno["config"]
    g = _agendar(entorno, h("15:00"))
    Sincronizador(repo, cliente, config).sincronizar(AHORA)
    [cancelado] = cancelar_turno(repo, cliente, turno_id=g.turno.id, ahora=AHORA)
    assert cancelado.turno.id == g.turno.id
    assert repo.obtener_turno(g.turno.id).turno.estado.value == "cancelado"
    assert "Ana Ruiz - Lara" not in [e["summary"] for e in entorno["servicio"].eventos_activos()]
    r = Sincronizador(repo, cliente, config).sincronizar(AHORA + timedelta(seconds=15))
    assert r.libres_creados == 1 and r.turnos_cancelados == 0
    with pytest.raises(NoSePuedeAgendar, match="ya estaba cancelado"):
        cancelar_turno(repo, cliente, turno_id=g.turno.id, ahora=AHORA)


def test_cancelar_uno_o_los_dos_turnos_seguidos(entorno):
    repo, cliente, config = entorno["repo"], entorno["cliente"], entorno["config"]
    seguidos = lambda inicio: agendar_turnos_seguidos(  # noqa: E731
        repo, cliente, config, clienta_id=entorno["ana"].id, empleada_a=2, duracion_a=60, empleada_b=1,
        duracion_b=90, inicio_a=inicio, ahora=AHORA)
    primero, segundo = seguidos(h("14:00"))
    assert [g.turno.id for g in cancelar_turno(repo, cliente, turno_id=primero.turno.id, ahora=AHORA)] == [primero.turno.id]
    assert repo.obtener_turno(segundo.turno.id).turno.estado.value == "activo"
    tercero, cuarto = seguidos(h("16:30"))
    cancelados = cancelar_turno(repo, cliente, turno_id=cuarto.turno.id, ahora=AHORA, con_grupo=True)
    assert sorted(g.turno.id for g in cancelados) == sorted([tercero.turno.id, cuarto.turno.id])


def test_no_cancela_si_cambio_en_el_calendar_o_ya_empezo(entorno):
    repo, cliente = entorno["repo"], entorno["cliente"]
    g = _agendar(entorno, h("15:00"))
    evento = entorno["servicio"].eventos[g.turno.evento_google_id]
    evento["summary"] = "Ana Ruiz - Lara (cambió)"
    entorno["servicio"]._sellar(evento)
    with pytest.raises(NoSePuedeAgendar, match="cambió en el Calendar"):
        cancelar_turno(repo, cliente, turno_id=g.turno.id, ahora=AHORA)
    assert repo.obtener_turno(g.turno.id).turno.estado.value == "activo"
    with pytest.raises(NoSePuedeAgendar, match="ya empezó"):
        cancelar_turno(repo, cliente, turno_id=g.turno.id, ahora=h("15:10"))


def test_sin_sesion_de_google_avisa_en_vez_de_fallar():
    from turnos.agendar import cliente_de
    from turnos.sesion_google import SesionRequeridaError

    def sin_sesion():
        raise SesionRequeridaError("Falta el token")

    assert cliente_de(None) is None
    with pytest.raises(NoSePuedeAgendar, match="volver a iniciar sesión con Google"):
        cliente_de(sin_sesion)


# --- Turno que pidió otra persona -----------------------------------------------------------


def test_agendar_para_otra_persona_lleva_el_texto_y_queda_ligado_a_quien_lo_pidio(entorno):
    g = _agendar(entorno, h("15:00"), texto_previo="viole")
    [evento] = entorno["servicio"].eventos_activos()
    assert evento["summary"] == "viole Ana Ruiz - Lara"
    assert g.turno.clienta_id == entorno["ana"].id  # el recordatorio va a su teléfono
    repo, cliente, config = entorno["repo"], entorno["cliente"], entorno["config"]
    r = Sincronizador(repo, cliente, config).sincronizar(AHORA + timedelta(seconds=15))
    assert r.turnos_nuevos == 0 and repo.verificaciones() == []  # la sincronización lo lee igual


def test_para_otra_persona_exige_clienta_de_la_lista_y_texto_sin_guiones(entorno):
    with pytest.raises(NoSePuedeAgendar, match="elegí de la lista a quien lo pidió"):
        _agendar(entorno, h("15:00"), clienta_id=None, nombre_clienta="Vero Rossi", texto_previo="viole")
    with pytest.raises(NoSePuedeAgendar, match="sin guiones"):
        _agendar(entorno, h("15:00"), texto_previo="vio-le")
    with pytest.raises(NoSePuedeAgendar, match="sin números"):
        _agendar(entorno, h("15:00"), texto_previo="viole 2")
    assert entorno["servicio"].eventos_activos() == []


def test_titulo_con_texto_antes_cargado_a_mano_va_a_verificacion_con_la_clienta_sugerida(entorno):
    entorno["servicio"].agregar_evento(
        summary="debe mil Ana Ruiz", colorId=LARA,
        start={"dateTime": h("15:00").isoformat()}, end={"dateTime": h("16:00").isoformat()})
    repo = entorno["repo"]
    Sincronizador(repo, entorno["cliente"], entorno["config"]).sincronizar(AHORA)
    [v] = repo.verificaciones()
    assert v.motivo == MotivoVerificacion.NOMBRE_COMPUESTO and v.clienta_sugerida_id == entorno["ana"].id


def test_se_cancela_un_turno_que_ya_empezo_solo_confirmando_y_el_rato_vuelve_a_quedar_libre(entorno):
    repo, cliente, config = entorno["repo"], entorno["cliente"], entorno["config"]
    g = _agendar(entorno, h("15:00"))
    with pytest.raises(NoSePuedeAgendar, match="confirmá"):
        cancelar_turno(repo, cliente, turno_id=g.turno.id, ahora=h("15:10"))
    assert repo.obtener_turno(g.turno.id).turno.estado.value == "activo"
    cancelar_turno(repo, cliente, turno_id=g.turno.id, ahora=h("15:10"), confirmado_pasado=True)
    assert repo.obtener_turno(g.turno.id).turno.estado.value == "cancelado"
    assert entorno["servicio"].eventos_activos() == []
    Sincronizador(repo, cliente, config).sincronizar(h("15:10") + timedelta(seconds=15))
    activos = entorno["servicio"].eventos_activos()
    libres = [(e["start"]["dateTime"][11:16], e["end"]["dateTime"][11:16])
              for e in activos if e.get("summary") == "LIBRE" and e.get("colorId") == LARA]
    assert ("15:00", "16:30") in libres  # el bloque en curso vuelve a estar libre
