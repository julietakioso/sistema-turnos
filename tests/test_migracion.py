"""Migración única de LIBRE repetidos a LIBRE sueltos (RF8)."""

from __future__ import annotations

import io
import json
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from turnos.base_datos import conectar
from turnos.calendario_google import ClienteCalendar, EventoNoEncontradoError
from turnos.cli_google import main as main_google
from turnos.config import cargar_config_desde_dict
from turnos.migracion import MigracionDetenida, id_copia, migrar, planificar, reglas_cortadas
from turnos.proceso_sync import tomar_turno
from turnos.repositorio import Repositorio
from turnos.sesion_google import ErrorGoogle
from turnos.sincronizacion import Sincronizador

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
AHORA = datetime(2026, 12, 1, 15, 30, tzinfo=TZ)  # martes
SEMANAL = "RRULE:FREQ=WEEKLY;BYDAY=WE"

CONFIG = {
    "zona_horaria": "America/Argentina/Buenos_Aires",
    "fecha_implementacion": "2026-12-01",
    "modo_solo_lectura": False,
    "calendario_id": "cal-prueba",
    "password_local": "x",
    "semanas_de_libre": 2,
    "empleadas": [{"id": 1, "nombre": "Lara", "color_id": "4", "bloque_habitual_min": 90,
                   "horarios_por_dia": {"miercoles": {"inicio": "15:00", "fin": "19:30"}}}],
}


def _hora(dia: date, hhmm: str) -> datetime:
    return datetime.combine(dia, time.fromisoformat(hhmm), tzinfo=TZ)


def agregar_serie(servicio, serie_id: str, primer_dia: date, semanas: int, titulo: str = "LIBRE",
                  color: str | None = "4", desde: str = "15:00", hasta: str = "16:30",
                  sobreescritas: dict[date, str] | None = None) -> list[str]:
    """Una serie semanal como la guarda Google: el evento base y sus ocurrencias ya expandidas."""
    extra = {"colorId": color} if color else {}
    servicio.agregar_evento(id=serie_id, summary=titulo, recurrence=[SEMANAL], **extra,
                            start={"dateTime": _hora(primer_dia, desde).isoformat()},
                            end={"dateTime": _hora(primer_dia, hasta).isoformat()})
    ids = []
    for i in range(semanas):
        dia = primer_dia + timedelta(weeks=i)
        inicio = _hora(dia, desde)
        ocurrencia_id = f"{serie_id}_{inicio.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}"
        servicio.agregar_evento(id=ocurrencia_id, summary=(sobreescritas or {}).get(dia, titulo), **extra,
                                recurringEventId=serie_id, start={"dateTime": inicio.isoformat()},
                                end={"dateTime": _hora(dia, hasta).isoformat()},
                                originalStartTime={"dateTime": inicio.isoformat()})
        ids.append(ocurrencia_id)
    return ids


@pytest.fixture
def config():
    return cargar_config_desde_dict(CONFIG)


@pytest.fixture
def serie(servicio_falso):
    """LIBRE de Lara los miércoles desde el 4/11 (pasado); el 9/12 ya lo ocupó Ana Ruiz."""
    return agregar_serie(servicio_falso, "libre1", date(2026, 11, 4), 8,
                         sobreescritas={date(2026, 12, 9): "Ana Ruiz"})


def _activas(servicio, **filtro: Any) -> list[dict[str, Any]]:
    return [e for e in servicio.eventos_activos() if all(e.get(k) == v for k, v in filtro.items())]


def test_reglas_cortadas_terminan_justo_antes_del_corte():
    assert reglas_cortadas((SEMANAL,), AHORA) == ["RRULE:FREQ=WEEKLY;BYDAY=WE;UNTIL=20261201T182959Z"]
    assert reglas_cortadas(("RRULE:FREQ=WEEKLY;COUNT=10",), AHORA) == ["RRULE:FREQ=WEEKLY;UNTIL=20261201T182959Z"]
    ya_termina = "RRULE:FREQ=WEEKLY;UNTIL=20261115T000000Z"
    assert reglas_cortadas((ya_termina,), AHORA) == [ya_termina]  # no se alarga
    assert reglas_cortadas(("EXDATE:20261111T180000Z", SEMANAL), AHORA)[0] == "EXDATE:20261111T180000Z"


