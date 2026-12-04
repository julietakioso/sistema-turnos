"""Botón «Sincronizar» de la barra: una pasada con el Calendar en el momento, sin esperar los 15 s."""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

import turnos.web
from turnos.base_datos import conectar
from turnos.config import cargar_config
from turnos.proceso_sync import CLAVE_AVISOS, ProcesoSync, tomar_turno
from turnos.repositorio import Repositorio
from turnos.sesion_google import SinConexionError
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
    "semanas_libre_adelante": 1,
    "empleadas": [{"id": 1, "nombre": "Lara", "color_id": "4", "bloque_habitual_min": 60,
                   "horarios_por_dia": TODOS_LOS_DIAS}],
}


@pytest.fixture
def entorno(tmp_path, cliente, servicio_falso):
    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps(CONFIG), encoding="utf-8")
    config = cargar_config(ruta)
    base = tmp_path / "turnos.db"
    app = crear_app(config, base, clave_secreta="pruebas", ruta_config=ruta, fabrica_cliente=lambda: cliente)
    app.config["TESTING"] = True
    navegador = app.test_client()
    navegador.get("/ingresar")
    navegador.post("/ingresar", data={"password": CONTRASENA, "csrf": _csrf(navegador)})
    repo = Repositorio(conectar(base), TZ)
    yield {"navegador": navegador, "repo": repo, "cliente": cliente, "servicio": servicio_falso,
           "proceso": ProcesoSync(base, config, lambda: cliente)}
    repo.conexion.close()


def _csrf(navegador) -> str:
    with navegador.session_transaction() as sesion:
        return sesion["csrf"]


def _andando(e) -> None:
    """La sincronización de fondo está viva (dio señales hace un momento)."""
    assert tomar_turno(e["repo"], e["proceso"].id, datetime.now(TZ))


def _con_una_pasada(monkeypatch, e) -> None:
    """Hace de proceso de fondo: mientras la pantalla espera, corre una pasada de verdad."""
    real = turnos.web.esperar_pasada

    def esperar(repo, pedido, **kw):
        e["proceso"].correr(una_vez=True)
        return real(repo, pedido, **kw)

    monkeypatch.setattr(turnos.web, "esperar_pasada", esperar)


def _sincronizar(e, volver: str = "/agenda"):
    return e["navegador"].post("/sincronizar", data={"csrf": _csrf(e["navegador"]), "volver": volver})


def test_trae_en_el_momento_lo_cargado_en_el_calendar(entorno, monkeypatch):
    _andando(entorno)
    _con_una_pasada(monkeypatch, entorno)
    manana = (datetime.now(TZ) + timedelta(days=1)).date()
    inicio = datetime.combine(manana, time(10), tzinfo=TZ)
    entorno["servicio"].agregar_evento(summary="Carla Gómez - Lara", colorId="4",
                                       start={"dateTime": inicio.isoformat()},
                                       end={"dateTime": (inicio + timedelta(hours=1)).isoformat()})
    volver = f"/agenda?fecha={manana.isoformat()}"
    r = _sincronizar(entorno, volver)
    assert r.status_code == 302 and r.headers["Location"] == volver  # vuelve a donde estaba
    texto = entorno["navegador"].get(volver).get_data(as_text=True)
    assert "Listo: sincronizado con Google Calendar (1 turno nuevo" in texto
    assert "Carla Gómez - Lara" in texto  # ya está en la vista del día


def test_sin_conexion_lo_dice(entorno, monkeypatch):
    _andando(entorno)
    _con_una_pasada(monkeypatch, entorno)

    def sin_internet(*_a):
        raise SinConexionError("Sin conexión a internet.")

    monkeypatch.setattr(entorno["cliente"], "listar_eventos", sin_internet)
    texto = entorno["navegador"].get(_sincronizar(entorno).headers["Location"]).get_data(as_text=True)
    assert "No se pudo sincronizar. Sin conexión a internet: el sistema reintenta solo." in texto


def test_con_la_sincronizacion_apagada_avisa(entorno):
    r = _sincronizar(entorno)
    texto = entorno["navegador"].get(r.headers["Location"]).get_data(as_text=True)
    assert "La sincronización no está andando" in texto


def test_si_tarda_sigue_sola(entorno, monkeypatch):
    _andando(entorno)
    monkeypatch.setattr(turnos.web, "esperar_pasada", lambda *_a, **_k: None)
    texto = entorno["navegador"].get(_sincronizar(entorno).headers["Location"]).get_data(as_text=True)
    assert "está tardando más de lo normal" in texto


def test_solo_vuelve_a_paginas_del_sistema(entorno):
    assert _sincronizar(entorno, "https://otro.sitio/x").headers["Location"] == "/agenda"


def test_los_avisos_de_la_sincronizacion_se_ven_arriba(entorno):
    aviso = "En el Calendar hay LIBRE que se repiten todas las semanas (series) sin migrar: …"
    entorno["repo"].guardar_estado(CLAVE_AVISOS, json.dumps([aviso], ensure_ascii=False))
    entorno["repo"].commit()
    assert "aviso-sistema" not in entorno["navegador"].get("/clientas").get_data(as_text=True)  # apagada: no
    _andando(entorno)
    texto = entorno["navegador"].get("/clientas").get_data(as_text=True)
    assert 'class="aviso-sistema"' in texto and "LIBRE que se repiten todas las semanas" in texto
    entorno["repo"].guardar_estado(CLAVE_AVISOS, "[]")
    entorno["repo"].commit()
    assert "aviso-sistema" not in entorno["navegador"].get("/agenda").get_data(as_text=True)


def test_el_boton_esta_en_la_barra_y_vuelve_a_la_misma_pagina(entorno):
    texto = entorno["navegador"].get("/clientas?q=ana").get_data(as_text=True)
    assert 'id="form-sincronizar"' in texto and "Sincronizar</span>" in texto
    assert 'name="volver" value="/clientas?q=ana"' in texto
