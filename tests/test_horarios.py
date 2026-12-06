"""Horarios por fecha: otro horario un día, un horario nuevo desde una fecha y días sin trabajar de una empleada."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from turnos.agendar import armar_dia, aviso_de_su_horario, revisar_turno
from turnos.base_datos import conectar
from turnos.calendario_google import ClienteCalendar
from turnos.config import ConfigError, cargar_config, cargar_config_desde_dict, guardar_config
from turnos.empleadas import guardar_empleada
from turnos.horarios import (
    DatosHorarioInvalidosError,
    guardar_cambio_de_horario,
    guardar_dia_especial,
    quitar_cambio_de_horario,
    quitar_dia_especial,
)
from turnos.local import (
    DatosLocalInvalidosError,
    cierres_del_local,
    dia_cerrado,
    leer_dia_cerrado,
    motivo_cerrado,
    titulo_dia_cerrado,
)
from turnos.modelos import (
    Bloqueo,
    CambioDeHorario,
    DiaCerrado,
    DiaEspecial,
    Empleada,
    EstadoTurno,
    FranjaHoraria,
    MotivoVerificacion,
    Turno,
)
from turnos.repositorio import ORIGEN_CALENDAR, Repositorio
from turnos.sincronizacion import Sincronizador

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
AHORA = datetime(2026, 12, 1, 15, 30, tzinfo=TZ)  # martes
MIE, JUE = date(2026, 12, 2), date(2026, 12, 3)
LARA, NATI = "4", "2"
MIERCOLES = {"miercoles": {"inicio": "10:00", "fin": "14:00"}}


def _hora(texto: str) -> time:
    horas, minutos = texto.split(":")
    return time(int(horas), int(minutos))


def F(desde: str, hasta: str) -> FranjaHoraria:  # noqa: N802
    return FranjaHoraria(_hora(desde), _hora(hasta))


def _config(**extra) -> dict:  # noqa: ANN003
    return {
        "zona_horaria": "America/Argentina/Buenos_Aires", "fecha_implementacion": "2026-12-01",
        "modo_solo_lectura": False, "calendario_id": "cal-prueba", "password_local": "x", "semanas_de_libre": 3,
        "empleadas": [
            {"id": 1, "nombre": "Lara", "color_id": LARA, "bloque_habitual_min": 60, "horarios_por_dia": MIERCOLES},
            {"id": 2, "nombre": "Nati", "color_id": NATI, "bloque_habitual_min": 60, "horarios_por_dia": MIERCOLES},
        ],
        **extra,
    }


@pytest.fixture
def e(tmp_path):
    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps(_config()), encoding="utf-8")
    conexion = conectar(tmp_path / "turnos.db")
    repo = Repositorio(conexion, TZ)
    repo.sincronizar_empleadas(cargar_config(ruta).empleadas)
    repo.commit()
    yield {"ruta": ruta, "repo": repo}
    conexion.close()


def _turno(repo: Repositorio, dia: date, desde: str, hasta: str, empleada_id: int = 1, titulo: str = "Ana Ruiz - Lara"):  # noqa: ANN202
    inicio = datetime.combine(dia, _hora(desde), tzinfo=TZ)
    fin = datetime.combine(dia, _hora(hasta), tzinfo=TZ)
    g = repo.insertar_turno(Turno(inicio, fin, empleada_id=empleada_id, evento_google_id=f"t-{dia}-{desde}-{empleada_id}"),
                            titulo, LARA if empleada_id == 1 else NATI, ORIGEN_CALENDAR)
    repo.commit()
    return g


def _lara(ruta) -> Empleada:  # noqa: ANN001
    return next(x for x in cargar_config(ruta).empleadas if x.id == 1)


# --- El modelo y config.json --------------------------------------------------------------------


def test_el_horario_de_cada_dia_cuenta_los_cambios_por_fecha():
    lara = Empleada(1, "Lara", LARA, 60, {2: (F("10:00", "14:00"),)},
                    cambios_de_horario=(CambioDeHorario(date(2026, 12, 21), {3: [F("15:00", "17:00"), F("17:00", "19:00")]}),),
                    dias_especiales=(DiaEspecial(date(2026, 12, 9), (F("9:00", "12:00"),), "  Acto  escolar "),))
    assert lara.franjas_del_dia(MIE) == (F("10:00", "14:00"),)  # el habitual
    assert lara.franjas_del_dia(date(2026, 12, 9)) == (F("9:00", "12:00"),)  # ese día, otro horario
    assert lara.dia_especial(date(2026, 12, 9)).motivo == "Acto escolar"
    assert lara.franjas_del_dia(date(2026, 12, 16)) == (F("10:00", "14:00"),)  # el día antes del cambio
    assert lara.franjas_del_dia(date(2026, 12, 23)) == ()  # desde el 21/12 ya no va los miércoles...
    assert lara.franjas_del_dia(date(2026, 12, 24)) == (F("15:00", "19:00"),)  # ...sino los jueves (franjas unidas)
    assert [i.inicio.hour for i in lara.franjas_para_fecha(date(2026, 12, 24), TZ)] == [15]
    # Sin lo que ya pasó: desde el 22/12 el habitual es el nuevo y el día especial del 9/12 ya no está.
    al_dia = lara.al_dia(date(2026, 12, 22))
    assert al_dia.horarios_por_dia == {3: (F("15:00", "19:00"),)} and al_dia.cambios_de_horario == ()
    assert al_dia.dias_especiales == ()
    assert lara.al_dia(date(2026, 12, 9)).dias_especiales == lara.dias_especiales  # hoy todavía cuenta
    for d in (MIE, date(2026, 12, 9), date(2026, 12, 23), date(2026, 12, 24)):
        assert lara.al_dia(min(d, date(2026, 12, 22))).franjas_del_dia(d) == lara.franjas_del_dia(d)


def test_config_guarda_y_lee_los_cambios_por_fecha(tmp_path):
    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps(_config()), encoding="utf-8")
    cfg = cargar_config(ruta)
    lara = replace(cfg.empleadas[0],
                   cambios_de_horario=(CambioDeHorario(date(2026, 12, 21), {0: (F("9:00", "13:00"), F("15:00", "19:00"))}),),
                   dias_especiales=(DiaEspecial(date(2026, 12, 24), (F("9:00", "14:00"),), "Nochebuena"),))
    vacaciones = DiaCerrado("v1", date(2027, 1, 4), date(2027, 1, 8), "Vacaciones", False, "ev-1", empleada_id=1)
    guardar_config(replace(cfg, empleadas=(lara, cfg.empleadas[1]), dias_cerrados=(vacaciones,)), ruta)
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    assert datos["empleadas"][0]["cambios_de_horario"] == [{"desde": "2026-12-21", "horarios_por_dia": {
        "lunes": [{"inicio": "09:00", "fin": "13:00"}, {"inicio": "15:00", "fin": "19:00"}]}}]
    assert datos["empleadas"][0]["dias_especiales"] == [
        {"fecha": "2026-12-24", "franjas": [{"inicio": "09:00", "fin": "14:00"}], "motivo": "Nochebuena"}]
    assert datos["dias_cerrados"][0]["empleada_id"] == 1 and "cambios_de_horario" not in datos["empleadas"][1]
    leida = cargar_config(ruta)
    assert leida.empleadas[0] == lara and leida.dias_cerrados == (vacaciones,)
    # Al sacarlos, se van del archivo (no quedan de antes).
    guardar_config(replace(leida, empleadas=(replace(lara, cambios_de_horario=(), dias_especiales=()), leida.empleadas[1])), ruta)
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    assert "cambios_de_horario" not in datos["empleadas"][0] and "dias_especiales" not in datos["empleadas"][0]


@pytest.mark.parametrize("cambios, especiales, error", [
    ([{"desde": "2026-12-21", "horarios_por_dia": MIERCOLES}, {"desde": "2026-12-21", "horarios_por_dia": MIERCOLES}],
     None, "dos cambios de horario"),
    ([{"desde": "21/12", "horarios_por_dia": MIERCOLES}], None, "fecha inválida"),
    ([{"desde": "2026-12-21", "horarios_por_dia": {}}], None, "debe tener horarios_por_dia desde el 2026-12-21"),
    (None, [{"fecha": "2026-12-24", "franjas": []}], "La franja de Lara el 2026-12-24"),
    (None, [{"fecha": "2026-12-24", "franjas": [{"inicio": "09:00", "fin": "12:00"}, {"inicio": "11:00", "fin": "14:00"}]}],
     "Franjas superpuestas en Lara el 2026-12-24"),
    (None, [{"fecha": "2026-12-24", "franjas": {"inicio": "09:00", "fin": "12:00"}},
            {"fecha": "2026-12-24", "franjas": {"inicio": "15:00", "fin": "18:00"}}], "dos horarios para el 24/12/2026"),
])
def test_config_rechaza_cambios_mal_cargados(cambios, especiales, error):
    datos = _config()
    if cambios is not None:
        datos["empleadas"][0]["cambios_de_horario"] = cambios
    if especiales is not None:
        datos["empleadas"][0]["dias_especiales"] = especiales
    with pytest.raises(ConfigError, match=error):
        cargar_config_desde_dict(datos)


# --- Otro horario un día ------------------------------------------------------------------------


def test_otro_horario_un_dia_para_varias(e):
    dia = date(2026, 12, 9)
    r = guardar_dia_especial(e["ruta"], e["repo"], empleada_ids=[1, 2], fecha=dia, franjas=[("9", "12"), ("", "")],
                             motivo="acto escolar", ahora=AHORA)
    cfg = cargar_config(e["ruta"])
    assert [x.dia_especial(dia) for x in cfg.empleadas] == [DiaEspecial(dia, (F("9:00", "12:00"),), "Acto escolar")] * 2
    assert [x.nombre for x in r.empleadas] == ["Lara", "Nati"] and r.fuera == ()
    # Otra vez el mismo día: se reemplaza. Con ``original`` se cambia de fecha.
    guardar_dia_especial(e["ruta"], e["repo"], empleada_ids=[1], fecha=date(2026, 12, 16), franjas=[("10", "13")],
                         motivo="", ahora=AHORA, original=dia)
    lara = _lara(e["ruta"])
    assert [d.fecha for d in lara.dias_especiales] == [date(2026, 12, 16)]
    assert next(x for x in cargar_config(e["ruta"]).empleadas if x.id == 2).dia_especial(dia) is not None
    quitar_dia_especial(e["ruta"], e["repo"], empleada_id=1, fecha=date(2026, 12, 16), ahora=AHORA)
    assert _lara(e["ruta"]).dias_especiales == ()
    with pytest.raises(DatosHorarioInvalidosError, match="ya no tenía otro horario"):
        quitar_dia_especial(e["ruta"], e["repo"], empleada_id=1, fecha=date(2026, 12, 16), ahora=AHORA)


@pytest.mark.parametrize("fecha, franjas, campo, texto", [
    (None, [("9", "12")], "fecha", "Elegí el día."),
    (date(2026, 11, 30), [("9", "12")], "fecha", "Ese día ya pasó."),
    (MIE, [("", "")], "franjas", "Escribí su horario de ese día"),
    (MIE, [("9", "")], "franjas", "Completá las dos horas"),
    (MIE, [("9:10", "12")], "franjas", "en punto, y cuarto"),
    (MIE, [("9", "12"), ("11", "14")], "franjas", "se pisan"),
])
def test_un_dia_con_datos_para_corregir(e, fecha, franjas, campo, texto):
    with pytest.raises(DatosHorarioInvalidosError) as exc:
        guardar_dia_especial(e["ruta"], e["repo"], empleada_ids=[1], fecha=fecha, franjas=franjas, motivo="", ahora=AHORA)
    assert texto in exc.value.errores[campo]
    assert _lara(e["ruta"]).dias_especiales == ()


def test_un_dia_que_no_trabaja_se_saca_antes_de_darle_otro_horario(e):
    cfg = cargar_config(e["ruta"])
    guardar_config(replace(cfg, dias_cerrados=(DiaCerrado("v", MIE, MIE, "Vacaciones", False, "ev", empleada_id=2),)), e["ruta"])
    with pytest.raises(DatosHorarioInvalidosError) as exc:
        guardar_dia_especial(e["ruta"], e["repo"], empleada_ids=[1, 2], fecha=MIE, franjas=[("9", "12")], motivo="",
                             ahora=AHORA)
    assert exc.value.errores["fecha"] == "Ese día Nati no trabaja (Vacaciones): si va a venir, sacalo de sus días sin trabajar."


def test_los_turnos_que_quedan_fuera_se_avisan_y_no_se_tocan(e):
    adentro = _turno(e["repo"], MIE, "13:00", "14:00")  # en su horario de siempre; con el nuevo queda fuera
    _turno(e["repo"], MIE, "16:00", "17:00")  # ya estaba fuera (agendado así a propósito): no se avisa
    _turno(e["repo"], MIE, "10:00", "11:00", empleada_id=2, titulo="Bea Sosa - Nati")  # de Nati
    r = guardar_dia_especial(e["ruta"], e["repo"], empleada_ids=[1], fecha=MIE, franjas=[("10", "12")], motivo="",
                             ahora=AHORA)
    assert [g.turno.id for g in r.fuera] == [adentro.turno.id]
    assert e["repo"].obtener_turno(adentro.turno.id).turno.estado == EstadoTurno.ACTIVO
    # Al cambiarlo de nuevo, el de las 13:00 ya estaba fuera: no se vuelve a avisar.
    assert guardar_dia_especial(e["ruta"], e["repo"], empleada_ids=[1], fecha=MIE, franjas=[("9", "12")], motivo="",
                                ahora=AHORA).fuera == ()
    # Al quitarlo, lo que se agendó en el horario de ese día y queda fuera del de siempre, también se avisa.
    _turno(e["repo"], MIE, "9:00", "10:00")
    r = quitar_dia_especial(e["ruta"], e["repo"], empleada_id=1, fecha=MIE, ahora=AHORA)
    assert [g.turno.inicio.hour for g in r.fuera] == [9]


# --- Horario nuevo desde una fecha ---------------------------------------------------------------


def test_horario_nuevo_desde_una_fecha(e):
    jueves = {3: [("15:00", "19:00")]}
    # Un turno del miércoles 23/12 en su horario de ahora: con el nuevo queda fuera y se avisa (no se toca).
    turno = _turno(e["repo"], date(2026, 12, 23), "11:00", "12:00")
    _turno(e["repo"], date(2026, 12, 9), "11:00", "12:00")  # antes del cambio: no cuenta
    r = guardar_cambio_de_horario(e["ruta"], e["repo"], empleada_id=1, desde=date(2026, 12, 14), horarios=jueves,
                                  ahora=AHORA)
    lara = _lara(e["ruta"])
    assert lara.horarios_por_dia == {2: (F("10:00", "14:00"),)}  # hasta el 13/12, el de ahora
    assert lara.cambios_de_horario == (CambioDeHorario(date(2026, 12, 14), {3: (F("15:00", "19:00"),)}),)
    assert lara.franjas_del_dia(date(2026, 12, 9)) and not lara.franjas_del_dia(date(2026, 12, 16))
    assert [g.turno.id for g in r.fuera] == [turno.turno.id]
    # Cambiar la fecha de uno ya cargado: se saca el de antes. El turno ya estaba fuera: no se vuelve a avisar.
    r = guardar_cambio_de_horario(e["ruta"], e["repo"], empleada_id=1, desde=date(2026, 12, 21), horarios=jueves,
                                  ahora=AHORA, original=date(2026, 12, 14))
    assert [c.desde for c in _lara(e["ruta"]).cambios_de_horario] == [date(2026, 12, 21)] and r.fuera == ()
    r = quitar_cambio_de_horario(e["ruta"], e["repo"], empleada_id=1, desde=date(2026, 12, 21), ahora=AHORA)
    assert _lara(e["ruta"]).cambios_de_horario == () and r.fuera == ()
    assert e["repo"].obtener_turno(turno.turno.id).turno.estado == EstadoTurno.ACTIVO


@pytest.mark.parametrize("desde, horarios, campo, texto", [
    (None, {3: [("15", "19")]}, "desde", "Elegí desde qué día."),
    (date(2026, 11, 30), {3: [("15", "19")]}, "desde", "Ese día ya pasó."),
    (date(2026, 12, 14), {}, "horarios", "Marcá al menos un día"),
    (date(2026, 12, 14), {3: [("19", "15")]}, "dia_3", "termina antes de empezar"),
])
def test_desde_una_fecha_con_datos_para_corregir(e, desde, horarios, campo, texto):
    with pytest.raises(DatosHorarioInvalidosError) as exc:
        guardar_cambio_de_horario(e["ruta"], e["repo"], empleada_id=1, desde=desde, horarios=horarios, ahora=AHORA)
    assert texto in exc.value.errores[campo]


def test_desde_hoy_pasa_a_ser_su_horario(e):
    guardar_cambio_de_horario(e["ruta"], e["repo"], empleada_id=1, desde=AHORA.date(), horarios={3: [("15", "19")]},
                              ahora=AHORA)
    lara = _lara(e["ruta"])
    assert lara.horarios_por_dia == {3: (F("15:00", "19:00"),)} and lara.cambios_de_horario == ()


def test_lo_que_ya_paso_se_saca_al_guardar_y_editar_conserva_lo_que_viene(e):
    guardar_cambio_de_horario(e["ruta"], e["repo"], empleada_id=1, desde=date(2026, 12, 7), horarios={0: [("9", "13")]},
                              ahora=AHORA)
    guardar_cambio_de_horario(e["ruta"], e["repo"], empleada_id=1, desde=date(2027, 1, 4), horarios={4: [("9", "13")]},
                              ahora=AHORA)
    guardar_dia_especial(e["ruta"], e["repo"], empleada_ids=[1], fecha=date(2026, 12, 2), franjas=[("10", "12")],
                         motivo="", ahora=AHORA)
    guardar_dia_especial(e["ruta"], e["repo"], empleada_ids=[1], fecha=date(2026, 12, 30), franjas=[("10", "12")],
                         motivo="", ahora=AHORA)
    # Diez días después se edita a Lara (su horario de ahora ya es el del 7/12): queda el de hoy en adelante.
    despues = AHORA + timedelta(days=10)
    guardar_empleada(e["ruta"], e["repo"], empleada_id=1, nombre="Lara", color=LARA, bloque=60,
                     horarios={1: [("9", "13")]}, ahora=despues)
    lara = _lara(e["ruta"])
    assert lara.horarios_por_dia == {1: (F("9:00", "13:00"),)}
    assert [c.desde for c in lara.cambios_de_horario] == [date(2027, 1, 4)]  # el que viene sigue
    assert [d.fecha for d in lara.dias_especiales] == [date(2026, 12, 30)]  # el del 2/12 ya pasó


# --- Días sin trabajar de una empleada ------------------------------------------------------------


def test_un_dia_sin_trabajar_de_una_empleada_no_cierra_el_local():
    cfg = cargar_config_desde_dict(_config(dias_cerrados=[
        {"id": "v", "desde": "2026-12-02", "hasta": "2026-12-04", "motivo": "Vacaciones", "feriado": False,
         "evento_google_id": "ev", "empleada_id": 1}]))
    assert dia_cerrado(cfg, MIE) is None and motivo_cerrado(cfg, MIE) is None
    cierres = cierres_del_local(cfg, MIE, TZ)
    assert cierres == [Bloqueo(datetime(2026, 12, 2, tzinfo=TZ), datetime(2026, 12, 3, tzinfo=TZ), 1, motivo="Vacaciones")]
    assert cierres_del_local(cfg, date(2026, 12, 5), TZ) == []


def test_dia_sin_trabajar_de_una_empleada_se_valida_aparte():
    cfg = cargar_config_desde_dict(_config())
    lara, nati = cfg.empleadas
    feriado = DiaCerrado("f", date(2026, 12, 8), date(2026, 12, 8), "Inmaculada")
    suyo = DiaCerrado("v", date(2026, 12, 7), date(2026, 12, 11), "Vacaciones", False, empleada_id=1)
    # Las vacaciones de Nati pueden incluir un feriado y las de Lara.
    assert leer_dia_cerrado(desde=date(2026, 12, 7), hasta=date(2026, 12, 9), motivo="vacaciones", hoy=MIE,
                            existentes=(feriado, suyo), empleada=nati, empleadas=cfg.empleadas) == \
        (date(2026, 12, 7), date(2026, 12, 9), "Vacaciones")
    with pytest.raises(DatosLocalInvalidosError) as exc:  # pero no pisarse con las suyas
        leer_dia_cerrado(desde=date(2026, 12, 10), hasta=None, motivo="", hoy=MIE, existentes=(feriado, suyo),
                         empleada=lara, empleadas=cfg.empleadas)
    assert exc.value.errores["desde"] == "Ya está cargado del lun 7/12 al vie 11/12 (Vacaciones)."
    with pytest.raises(DatosLocalInvalidosError) as exc:  # el motivo no puede ser el nombre de una empleada
        leer_dia_cerrado(desde=date(2026, 12, 14), hasta=None, motivo="nati", hoy=MIE, existentes=(), empleada=lara,
                         empleadas=cfg.empleadas)
    assert exc.value.errores["motivo"] == "El motivo no puede ser el nombre de una empleada."
    assert leer_dia_cerrado(desde=date(2026, 12, 14), hasta=None, motivo="nati", hoy=MIE, existentes=(),
                            empleadas=cfg.empleadas)[2] == "Nati"  # para todo el local no importa
    assert titulo_dia_cerrado(False, "Vacaciones", lara) == "NO DISPONIBLE - Vacaciones - Lara"
    assert titulo_dia_cerrado(True, "", nati) == "NO DISPONIBLE - Nati"
    assert titulo_dia_cerrado(True, "Navidad") == "FERIADO - Navidad"


# --- Avisos al agendar -----------------------------------------------------------------------------


def test_avisos_al_agendar_con_horarios_por_fecha(e):
    guardar_dia_especial(e["ruta"], e["repo"], empleada_ids=[1], fecha=date(2026, 12, 9), franjas=[("9", "12")],
                         motivo="Acto escolar", ahora=AHORA)
    guardar_cambio_de_horario(e["ruta"], e["repo"], empleada_id=1, desde=date(2026, 12, 14),
                              horarios={3: [("15", "19")]}, ahora=AHORA)
    lara = _lara(e["ruta"])

    def aviso(dia: date, hora: int) -> str | None:
        inicio = datetime.combine(dia, time(hora), tzinfo=TZ)
        return aviso_de_su_horario(lara, inicio, inicio + timedelta(hours=1), TZ)

    assert aviso(date(2026, 12, 9), 12) == "Lara no trabaja a esa hora: el mié 9/12 está de 9:00 a 12:00 (Acto escolar)."
    assert aviso(date(2026, 12, 9), 10) is None
    assert aviso(date(2026, 12, 2), 15) == "Lara no trabaja a esa hora: el miércoles está de 10:00 a 14:00."
    assert aviso(date(2026, 12, 17), 12) == "Lara no trabaja a esa hora: el jueves está de 15:00 a 19:00 (su horario desde el lun 14/12)."
    assert aviso(date(2026, 12, 16), 11) == "Lara no trabaja los miércoles (su horario desde el lun 14/12)."


def test_al_agendar_en_su_dia_sin_trabajar_se_avisa_una_vez(e):
    cfg = cargar_config(e["ruta"])
    guardar_config(replace(cfg, dias_cerrados=(DiaCerrado("v", MIE, MIE, "Médico", False, "ev-medico", empleada_id=1),)),
                   e["ruta"])
    cfg = cargar_config(e["ruta"])
    # Su «NO DISPONIBLE» ya registrado por la sincronización: no se avisa dos veces.
    e["repo"].insertar_bloqueo(Bloqueo(datetime(2026, 12, 2, tzinfo=TZ), datetime(2026, 12, 3, tzinfo=TZ), 1,
                                       evento_google_id="ev-medico", motivo="Médico"), "NO DISPONIBLE - Médico - Lara", LARA)
    inicio = datetime(2026, 12, 2, 11, tzinfo=TZ)
    avisos = revisar_turno(e["repo"], cfg, clienta_id=None, empleada_id=1, inicio=inicio, fin=inicio + timedelta(hours=1))
    assert avisos == ["Lara no trabaja ese día (Médico)."]
    assert revisar_turno(e["repo"], cfg, clienta_id=None, empleada_id=2, inicio=inicio, fin=inicio + timedelta(hours=1)) == []


# --- De punta a punta, con la sincronización y el Calendar --------------------------------------------


def test_los_libre_siguen_los_horarios_por_fecha(e, servicio_falso):
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False)
    repo = e["repo"]

    def sincronizar(ahora: datetime) -> None:
        Sincronizador(repo, cliente, cargar_config(e["ruta"])).sincronizar(ahora)

    def libres(dia: date, empleada_id: int = 1) -> list[tuple[int, int]]:
        desde = datetime.combine(dia, time(0), tzinfo=TZ)
        return sorted((g.bloque.inicio.hour, g.bloque.fin.hour)
                      for g in repo.libres_entre(desde, desde + timedelta(days=1), empleada_id=empleada_id))

    sincronizar(AHORA)
    assert libres(date(2026, 12, 9)) == [(10, 11), (11, 12), (12, 13), (13, 14)]
    # El miércoles 9/12 Lara va de 9 a 12; desde el lunes 14/12, los jueves de 15 a 19.
    guardar_dia_especial(e["ruta"], repo, empleada_ids=[1], fecha=date(2026, 12, 9), franjas=[("9", "12")], motivo="",
                         ahora=AHORA)
    guardar_cambio_de_horario(e["ruta"], repo, empleada_id=1, desde=date(2026, 12, 14), horarios={3: [("15", "19")]},
                              ahora=AHORA)
    sincronizar(AHORA + timedelta(seconds=15))
    assert libres(date(2026, 12, 9)) == [(9, 10), (10, 11), (11, 12)]
    assert libres(date(2026, 12, 9), empleada_id=2) == [(10, 11), (11, 12), (12, 13), (13, 14)]  # Nati, igual
    assert libres(date(2026, 12, 2)) == [(10, 11), (11, 12), (12, 13), (13, 14)]  # antes del cambio, igual
    assert libres(date(2026, 12, 3)) == []
    assert libres(date(2026, 12, 16)) == [] and libres(date(2026, 12, 10)) == [] and \
        libres(date(2026, 12, 17)) == [(15, 16), (16, 17), (17, 18), (18, 19)]
    # La Agenda ya lo muestra así aunque la sincronización todavía no haya pasado.
    guardar_dia_especial(e["ruta"], repo, empleada_ids=[1], fecha=date(2026, 12, 9), franjas=[("10", "11")], motivo="",
                         ahora=AHORA)
    vista = armar_dia(repo, cargar_config(e["ruta"]), date(2026, 12, 9), AHORA + timedelta(seconds=20))
    assert [(b.inicio.hour, b.fin.hour) for b in vista.bloques if b.tipo == "libre" and b.empleada_id == 1] == [(10, 11)]
    # En el Calendar también: los LIBRE de Lara del miércoles 16/12 se borraron (los de Nati siguen).
    del_16 = [ev.get("colorId") for ev in servicio_falso.eventos_activos()
              if ev["summary"] == "LIBRE" and ev["start"]["dateTime"].startswith("2026-12-16")]
    assert del_16 == [NATI] * 4


def test_un_dia_sin_trabajar_de_una_empleada_saca_sus_libre_y_manda_sus_turnos_a_verificacion(e, servicio_falso):
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False)
    repo = e["repo"]
    sincronizar = lambda ahora: Sincronizador(repo, cliente, cargar_config(e["ruta"])).sincronizar(ahora)  # noqa: E731
    sincronizar(AHORA)
    [libre_de_las_11] = [g for g in repo.libres_entre(datetime(2026, 12, 9, 11, tzinfo=TZ), datetime(2026, 12, 9, 12, tzinfo=TZ),
                                                      empleada_id=1)]
    servicio_falso.eventos[libre_de_las_11.bloque.evento_google_id]["summary"] = "Ana Ruiz"  # agendada desde el celular
    sincronizar(AHORA + timedelta(seconds=15))
    # Lara no trabaja el 9/12: el evento del Calendar es el que crea Nosotras.
    evento = cliente.crear_evento_dia_completo("NO DISPONIBLE - Médico - Lara", date(2026, 12, 9), date(2026, 12, 9),
                                               color_id=LARA)
    cfg = cargar_config(e["ruta"])
    guardar_config(replace(cfg, dias_cerrados=(DiaCerrado("m", date(2026, 12, 9), date(2026, 12, 9), "Médico", False,
                                                          evento.id, empleada_id=1),)), e["ruta"])
    sincronizar(AHORA + timedelta(seconds=30))
    dia = (datetime(2026, 12, 9, tzinfo=TZ), datetime(2026, 12, 10, tzinfo=TZ))
    assert repo.libres_entre(*dia, empleada_id=1) == []
    assert len(repo.libres_entre(*dia, empleada_id=2)) == 4  # Nati trabaja igual
    [turno] = [g for g in repo.turnos_entre(*dia)]
    assert turno.turno.estado == EstadoTurno.ACTIVO  # no se borra...
    [pendiente] = repo.verificaciones(motivo=MotivoVerificacion.CONFLICTO_BLOQUEO)  # ...queda para revisar
    assert pendiente.turno_ids == (turno.turno.id,)


def test_si_cambia_su_horario_los_libre_del_sistema_que_quedan_afuera_se_borran(e, servicio_falso):
    # Antes los LIBRE fuera de su horario se tomaban todos como puestos a mano («ese día voy a estar»), y al
    # achicarle el horario a alguien quedaban para siempre. Ahora solo los puestos a mano fuera de horario.
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False)
    repo = e["repo"]

    def sincronizar(ahora: datetime):  # noqa: ANN202
        return Sincronizador(repo, cliente, cargar_config(e["ruta"])).sincronizar(ahora)

    def evento(titulo: str, dia: date, desde: int, hasta: int) -> str:
        return servicio_falso.agregar_evento(
            summary=titulo, colorId=LARA, start={"dateTime": datetime.combine(dia, time(desde), tzinfo=TZ).isoformat()},
            end={"dateTime": datetime.combine(dia, time(hasta), tzinfo=TZ).isoformat()})["id"]

    viejo = evento("LIBRE", MIE, 13, 14)  # uno de antes, sin la marca de los que crea el sistema
    a_mano = evento("Turno libre", JUE, 10, 12)  # el jueves no trabaja: avisó que ese día va a estar
    sincronizar(AHORA)
    assert repo.libres_con_evento()[viejo].del_sistema  # estaba en su horario: lo mantiene el sistema
    assert not repo.libres_con_evento()[a_mano].del_sistema
    assert len(repo.verificaciones(motivo=MotivoVerificacion.LIBRE_FUERA_DE_HORARIO)) == 1

    guardar_empleada(e["ruta"], repo, empleada_id=1, nombre="Lara", color=LARA, bloque=60,
                     horarios={2: [("10", "12")]}, ahora=AHORA)
    sincronizar(AHORA + timedelta(seconds=15))
    dia = (datetime.combine(MIE, time(0), tzinfo=TZ), datetime.combine(JUE, time(0), tzinfo=TZ))
    assert sorted((g.bloque.inicio.hour, g.bloque.fin.hour) for g in repo.libres_entre(*dia, empleada_id=1)) == \
        [(10, 11), (11, 12)]
    assert servicio_falso.eventos[viejo]["status"] == "cancelled"
    assert servicio_falso.eventos[a_mano]["status"] == "confirmed"  # el puesto a mano sigue
    assert len(repo.verificaciones(motivo=MotivoVerificacion.LIBRE_FUERA_DE_HORARIO)) == 1  # y nada más para revisar


def test_una_base_de_antes_suma_la_columna_nueva(tmp_path):
    import sqlite3
    ruta = tmp_path / "vieja.db"
    vieja = sqlite3.connect(ruta)
    vieja.executescript("""
        CREATE TABLE empleadas (id INTEGER PRIMARY KEY, nombre TEXT NOT NULL, color_id TEXT NOT NULL);
        CREATE TABLE bloques_libres (id INTEGER PRIMARY KEY AUTOINCREMENT, empleada_id INTEGER NOT NULL,
            evento_google_id TEXT UNIQUE, inicio TEXT NOT NULL, fin TEXT NOT NULL, titulo TEXT NOT NULL DEFAULT 'LIBRE',
            color TEXT);
        INSERT INTO empleadas VALUES (1, 'Lara', '4');
        INSERT INTO bloques_libres (empleada_id, evento_google_id, inicio, fin) VALUES
            (1, 'ev', '2026-12-02T13:00:00+00:00', '2026-12-02T14:00:00+00:00');
    """)
    vieja.commit()
    vieja.close()
    conexion = conectar(ruta)
    [libre] = Repositorio(conexion, TZ).libres_con_evento().values()
    assert libre.del_sistema is False and libre.bloque.evento_google_id == "ev"
    conexion.close()
    conectar(ruta).close()  # la segunda vez no hace nada


# --- Horario por un tiempo (desde una fecha hasta otra) ----------------------------------------------


def _con_cambios() -> Empleada:
    return Empleada(1, "Lara", LARA, 60, {2: (F("10:00", "14:00"),)}, cambios_de_horario=(
        CambioDeHorario(date(2026, 12, 7), {0: (F("9:00", "13:00"),)}),  # desde el 7/12, hasta nuevo aviso
        CambioDeHorario(date(2026, 12, 14), {3: (F("15:00", "19:00"),)}, date(2026, 12, 20)),  # una semana
        CambioDeHorario(date(2026, 12, 28), {4: (F("9:00", "12:00"),)}),  # desde el 28/12
        CambioDeHorario(date(2026, 12, 1), {1: (F("9:00", "10:00"),)}, date(2026, 12, 31)),  # empezó antes que el del 7/12
        CambioDeHorario(date(2027, 1, 5), {5: (F("9:00", "13:00"),)}, date(2027, 1, 10)),
    ))


def test_un_horario_por_un_tiempo_y_despues_vuelve_el_de_antes():
    lara = _con_cambios()
    assert lara.franjas_del_dia(date(2026, 12, 2)) == ()  # 2/12: corre el del 1/12 (solo martes)
    assert lara.franjas_del_dia(date(2026, 12, 1)) == (F("9:00", "10:00"),)
    assert lara.franjas_del_dia(date(2026, 12, 8)) == ()  # desde el 7/12 manda el último que empezó
    assert lara.franjas_del_dia(date(2026, 12, 14)) == ()
    assert lara.franjas_del_dia(date(2026, 12, 17)) == (F("15:00", "19:00"),)  # la semana del 14 al 20/12
    assert lara.franjas_del_dia(date(2026, 12, 21)) == (F("9:00", "13:00"),)  # vuelve el del 7/12
    assert lara.franjas_del_dia(date(2027, 1, 1)) == (F("9:00", "12:00"),)
    assert lara.franjas_del_dia(date(2027, 1, 9)) == (F("9:00", "13:00"),)  # sábado 9/1, por un tiempo
    assert lara.franjas_del_dia(date(2027, 1, 16)) == ()  # y después vuelve el del 28/12 (solo viernes)
    assert lara.cambio_vigente(date(2026, 12, 17)).hasta == date(2026, 12, 20)


def test_sacar_lo_que_ya_paso_no_cambia_el_horario_de_hoy_en_adelante():
    lara = _con_cambios()
    hoy = date(2026, 11, 25)
    while hoy <= date(2027, 1, 15):
        al_dia = lara.al_dia(hoy)
        for n in range(70):
            d = hoy + timedelta(days=n)
            assert al_dia.franjas_del_dia(d) == lara.franjas_del_dia(d), (hoy, d)
        hoy += timedelta(days=1)
    al_dia = lara.al_dia(date(2026, 12, 29))
    assert al_dia.horarios_por_dia == {4: (F("9:00", "12:00"),)}  # el del 28/12 pasa a ser el de siempre
    assert [c.desde for c in al_dia.cambios_de_horario] == [date(2027, 1, 5)]
    assert lara.al_dia(date(2027, 1, 12)).cambios_de_horario == ()  # el del 5 al 10/1 ya terminó


def test_horario_por_un_tiempo_en_config_y_al_guardarlo(e):
    turno_dentro = _turno(e["repo"], date(2026, 12, 9), "11:00", "12:00")  # en el tiempo del cambio
    _turno(e["repo"], date(2026, 12, 23), "11:00", "12:00")  # después: vuelve el de siempre, no cuenta
    with pytest.raises(DatosHorarioInvalidosError) as exc:
        guardar_cambio_de_horario(e["ruta"], e["repo"], empleada_id=1, desde=date(2026, 12, 7),
                                  hasta=date(2026, 12, 6), horarios={3: [("15", "19")]}, ahora=AHORA)
    assert exc.value.errores == {"cambio_hasta": "El último día no puede ser antes del primero."}
    r = guardar_cambio_de_horario(e["ruta"], e["repo"], empleada_id=1, desde=date(2026, 12, 7), hasta=date(2026, 12, 20),
                                  horarios={3: [("15", "19")]}, ahora=AHORA)
    assert [g.turno.id for g in r.fuera] == [turno_dentro.turno.id]
    lara = _lara(e["ruta"])
    assert lara.cambios_de_horario == (CambioDeHorario(date(2026, 12, 7), {3: (F("15:00", "19:00"),)}, date(2026, 12, 20)),)
    datos = json.loads(e["ruta"].read_text(encoding="utf-8"))
    assert datos["empleadas"][0]["cambios_de_horario"][0]["hasta"] == "2026-12-20"
    inicio = datetime(2026, 12, 10, 12, tzinfo=TZ)
    assert aviso_de_su_horario(lara, inicio, inicio + timedelta(hours=1), TZ) == \
        "Lara no trabaja a esa hora: el jueves está de 15:00 a 19:00 (su horario del lun 7/12 al dom 20/12)."
    datos["empleadas"][0]["cambios_de_horario"][0]["hasta"] = "2026-12-01"
    with pytest.raises(ConfigError, match="termina antes de empezar"):
        cargar_config_desde_dict(datos)