def test_el_plan_no_escribe_y_separa_lo_que_no_se_toca(servicio_falso, cliente, config, serie):
    agregar_serie(servicio_falso, "libre2", date(2026, 11, 5), 6, color=None)  # LIBRE sin empleada
    agregar_serie(servicio_falso, "yoga", date(2026, 11, 2), 6, titulo="Clase de yoga", color=None)
    plan = planificar(cliente, config, AHORA)
    [s] = plan.series
    assert s.id == "libre1" and s.empleada.nombre == "Lara"
    assert [o.inicio.day for o in s.libres] == [2, 16, 23] and [o.titulo for o in plan.copias] == ["Ana Ruiz"]
    assert [x.id for x in plan.sin_empleada] == ["libre2"]
    assert [ll for ll in servicio_falso.llamadas if ll["metodo"] in ("events.insert", "events.patch", "events.delete")] == []


def test_migrar_copia_corta_la_serie_y_despues_se_crean_libre_sueltos(servicio_falso, cliente, config, serie, tmp_path):
    plan = planificar(cliente, config, AHORA)
    r = migrar(cliente, config, plan)
    ocupada = serie[5]  # 9/12
    copia = servicio_falso.eventos[id_copia(ocupada)]
    assert r.copias == {ocupada: copia["id"]} and (r.series_cortadas, r.series_borradas) == (1, 0)
    assert (copia["summary"], copia["colorId"], copia["start"]["dateTime"][:16]) == ("Ana Ruiz", "4", "2026-12-09T15:00")
    assert "recurringEventId" not in copia
    assert servicio_falso.eventos["libre1"]["recurrence"] == ["RRULE:FREQ=WEEKLY;BYDAY=WE;UNTIL=20261201T182959Z"]
    assert all(servicio_falso.eventos[i]["status"] == "cancelled" for i in serie[4:])  # desde el corte
    assert all(servicio_falso.eventos[i]["status"] == "confirmed" for i in serie[:4])  # el pasado no se toca

    repo = Repositorio(conectar(tmp_path / "turnos.db"), TZ)
    pasada = Sincronizador(repo, cliente, config).sincronizar(AHORA)
    assert pasada.avisos == [] and pasada.libres_creados == 5  # 3 el 2/12 y 2 el 9/12 (Ana ocupa 15:00)
    assert [t.titulo for t in repo.turnos_con_evento().values()] == ["Ana Ruiz - Lara"]  # y la normaliza (RF15)


def test_la_base_queda_ligada_a_la_copia(servicio_falso, cliente, config, serie, tmp_path):
    repo = Repositorio(conectar(tmp_path / "turnos.db"), TZ)
    antes = Sincronizador(repo, cliente, config).sincronizar(AHORA)  # registra el turno sobre la serie
    assert antes.turnos_nuevos == 1 and antes.libres_creados == 0 and "sin migrar" in antes.avisos[0]
    migrar(cliente, config, planificar(cliente, config, AHORA), repo)
    [turno] = repo.turnos_con_evento().values()
    assert turno.turno.evento_google_id == id_copia(serie[5])
    despues = Sincronizador(repo, cliente, config).sincronizar(AHORA + timedelta(seconds=15))
    assert (despues.turnos_nuevos, despues.turnos_cancelados) == (0, 0)


def test_si_falta_una_copia_no_corta_ninguna_serie(servicio_falso, cliente, config, serie, monkeypatch):
    original = cliente.obtener_evento

    def sin_copia(evento_id):
        if evento_id.startswith("mig"):
            raise EventoNoEncontradoError("no está")
        return original(evento_id)

    monkeypatch.setattr(cliente, "obtener_evento", sin_copia)
    with pytest.raises(MigracionDetenida, match="No se cortó ninguna serie"):
        migrar(cliente, config, planificar(cliente, config, AHORA))
    assert servicio_falso.eventos["libre1"]["recurrence"] == [SEMANAL]
    assert servicio_falso.eventos[serie[5]]["status"] == "confirmed"


def test_volver_a_correr_no_duplica_las_copias(servicio_falso, cliente, config, serie, monkeypatch):
    def corte_que_falla(*_a, **_k):
        raise ErrorGoogle("se cortó internet")

    monkeypatch.setattr(cliente, "cambiar_recurrencia", corte_que_falla)
    with pytest.raises(ErrorGoogle):
        migrar(cliente, config, planificar(cliente, config, AHORA))
    monkeypatch.undo()
    migrar(cliente, config, planificar(cliente, config, AHORA))
    assert len(_activas(servicio_falso, summary="Ana Ruiz")) == 1
    assert planificar(cliente, config, AHORA).series == []  # ya no queda nada para migrar


