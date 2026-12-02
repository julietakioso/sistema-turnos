"""Pestaña Agenda: ver el día, pedir horarios, agendar (con avisos) y alta rápida de clienta."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from turnos.base_datos import conectar
from turnos.calendario_google import ClienteCalendar
from turnos.clientas import guardar_clienta
from turnos.config import cargar_config
from turnos.repositorio import ORIGEN_SISTEMA, Repositorio
from turnos.web import crear_app

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
CONTRASENA = "clave-del-local"
TODOS_LOS_DIAS = {d: {"inicio": "09:00", "fin": "19:00"}
                  for d in ("lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo")}
CONFIG = {
    "zona_horaria": "America/Argentina/Buenos_Aires",
    "fecha_implementacion": "2026-01-01",
    "modo_solo_lectura": False,
    "calendario_id": "cal-prueba",
    "password_local": CONTRASENA,
    "empleadas": [
        {"id": 1, "nombre": "Lara", "color_id": "4", "bloque_habitual_min": 60, "horarios_por_dia": TODOS_LOS_DIAS},
        {"id": 2, "nombre": "Nati", "color_id": "2", "bloque_habitual_min": 90,
         "horarios_por_dia": {"lunes": {"inicio": "14:00", "fin": "19:00"}}},
    ],
}
FECHA = (datetime.now(TZ) + timedelta(days=3)).date()


@pytest.fixture
def entorno(tmp_path, servicio_falso):
    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps(CONFIG), encoding="utf-8")
    app = crear_app(cargar_config(ruta), tmp_path / "turnos.db", clave_secreta="pruebas", ruta_config=ruta,
                    fabrica_cliente=lambda: ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False))
    app.config["TESTING"] = True
    navegador = app.test_client()
    navegador.get("/ingresar")
    assert navegador.post("/ingresar", data={"password": CONTRASENA, "csrf": _csrf(navegador)}).headers["Location"] == "/agenda"
    conexion = conectar(tmp_path / "turnos.db")
    ana = guardar_clienta(conexion, nombre="Ana", apellido="Ruiz", telefono="1122334455")
    yield {"navegador": navegador, "servicio": servicio_falso, "repo": Repositorio(conexion, TZ), "ana": ana, "ruta": ruta}
    conexion.close()


def _csrf(navegador) -> str:
    with navegador.session_transaction() as sesion:
        return sesion["csrf"]


def _texto(respuesta) -> str:
    return respuesta.get_data(as_text=True)


def _agendar(e, **campos):
    datos = {"fecha": FECHA.isoformat(), "clienta_id": str(e["ana"].id), "clienta_nombre": "Ana Ruiz",
             "empleada": "1", "dur": "60", "inicio": "10:00", **campos, "csrf": _csrf(e["navegador"])}
    return e["navegador"].post("/agenda/turno", data=datos)


def test_la_agenda_es_la_pantalla_principal(entorno):
    texto = _texto(entorno["navegador"].get("/"  , follow_redirects=True))
    assert '<a href="/agenda" class="pestana activa"' in texto
    assert "Hoy, " in texto and "Elegí empleada y duración" in texto
    assert '"nombre": "Ana Ruiz"' in texto  # para las sugerencias de clienta


def test_vista_del_dia_muestra_libre_y_el_horario_de_cada_una(entorno):
    texto = _texto(entorno["navegador"].get(f"/agenda?fecha={FECHA.isoformat()}"))
    assert "evento libre" in texto and "9:00–10:00" in texto
    assert "9:00–19:00" in texto  # horario de Lara ese día, al lado de su nombre
    nati_atiende = FECHA.weekday() == 0
    assert ("14:00–19:00" in texto) == nati_atiende and ("No atiende" in texto) != nati_atiende


def test_pedir_horarios(entorno):
    r = entorno["navegador"].get(f"/agenda/horarios?empleada=1&fecha={FECHA.isoformat()}&dur=60").get_json()
    assert r["sugeridos"][0] == {"inicio": "09:00", "fin": "10:00", "hueco": False}
    assert r["otros"][0]["inicio"] == "09:15"
    assert entorno["navegador"].get(f"/agenda/horarios?empleada=9&fecha={FECHA.isoformat()}&dur=60").status_code == 400


def test_agendar_un_turno(entorno):
    respuesta = _agendar(entorno)
    assert respuesta.status_code == 302 and f"fecha={FECHA.isoformat()}" in respuesta.headers["Location"]
    [evento] = entorno["servicio"].eventos_activos()
    assert evento["summary"] == "Ana Ruiz - Lara"
    [g] = entorno["repo"].turnos_con_evento().values()
    assert (g.turno.clienta_id, g.origen) == (entorno["ana"].id, ORIGEN_SISTEMA)
    texto = _texto(entorno["navegador"].get(respuesta.headers["Location"]))
    assert "Turno agendado: Ana Ruiz con Lara" in texto and "de 10:00 a 11:00." in texto
    assert "evento turno" in texto and "nuevo" in texto


def test_avisos_y_agendar_igual(entorno):
    _agendar(entorno)
    bea = str(guardar_clienta(entorno["repo"].conexion, nombre="Bea", apellido="Sosa", telefono=None).id)
    respuesta = _agendar(entorno, inicio="10:30", manual="1", clienta_id=bea)
    texto = _texto(respuesta)
    assert respuesta.status_code == 409
    assert "Antes de agendar" in texto and "se pisan 30 min, de 10:30 a 11:00" in texto and "Agendar igual" in texto
    assert len(entorno["servicio"].eventos_activos()) == 1
    assert _agendar(entorno, inicio="10:30", manual="1", confirmar="1", clienta_id=bea).status_code == 302
    assert len(entorno["servicio"].eventos_activos()) == 2


def test_errores_se_explican_sin_agendar(entorno):
    texto = _texto(_agendar(entorno, clienta_id=""))
    assert "Elegí una clienta" in texto
    assert _agendar(entorno, inicio="").status_code == 422
    assert entorno["servicio"].eventos_activos() == []


def test_en_solo_lectura_se_ve_pero_no_se_agenda(entorno):
    datos = {**CONFIG, "modo_solo_lectura": True}
    entorno["ruta"].write_text(json.dumps(datos), encoding="utf-8")
    assert "modo solo lectura" in _texto(entorno["navegador"].get("/agenda"))


def test_alta_rapida_de_clienta(entorno):
    navegador = entorno["navegador"]
    r = navegador.post("/clientas/rapida", data={"nombre": "carla", "apellido": "gómez", "telefono": "11 5566 7788",
                                                  "csrf": _csrf(navegador)})
    assert r.status_code == 200 and r.get_json()["nombre"] == "Carla Gómez"
    r = navegador.post("/clientas/rapida", data={"nombre": "Otra", "apellido": "Persona", "telefono": "1122334455",
                                                  "csrf": _csrf(navegador)})
    assert r.status_code == 422 and r.get_json()["duplicada"]["nombre"] == "Ana Ruiz"
    assert navegador.post("/clientas/rapida", data={"nombre": "Sin", "apellido": "Token"}).status_code == 400


def test_el_panel_muestra_lo_que_hay_para_revisar(entorno):
    from turnos.modelos import MotivoVerificacion, Turno
    repo = entorno["repo"]
    repo.sincronizar_empleadas(cargar_config(entorno["ruta"]).empleadas)
    inicio = datetime.combine(FECHA, datetime.min.time(), tzinfo=TZ).replace(hour=12)
    g = repo.insertar_turno(Turno(inicio, inicio + timedelta(hours=1), empleada_id=1, evento_google_id="x1"),
                            "Pepa Pig", "4", "calendar")
    repo.crear_verificacion(MotivoVerificacion.NOMBRE_DESCONOCIDO, inicio, turno_ids=[g.turno.id], titulo_original="Pepa Pig")
    repo.commit()
    texto = _texto(entorno["navegador"].get("/agenda"))
    assert "clienta que no está en la lista" in texto and "Pepa Pig" in texto and "Ver en el día" in texto



def test_servicio_opcional_va_en_el_titulo(entorno):
    assert _agendar(entorno, servicio="  Uñas  ").status_code == 302
    [evento] = entorno["servicio"].eventos_activos()
    assert evento["summary"] == "Ana Ruiz - Uñas - Lara"
    assert "sin guiones" in _texto(_agendar(entorno, inicio="12:00", servicio="Uñas - pies"))
