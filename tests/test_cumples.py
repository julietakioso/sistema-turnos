"""Cumpleaños (Clientas): el cumple en la ficha, saludarlas ese día con un regalo y la tortita de arriba."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

import pytest

from turnos.base_datos import conectar
from turnos.clientas import DatosClientaInvalidosError, guardar_clienta, leer_cumple, obtener_clienta
from turnos.config import cargar_config
from turnos.cumples import (
    MensajeInvalidoError,
    RegaloInvalidoError,
    armar_mensaje,
    cumpleanios,
    desmarcar_saludo,
    dia_del_cumple,
    leer_mensaje_cumple,
    leer_regalo,
    marcar_saludo,
    saludos_entre,
)
from turnos.modelos import MENSAJE_CUMPLE, REGALO_CUMPLE
from turnos.repositorio import Repositorio
from turnos.web import crear_app

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
HOY = date(2026, 12, 10)
DATOS_CONFIG = {
    "zona_horaria": "America/Argentina/Buenos_Aires", "fecha_implementacion": "2026-01-01",
    "modo_solo_lectura": False, "calendario_id": "cal-prueba", "password_local": "clave",
    "empleadas": [{"id": 1, "nombre": "Lara", "color_id": "4", "bloque_habitual_min": 60,
                   "horarios_por_dia": {"lunes": {"inicio": "09:00", "fin": "19:00"}}}],
}


@pytest.fixture
def repo(tmp_path):
    r = Repositorio(conectar(tmp_path / "turnos.db"), TZ)
    yield r
    r.conexion.close()


def _clienta(repo, nombre, dia, mes, anio="", apellido="", telefono=None):  # noqa: ANN001
    return guardar_clienta(repo.conexion, nombre=nombre, apellido=apellido, telefono=telefono,
                           cumple=(str(dia), str(mes), str(anio)), hoy=HOY)


# ---------------------------------------------------------------- el cumple en la ficha
def test_el_cumple_se_escribe_con_dia_mes_y_anio_opcional():
    assert leer_cumple("5", "7", "", hoy=HOY) == "07-05" and leer_cumple("5", "7", "1990", hoy=HOY) == "1990-07-05"
    assert leer_cumple("29", "2", "", hoy=HOY) == "02-29" and leer_cumple("", "", "", hoy=HOY) is None
    for dia, mes, anio, error in (("5", "", "", "Elegí el día y el mes"), ("31", "4", "", "El 31 de abril no existe"),
                                  ("29", "2", "1990", "En 1990 no hubo 29 de febrero"),
                                  ("5", "7", "90", "4 números"), ("5", "7", "2030", "Revisá el año")):
        with pytest.raises(ValueError, match=error):
            leer_cumple(dia, mes, anio, hoy=HOY)


def test_se_guarda_en_la_ficha_y_solo_cambia_si_se_toca(repo):
    ana = _clienta(repo, "Ana", 10, 12, 1990, apellido="Ruiz")
    assert ana.cumple == "1990-12-10"
    # Otras pantallas guardan sin el cumple (alta rápida, Verificación): no lo borran
    sin_tocar = guardar_clienta(repo.conexion, nombre="Ana", apellido="Ruiz", telefono="11 2233-4455",
                                clienta_id=ana.id)
    assert sin_tocar.cumple == "1990-12-10"
    borrado = guardar_clienta(repo.conexion, nombre="Ana", apellido="Ruiz", telefono=None, clienta_id=ana.id,
                              cumple=("", "", ""))
    assert borrado.cumple is None
    with pytest.raises(DatosClientaInvalidosError) as exc:
        guardar_clienta(repo.conexion, nombre="", apellido="", telefono="", cumple=("31", "2", ""))
    assert set(exc.value.errores) == {"nombre", "cumple"}


# ---------------------------------------------------------------- quiénes cumplen
def test_hoy_ayer_sin_saludar_y_los_proximos(repo):
    hoy = _clienta(repo, "Martina", 10, 12, 1994)
    caro = _clienta(repo, "Caro", 10, 12)
    belu = _clienta(repo, "Belu", 9, 12, 2001)
    meli = _clienta(repo, "Meli", 9, 12)
    _clienta(repo, "Flor", 13, 12)
    _clienta(repo, "Año", 3, 1, 2000)  # el año que viene, dentro del mes
    _clienta(repo, "Lejos", 20, 1)  # más de un mes
    guardar_clienta(repo.conexion, nombre="Sin", apellido="Cumple", telefono=None)
    marcar_saludo(repo, clienta_id=meli.id, anio=2026, ahora=datetime(2026, 12, 9, 12, tzinfo=TZ))
    c = cumpleanios(repo, HOY)
    assert [(x.clienta.nombre, x.edad) for x in c.hoy] == [("Caro", None), ("Martina", 32)]
    assert [x.clienta.nombre for x in c.ayer] == ["Belu"] and c.ayer[0].edad == 25  # a Meli ya se la saludó
    proximos = [(x.clienta.nombre, x.fecha) for x in c.proximos]
    assert proximos == [("Flor", date(2026, 12, 13)), ("Año", date(2027, 1, 3))]
    assert c.proximos[1].edad == 27 and c.sin_cargar == 1
    # Saludar y desmarcar, por año
    marcar_saludo(repo, clienta_id=hoy.id, anio=2026, ahora=datetime(2026, 12, 10, 9, tzinfo=TZ))
    assert [x.saludada is not None for x in cumpleanios(repo, HOY).hoy] == [False, True]
    assert saludos_entre(repo, datetime(2026, 12, 7, tzinfo=TZ), datetime(2026, 12, 14, tzinfo=TZ)) == 2
    desmarcar_saludo(repo, clienta_id=hoy.id, anio=2026)
    assert all(x.saludada is None for x in cumpleanios(repo, HOY).hoy)
    assert caro.id and belu.id


def test_el_29_de_febrero_se_festeja_el_28_si_el_anio_no_es_bisiesto():
    assert dia_del_cumple("02-29", 2027) == date(2027, 2, 28)
    assert dia_del_cumple("2000-02-29", 2028) == date(2028, 2, 29)
    assert dia_del_cumple(None, 2027) is None


def test_regalo_y_mensaje():
    assert armar_mensaje(MENSAJE_CUMPLE, nombre="Ana", regalo=REGALO_CUMPLE) == (
        "¡Feliz cumpleaños, Ana! 🎂 Para festejarlo te regalamos un 15% de descuento en tu próximo turno. "
        "¡Te esperamos!")
    assert leer_regalo("  un   esmaltado de regalo ") == "un esmaltado de regalo"
    with pytest.raises(RegaloInvalidoError):
        leer_regalo("")
    with pytest.raises(MensajeInvalidoError, match=r"se puede usar \{nombre\} y \{regalo\}"):
        leer_mensaje_cumple("Feliz cumple {nombre}, {descuento}")


# ---------------------------------------------------------------- la pantalla
def _csrf(navegador) -> str:  # noqa: ANN001
    with navegador.session_transaction() as sesion:
        return sesion["csrf"]


@pytest.fixture
def web(tmp_path):
    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps(DATOS_CONFIG), encoding="utf-8")
    app = crear_app(cargar_config(ruta), tmp_path / "turnos.db", clave_secreta="pruebas", ruta_config=ruta)
    app.config["TESTING"] = True
    navegador = app.test_client()
    navegador.get("/ingresar")
    navegador.post("/ingresar", data={"password": "clave", "csrf": _csrf(navegador)})
    r = Repositorio(conectar(tmp_path / "turnos.db"), TZ)
    yield navegador, r, ruta
    r.conexion.close()


def _hoy() -> date:
    return datetime.now(TZ).date()


def test_la_tortita_avisa_arriba_con_la_lista(web):
    navegador, repo, _ = web
    assert 'class="tortita"' not in navegador.get("/agenda").get_data(as_text=True)
    hoy = _hoy()
    mar = guardar_clienta(repo.conexion, nombre="Martina", apellido="López", telefono="11 4100-1111",
                          cumple=(str(hoy.day), str(hoy.month), str(hoy.year - 32)))
    html = navegador.get("/agenda").get_data(as_text=True)
    assert 'aria-label="Hoy cumple Martina López"' in html and "Martina López (32)" in html
    assert 'class="punto-tortita"' in html and 'href="/clientas/cumples"' in html
    assert html.index('class="tortita"') > html.index("</header>")  # flota sobre el fondo, no en la barra
    marcar_saludo(repo, clienta_id=mar.id, anio=hoy.year, ahora=datetime.now(TZ))
    html = navegador.get("/recordatorios").get_data(as_text=True)  # en todas las pantallas
    assert "✓ saludada" in html and 'class="punto-tortita"' not in html


def test_la_pantalla_de_cumpleanios(web):
    navegador, repo, ruta = web
    hoy = _hoy()
    caro = guardar_clienta(repo.conexion, nombre="Caro", apellido="Vega", telefono="11 4100-2222",
                           cumple=(str(hoy.day), str(hoy.month), ""))
    proxima = hoy + timedelta(days=3)
    guardar_clienta(repo.conexion, nombre="Flor", apellido="Ibarra", telefono=None,
                    cumple=(str(proxima.day), str(proxima.month), ""))
    html = navegador.get("/clientas").get_data(as_text=True)
    assert "<b>Hoy cumple Caro Vega.</b>" in html and "Saludar ›" in html
    html = navegador.get("/clientas/cumples").get_data(as_text=True)
    mensaje = armar_mensaje(MENSAJE_CUMPLE, nombre="Caro", regalo=REGALO_CUMPLE)
    assert f'href="whatsapp://send?phone=5491141002222&amp;text={quote(mensaje, safe="")}"' in html
    assert "Flor Ibarra" in html and "Próximos cumpleaños" in html
    r = navegador.post("/clientas/cumples/saludada", data={"csrf": _csrf(navegador), "clienta_id": caro.id,
                                                          "anio": hoy.year}, headers={"Accept": "application/json"})
    assert r.status_code == 200 and r.get_json()["enviado"].startswith("hoy a las")
    html = navegador.get("/clientas/cumples").get_data(as_text=True)
    assert re.search(rf'<li class="recordatorio enviado" id="cumple-{caro.id}">', html)
    assert "Ver ›" in navegador.get("/clientas").get_data(as_text=True)  # ya no falta saludar a nadie
    navegador.post("/clientas/cumples/pendiente", data={"csrf": _csrf(navegador), "clienta_id": caro.id,
                                                       "anio": hoy.year})
    assert re.search(rf'<li class="recordatorio" id="cumple-{caro.id}">',
                     navegador.get("/clientas/cumples").get_data(as_text=True))
    assert navegador.post("/clientas/cumples/saludada", data={"csrf": _csrf(navegador),
                                                             "clienta_id": caro.id}).status_code == 400
    # Regalo y mensaje
    r = navegador.post("/clientas/cumples/mensaje", data={"csrf": _csrf(navegador), "regalo": "",
                                                          "mensaje": "Feliz cumple {nombre} {dia}"})
    assert r.status_code == 422 and "Escribí el regalo" in r.get_data(as_text=True)
    navegador.post("/clientas/cumples/mensaje", data={"csrf": _csrf(navegador), "regalo": "un esmaltado",
                                                      "mensaje": "¡Feliz cumple, {nombre}! Te regalamos {regalo}"})
    assert cargar_config(ruta).regalo_cumple == "un esmaltado"
    html = navegador.get("/clientas/cumples").get_data(as_text=True)
    assert "Listo: se guardó. El regalo es un esmaltado." in html
    assert quote("¡Feliz cumple, Caro! Te regalamos un esmaltado", safe="") in html


def test_la_ficha_guarda_el_cumple(web):
    navegador, repo, _ = web
    r = navegador.post("/clientas/nueva", data={"csrf": _csrf(navegador), "nombre": "Ana", "apellido": "",
                                                "telefono": "", "pais": "AR", "cumple_dia": "29", "cumple_mes": "2",
                                                "cumple_anio": "1990"})
    assert r.status_code == 422 and "En 1990 no hubo 29 de febrero." in r.get_data(as_text=True)
    r = navegador.post("/clientas/nueva", data={"csrf": _csrf(navegador), "nombre": "Ana", "apellido": "",
                                                "telefono": "", "pais": "AR", "cumple_dia": "5", "cumple_mes": "7",
                                                "cumple_anio": ""})
    assert r.status_code == 302
    ana = [c for c in repo.clientas() if c.nombre == "Ana"][0]
    assert obtener_clienta(repo.conexion, ana.id).cumple == "07-05"
    html = navegador.get(f"/clientas/{ana.id}/editar").get_data(as_text=True)
    assert '<option value="5" selected>5</option>' in html and '<option value="7" selected>julio</option>' in html
