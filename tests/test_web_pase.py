"""Pantalla «Pase al local» (Nosotras): estado, plan, fijar la fecha y migrar desde la pantalla."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from turnos.calendario_google import ClienteCalendar
from turnos.config import cargar_config
from turnos.web import crear_app

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
CLAVE = "clave-del-local"
SEMANAL = "RRULE:FREQ=WEEKLY;BYDAY=WE"
CONFIG = {
    "zona_horaria": "America/Argentina/Buenos_Aires",
    "fecha_implementacion": "2026-11-01",
    "modo_solo_lectura": True,
    "calendario_id": "cal-prueba",
    "password_local": CLAVE,
    "semanas_de_libre": 2,
    "empleadas": [{"id": 1, "nombre": "Lara", "color_id": "4", "bloque_habitual_min": 90,
                   "horarios_por_dia": {"miercoles": {"inicio": "15:00", "fin": "19:30"}}}],
}


@pytest.fixture
def ruta_config(tmp_path):
    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps(CONFIG), encoding="utf-8")
    return ruta


def _app(tmp_path, ruta_config, servicio_falso, *, con_escritura=True):
    lectura = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=True)
    escritura = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False)
    app = crear_app(cargar_config(ruta_config), tmp_path / "datos" / "turnos.db", clave_secreta="pruebas",
                    ruta_config=ruta_config, fabrica_cliente=lambda: lectura,
                    fabrica_cliente_escritura=(lambda _cfg: escritura) if con_escritura else None)
    app.config["TESTING"] = True
    cliente = app.test_client()
    cliente.get("/ingresar")
    cliente.post("/ingresar", data={"password": CLAVE, "csrf": _csrf(cliente)})
    return app, cliente


def _csrf(cliente) -> str:
    with cliente.session_transaction() as sesion:
        return sesion["csrf"]


def _texto(respuesta) -> str:
    return respuesta.get_data(as_text=True)


def _serie(servicio) -> None:
    def hora(dia: date, hhmm: str) -> datetime:
        return datetime.combine(dia, time.fromisoformat(hhmm), tzinfo=TZ)

    primer = datetime.now(TZ).date() + timedelta(days=(2 - datetime.now(TZ).weekday()) % 7 or 7)
    servicio.agregar_evento(id="libre1", summary="LIBRE", recurrence=[SEMANAL], colorId="4",
                            start={"dateTime": hora(primer, "15:00").isoformat()},
                            end={"dateTime": hora(primer, "16:30").isoformat()})
    for i in range(3):
        dia = primer + timedelta(weeks=i)
        inicio = hora(dia, "15:00")
        servicio.agregar_evento(
            id=f"libre1_{inicio.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}", summary="LIBRE", colorId="4",
            recurringEventId="libre1", start={"dateTime": inicio.isoformat()},
            end={"dateTime": hora(dia, "16:30").isoformat()}, originalStartTime={"dateTime": inicio.isoformat()})


def test_la_pestana_muestra_como_estamos_y_los_pasos(tmp_path, ruta_config, servicio_falso):
    _app_, navegador = _app(tmp_path, ruta_config, servicio_falso)
    texto = _texto(navegador.get("/nosotras/pase"))
    assert ">Pase al local</a>" in texto and "Cómo estamos" in texto
    assert "El horario del local" in texto and "Falta guardarlo en Avanzados." in texto
    assert "Modo solo lectura" in texto
    assert "Paso 1" in texto and "Paso 2" in texto and "Paso 3" in texto
    # Sin fecha fijada todavía no se ofrece migrar.
    assert "Migrar y habilitar la escritura</button>" not in texto
    assert "Todavía no se puede: primero el paso 2" in texto


def test_con_las_empleadas_de_ejemplo_no_se_puede_fijar_la_fecha(tmp_path, ruta_config, servicio_falso):
    datos = json.loads(ruta_config.read_text(encoding="utf-8"))
    ruta_config.write_text(json.dumps(datos | {"empleadas": [{**datos["empleadas"][0], "nombre": "EmpleadaUno"}]}),
                           encoding="utf-8")
    _a, navegador = _app(tmp_path, ruta_config, servicio_falso)
    texto = _texto(navegador.get("/nosotras/pase"))
    assert "Siguen las de ejemplo (EmpleadaUno)" in texto
    assert "Fijar la fecha</button>" not in texto


def test_fijar_la_fecha_pide_confirmar_y_deja_la_copia(tmp_path, ruta_config, servicio_falso):
    _app_, navegador = _app(tmp_path, ruta_config, servicio_falso)
    texto = _texto(navegador.get("/nosotras/pase"))
    assert 'name="confirmo"' in texto and "Fijar la fecha</button>" in texto
    hoy = datetime.now(TZ).date()
    sin_marcar = navegador.post("/nosotras/pase/fecha", data={"fecha": hoy.isoformat(), "csrf": _csrf(navegador)},
                                follow_redirects=True)
    assert "Marcá que entendés qué se reinicia" in _texto(sin_marcar)
    assert cargar_config(ruta_config).fecha_implementacion.isoformat() == "2026-11-01"

    respuesta = navegador.post("/nosotras/pase/fecha", data={
        "fecha": hoy.isoformat(), "confirmo": "1", "csrf": _csrf(navegador)}, follow_redirects=True)
    texto = _texto(respuesta)
    assert "Listo: el sistema se usa desde el" in texto and "copia de la base" in texto
    assert cargar_config(ruta_config).fecha_implementacion == hoy
    assert len(list((tmp_path / "datos" / "copias").glob("turnos-*.db"))) == 1
    assert "Ya está fijada desde el" in texto and "Migrar y habilitar la escritura</button>" in texto

    mala = navegador.post("/nosotras/pase/fecha", data={
        "fecha": (hoy - timedelta(days=2)).isoformat(), "confirmo": "1", "csrf": _csrf(navegador)},
        follow_redirects=True)
    assert "ya pasó" in _texto(mala)


def test_ver_el_plan_no_escribe_y_migrar_corre_en_segundo_plano(tmp_path, ruta_config, servicio_falso):
    app, navegador = _app(tmp_path, ruta_config, servicio_falso)
    _serie(servicio_falso)
    hoy = datetime.now(TZ).date()
    navegador.post("/nosotras/pase/fecha", data={"fecha": hoy.isoformat(), "confirmo": "1", "csrf": _csrf(navegador)})

    plan = navegador.post("/nosotras/pase/plan", data={"csrf": _csrf(navegador)})
    assert plan.status_code == 200 and "Series LIBRE que se cortan (1)" in _texto(plan)
    assert not [ll for ll in servicio_falso.llamadas if ll["metodo"] in ("events.insert", "events.patch", "events.delete")]

    sin_marcar = navegador.post("/nosotras/pase/migrar", data={"csrf": _csrf(navegador)}, follow_redirects=True)
    assert "Marcá que revisaste el plan" in _texto(sin_marcar)
    assert cargar_config(ruta_config).modo_solo_lectura

    navegador.post("/nosotras/pase/migrar", data={"confirmo": "1", "csrf": _csrf(navegador)})
    app.extensions["trabajo_pase"].esperar()
    assert not cargar_config(ruta_config).modo_solo_lectura
    assert servicio_falso.eventos["libre1"]["status"] == "cancelled"  # la serie empezaba después del corte: se borra
    texto = _texto(navegador.get("/nosotras/pase"))
    assert "Terminó." in texto and "Listo: el sistema ya escribe en el Calendar." in texto
    assert "No hay nada más para hacer acá." in texto and "Paso 1" not in texto


def test_sin_forma_de_escribir_no_ofrece_migrar(tmp_path, ruta_config, servicio_falso):
    _a, navegador = _app(tmp_path, ruta_config, servicio_falso, con_escritura=False)
    navegador.post("/nosotras/pase/fecha", data={"fecha": datetime.now(TZ).date().isoformat(), "confirmo": "1",
                                                 "csrf": _csrf(navegador)})
    texto = _texto(navegador.get("/nosotras/pase"))
    assert "Migrar y habilitar la escritura</button>" not in texto
    respuesta = navegador.post("/nosotras/pase/migrar", data={"confirmo": "1", "csrf": _csrf(navegador)},
                               follow_redirects=True)
    assert "no tiene cómo escribir" in _texto(respuesta)