def test_serie_que_empieza_despues_del_corte_se_borra_entera(servicio_falso, cliente, config):
    ids = agregar_serie(servicio_falso, "nueva", date(2026, 12, 9), 3)
    r = migrar(cliente, config, planificar(cliente, config, AHORA))
    assert r.series_borradas == 1 and servicio_falso.eventos["nueva"]["status"] == "cancelled"
    assert all(servicio_falso.eventos[i]["status"] == "cancelled" for i in ids)


def test_serie_sin_color_con_una_repeticion_de_color_se_migra(servicio_falso, cliente, config):
    # Se le cambió el color a una sola repetición («este evento»): la serie quedó sin color y la repetición
    # con el de Lara. La sincronización la ve como LIBRE de Lara sin migrar, así que la migración también
    # la toma (si no, el cartel no se iba nunca).
    [ocurrencia] = agregar_serie(servicio_falso, "suelta", date(2026, 12, 4), 1, titulo="Turno libre", color=None,
                                 desde="11:00", hasta="12:00")
    servicio_falso.eventos[ocurrencia]["colorId"] = "4"
    plan = planificar(cliente, config, AHORA)
    [s] = plan.series
    assert s.empleada.nombre == "Lara" and s.por_las_repeticiones and plan.sin_empleada == []
    # Lara no trabaja los viernes: es un «ese día voy a estar». No se pierde: queda como evento suelto.
    assert [o.id for o in s.fuera_de_horario] == [ocurrencia] and s.libres == []
    r = migrar(cliente, config, plan)
    assert r.series_borradas == 1  # empezaba después del corte
    [copia] = servicio_falso.eventos_activos()
    assert (copia["summary"], copia["colorId"], copia["start"]["dateTime"][:16]) == ("Turno libre", "4", "2026-12-04T11:00")
    assert "recurringEventId" not in copia


def test_serie_fuera_de_horario_se_copia_solo_en_las_semanas_de_libre(servicio_falso, cliente, config):
    # «Turno libre» de Lara todos los viernes (no trabaja los viernes): las de las próximas 2 semanas quedan
    # sueltas para revisar; las de más adelante no, y el plan sugiere agregar el día a su horario.
    agregar_serie(servicio_falso, "viernes", date(2026, 12, 4), 8, titulo="Turno libre", desde="10:00", hasta="12:00")
    plan = planificar(cliente, config, AHORA)
    [s] = plan.series
    assert [o.inicio.day for o in s.fuera_de_horario] == [4, 11] and s.fuera_de_horario_lejos == 6
    salida = io.StringIO()
    from turnos.cli_google import _imprimir_plan
    _imprimir_plan(plan, config, salida)
    texto = salida.getvalue()
    assert "LIBRE fuera del horario de la empleada que pasan a ser eventos sueltos (2)" in texto
    assert "Si trabaja ese día todas las semanas, agregalo a su horario en Nosotras." in texto


def test_serie_sin_color_en_ningun_lado_no_se_toca(servicio_falso, cliente, config):
    agregar_serie(servicio_falso, "nadie", date(2026, 12, 4), 2, titulo="Turno libre", color=None)
    plan = planificar(cliente, config, AHORA)
    assert plan.series == [] and [x.id for x in plan.sin_empleada] == ["nadie"]


def test_ocurrencias_que_quedan_colgadas_se_limpian(servicio_falso, cliente, config, serie):
    servicio_falso.conservar_excepciones = True  # Google dejó la ocurrencia ocupada después del corte
    r = migrar(cliente, config, planificar(cliente, config, AHORA))
    assert r.ocurrencias_limpiadas == 1 and servicio_falso.eventos[serie[5]]["status"] == "cancelled"
    assert len(_activas(servicio_falso, summary="Ana Ruiz")) == 1  # queda solo la copia


# ------------------------------------------------------------------ consola
def _proximo_miercoles() -> date:
    hoy = date.today()
    return hoy + timedelta(days=(2 - hoy.weekday()) % 7 or 7)


