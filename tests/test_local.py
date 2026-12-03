"""Horario del local, feriados y días sin trabajar: qué se ofrece y qué es sobreturno."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from turnos.agendar import armar_dia, opciones_de_horario, revisar_turno
from turnos.base_datos import conectar
from turnos.calendario_google import ClienteCalendar
from turnos.config import cargar_config, cargar_config_desde_dict, guardar_config
from turnos.local import horario_sugerido, leer_horario_local, motivo_cerrado
from turnos.modelos import Bloqueo, HorarioLocal
from turnos.repositorio import Repositorio
from turnos.sincronizacion import Sincronizador

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
AHORA = datetime(2026, 12, 1, 8, 0, tzinfo=TZ)  # martes temprano
MIE, DOM = date(2026, 12, 2), date(2026, 12, 6)
LARA, NATI = "4", "2"
TODOS = {d: {"abre": "10:00", "cierra": "19:30", "ultimo_turno": "18:30"}
         for d in ("lunes", "martes", "miercoles", "jueves", "viernes", "sabado")}


def h(hhmm: str, dia: date = MIE) -> datetime:
    return datetime.combine(dia, time.fromisoformat(hhmm), tzinfo=TZ)


def _config(**cambios: Any):
    datos: dict[str, Any] = {
        "zona_horaria": "America/Argentina/Buenos_Aires", "fecha_implementacion": "2026-12-01",
        "modo_solo_lectura": False, "calendario_id": "cal-prueba", "password_local": "x", "semanas_libre_adelante": 1,
        "empleadas": [
            {"id": 1, "nombre": "Lara", "color_id": LARA, "bloque_habitual_min": 90,
             "horarios_por_dia": {"miercoles": {"inicio": "15:00", "fin": "19:30"}}},
            {"id": 2, "nombre": "Nati", "color_id": NATI, "bloque_habitual_min": 60,
             "horarios_por_dia": {"miercoles": {"inicio": "09:00", "fin": "21:00"},
                                  "domingo": {"inicio": "10:00", "fin": "13:00"}}},
        ],
        "horario_local": {**TODOS, "domingo": None},
    }
    datos.update(cambios)
    return cargar_config_desde_dict(datos)


@pytest.fixture
def repo(tmp_path):
    conexion = conectar(tmp_path / "turnos.db")
    r = Repositorio(conexion, TZ)
    r.sincronizar_empleadas(_config().empleadas)
    yield r
    conexion.close()


def _inicios(repo, cfg, empleada: int, dia: date = MIE, dur: int = 60) -> list[str]:
    sugeridos, otros = opciones_de_horario(repo, cfg, empleada, dia, dur, AHORA)
    return sorted({s["inicio"] for s in sugeridos} | {o["inicio"] for o in otros})


def test_solo_se_ofrece_dentro_del_horario_del_local(repo):
    cfg = _config()
    sugeridos, _ = opciones_de_horario(repo, cfg, 2, MIE, 60, AHORA)
    assert sugeridos[0]["inicio"] == "10:00"  # Nati llega a las 9, pero el local abre a las 10
    inicios = _inicios(repo, cfg, 2)
    assert inicios[0] == "10:00" and inicios[-1] == "18:30"
    assert _inicios(repo, cfg, 2, DOM) == []  # el domingo no abre
    sin_cargar = _config(horario_local=None)
    assert _inicios(repo, sin_cargar, 2)[0] == "09:00"  # sin horario del local, como antes


def test_avisos_de_sobreturno_por_el_horario_del_local(repo):
    cfg = _config()

    def avisos(inicio: datetime, minutos: int, empleada: int = 2) -> list[str]:
        return revisar_turno(repo, cfg, clienta_id=None, empleada_id=empleada, inicio=inicio,
                             fin=inicio + timedelta(minutes=minutos))

    assert avisos(h("09:00"), 60) == ["Es sobreturno: el local abre a las 10:00."]
    assert avisos(h("19:00"), 60) == ["Es sobreturno: el último turno se da a las 18:30.",
                                      "Es sobreturno: el local cierra a las 19:30."]
    # Termina después del cierre: es sobreturno aunque Lara también se vaya a las 19:30 (eso no suma aviso).
    assert avisos(h("18:30"), 90, empleada=1) == ["Es sobreturno: el local cierra a las 19:30."]
    assert avisos(h("10:00", DOM), 60) == ["Es sobreturno: el local no abre los domingos."]
    assert avisos(h("11:00"), 60) == []


def test_el_horario_de_la_empleada_no_es_sobreturno(repo):
    cfg = _config()

    def avisos(inicio: datetime, minutos: int, empleada: int = 1) -> list[str]:
        return revisar_turno(repo, cfg, clienta_id=None, empleada_id=empleada, inicio=inicio,
                             fin=inicio + timedelta(minutes=minutos))

    # Con el local abierto, que Lara no trabaje a esa hora se avisa sin decir sobreturno.
    assert avisos(h("11:00"), 60) == ["Lara no trabaja a esa hora: el miércoles está de 15:00 a 19:30."]
    assert avisos(h("11:00", date(2026, 12, 3)), 60) == ["Lara no trabaja los jueves."]
    # Fuera del horario del local es sobreturno, y si Lara no está cuando llega la clienta también se avisa.
    assert avisos(h("09:00"), 60) == ["Es sobreturno: el local abre a las 10:00.",
                                      "Lara no trabaja a esa hora: el miércoles está de 15:00 a 19:30."]
    # Un día que el local no abre todo es sobreturno: el horario de cada una no suma nada.
    assert avisos(h("11:00", DOM), 60) == ["Es sobreturno: el local no abre los domingos."]


def test_un_feriado_cierra_el_dia(repo):
    cfg = _config(dias_cerrados=[{"id": "n1", "desde": "2026-12-02", "hasta": "2026-12-02", "motivo": "Navidad"}])
    assert motivo_cerrado(cfg, MIE) == "el 2/12 el local está cerrado (Navidad)"
    assert _inicios(repo, cfg, 2) == []
    dia = armar_dia(repo, cfg, MIE, AHORA)
    assert dia.cerrado == "el 2/12 el local está cerrado (Navidad)"
    assert [b for b in dia.bloques if b.tipo != "bloqueo"] == []
    # El bloqueo «FERIADO» que queda en el Calendar no repite el aviso.
    repo.insertar_bloqueo(Bloqueo(h("00:00"), h("00:00", MIE + timedelta(days=1)), None, evento_google_id="f1",
                                  motivo="FERIADO - Navidad"), "FERIADO - Navidad", None)
    repo.commit()
    assert revisar_turno(repo, cfg, clienta_id=None, empleada_id=2, inicio=h("11:00"), fin=h("12:00")) == [
        "Es sobreturno: el 2/12 el local está cerrado (Navidad)."]


def test_la_vista_del_dia_va_del_horario_del_local():
    cfg = _config(horario_local={**TODOS, "miercoles": {"abre": "13:30", "cierra": "20:15", "ultimo_turno": "19:00"}})
    from turnos.local import rango_de_la_vista
    assert rango_de_la_vista(cfg, MIE) == (time(13), time(21))
    assert rango_de_la_vista(_config(horario_local=None), MIE) == (time(9), time(19, 30))


def test_la_sincronizacion_respeta_el_horario_y_los_feriados(tmp_path, servicio_falso):
    conexion = conectar(tmp_path / "s.db")
    repo = Repositorio(conexion, TZ)
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False)

    def libres_de_nati() -> list[str]:
        return sorted(datetime.fromisoformat(e["start"]["dateTime"]).astimezone(TZ).strftime("%H:%M")
                      for e in servicio_falso.eventos_activos()
                      if e["summary"] == "LIBRE" and e.get("colorId") == NATI
                      and datetime.fromisoformat(e["start"]["dateTime"]).date() == MIE)

    Sincronizador(repo, cliente, _config()).sincronizar(AHORA)
    assert libres_de_nati() == ["10:00", "11:00", "12:00", "13:00", "14:00", "15:00", "16:00", "17:00", "18:00"]
    feriado = _config(dias_cerrados=[{"id": "n1", "desde": "2026-12-02", "motivo": "Navidad"}])
    Sincronizador(repo, cliente, feriado).sincronizar(AHORA + timedelta(minutes=1))
    assert libres_de_nati() == []  # los que estaban se sacan
    conexion.close()


def test_horario_propuesto_y_formulario():
    cfg = _config(horario_local=None)
    sugerido = horario_sugerido(cfg)
    assert sugerido[2] == HorarioLocal(time(9), time(21), time(18, 30))  # miércoles: de 9 (Nati) a 21 (Nati)
    assert sugerido[6] == HorarioLocal(time(10), time(13), time(12))  # domingo cierra 13: último turno 12
    assert sugerido[0] is None  # el lunes no atiende nadie
    escrito = {i: ("9", "1930", "18.30", False) for i in range(6)} | {6: ("", "", "", True)}
    horario = leer_horario_local(escrito)
    assert horario[0] == HorarioLocal(time(9), time(19, 30), time(18, 30)) and horario[6] is None
    from turnos.local import DatosLocalInvalidosError
    with pytest.raises(DatosLocalInvalidosError) as exc:
        leer_horario_local({**escrito, 1: ("10", "9", "9", False), 2: ("", "", "", False)})
    assert set(exc.value.errores) == {"dia1", "dia2"}
    with pytest.raises(DatosLocalInvalidosError, match="al menos un día"):
        leer_horario_local({i: ("", "", "", True) for i in range(7)})


def test_config_guarda_el_horario_y_los_dias_cerrados(tmp_path: Path):
    cfg = _config(dias_cerrados=[{"id": "v1", "desde": "2027-01-10", "hasta": "2027-01-20", "motivo": "Vacaciones",
                                  "feriado": False, "evento_google_id": "ev1"}])
    ruta = tmp_path / "config.json"
    guardar_config(cfg, ruta)
    leido = cargar_config(ruta)
    assert leido.horario_local == cfg.horario_local and leido.horario_local[6] is None
    [d] = leido.dias_cerrados
    assert (d.desde, d.hasta, d.motivo, d.feriado, d.evento_google_id) == (
        date(2027, 1, 10), date(2027, 1, 20), "Vacaciones", False, "ev1")