def _preparar_consola(tmp_path, servicio, **cambios):
    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps({**CONFIG, **cambios}), encoding="utf-8")
    primero = _proximo_miercoles() - timedelta(weeks=3)
    agregar_serie(servicio, "libre1", primero, 6, sobreescritas={_proximo_miercoles(): "Ana Ruiz"})
    cliente = ClienteCalendar(servicio, "cal-prueba", TZ, solo_lectura=cambios.get("modo_solo_lectura", False))
    return str(ruta), (lambda _c, _b: cliente)


def test_consola_muestra_el_plan_y_si_no_se_confirma_no_cambia_nada(tmp_path, servicio_falso):
    ruta, fabrica = _preparar_consola(tmp_path, servicio_falso)
    salida = io.StringIO()
    codigo = main_google(["migrar-libres", "--config", ruta], fabrica_cliente=fabrica, salida=salida,
                         confirmar=lambda _p: "n")
    texto = salida.getvalue()
    assert codigo == 1 and "Series LIBRE que se cortan (1)" in texto and "Ana Ruiz" in texto
    assert "Cancelado: no se cambió nada." in texto and servicio_falso.llamadas_de("insert") == []


def test_consola_migra_y_crea_los_libre_sueltos(tmp_path, servicio_falso):
    ruta, fabrica = _preparar_consola(tmp_path, servicio_falso)
    salida = io.StringIO()
    codigo = main_google(["migrar-libres", "--config", ruta, "--si"], fabrica_cliente=fabrica, salida=salida)
    texto = salida.getvalue()
    assert codigo == 0 and "1 turnos copiados" in texto and "LIBRE sueltos creados:" in texto
    assert servicio_falso.eventos["libre1"]["recurrence"][0].startswith("RRULE:FREQ=WEEKLY;BYDAY=WE;UNTIL=")
    assert "Clientas → Importar del Calendar" in texto  # el paso siguiente: las clientas del último mes


def test_consola_con_series_sin_color_dice_que_no_migro_nada(tmp_path, servicio_falso):
    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps(CONFIG), encoding="utf-8")
    agregar_serie(servicio_falso, "sincolor", _proximo_miercoles() - timedelta(weeks=1), 4, titulo="Turno libre",
                  color=None)
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False)
    salida = io.StringIO()
    codigo = main_google(["migrar-libres", "--config", str(ruta), "--si"], fabrica_cliente=lambda _c, _b: cliente,
                         salida=salida)
    texto = salida.getvalue()
    assert codigo == 0 and "Series LIBRE sin color de ninguna empleada (1): no se tocan." in texto
    assert "No se migró nada: primero hay que ponerles el color de una empleada a esas series." in texto
    assert "No hay LIBRE repetidos para migrar" not in texto
    assert servicio_falso.llamadas_de("patch") == [] and servicio_falso.llamadas_de("delete") == []


def test_consola_no_migra_en_modo_solo_lectura(tmp_path, servicio_falso, capsys):
    ruta, fabrica = _preparar_consola(tmp_path, servicio_falso, modo_solo_lectura=True)
    assert main_google(["migrar-libres", "--config", ruta, "--si"], fabrica_cliente=fabrica) == 1
    assert "modo_solo_lectura" in capsys.readouterr().err


def test_consola_no_migra_con_la_sincronizacion_andando(tmp_path, servicio_falso, capsys):
    ruta, fabrica = _preparar_consola(tmp_path, servicio_falso)
    repo = Repositorio(conectar(tmp_path / "datos" / "turnos.db"), TZ)
    assert tomar_turno(repo, "la-pantalla", datetime.now(TZ))
    assert main_google(["migrar-libres", "--config", ruta, "--si"], fabrica_cliente=fabrica) == 1
    assert "la sincronización está andando" in capsys.readouterr().err


def test_consola_no_migra_con_las_empleadas_de_ejemplo(tmp_path, servicio_falso, capsys):
    empleadas = [{**CONFIG["empleadas"][0], "nombre": "EmpleadaUno"}, *CONFIG["empleadas"][1:]]
    ruta, fabrica = _preparar_consola(tmp_path, servicio_falso, empleadas=empleadas)
    assert main_google(["migrar-libres", "--config", ruta, "--si"], fabrica_cliente=fabrica) == 1
    error = capsys.readouterr().err
    assert "nombres de ejemplo (EmpleadaUno)" in error and "Nosotras" in error
    assert servicio_falso.llamadas_de("insert") == []
