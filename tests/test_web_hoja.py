"""Clientas → hoja de Google Sheets (RF20) desde la pantalla."""

from __future__ import annotations

import re

import pytest

from tests.conftest import _error_http
from turnos.config import cargar_config_desde_dict
from turnos.hoja import FALTA_PERMISO, FALTA_SHEETS_API, ClienteHoja
from turnos.sesion_google import SesionRequeridaError
from turnos.web import crear_app

CONTRASENA = "clave-del-local"
CONFIG = cargar_config_desde_dict({
    "zona_horaria": "America/Argentina/Buenos_Aires", "fecha_implementacion": "2026-12-01",
    "password_local": CONTRASENA,
    "empleadas": [{"id": 1, "nombre": "Elena", "color_id": "1", "bloque_habitual_min": 90,
                   "horarios_por_dia": {"martes": {"inicio": "15:00", "fin": "19:30"}}}],
})


class Fabrica:
    """Arma el cliente de la hoja con el Sheets falso; ``error`` simula que falta el permiso."""

    def __init__(self, servicio) -> None:  # noqa: ANN001
        self.servicio = servicio
        self.error: Exception | None = None

    def __call__(self) -> ClienteHoja:
        if self.error is not None:
            raise self.error
        return ClienteHoja(self.servicio, reintentos=0)


@pytest.fixture
def fabrica(servicio_sheets):
    return Fabrica(servicio_sheets)


def _entrar(aplicacion):  # noqa: ANN001, ANN202
    aplicacion.config["TESTING"] = True
    cliente = aplicacion.test_client()
    cliente.get("/ingresar")
    cliente.post("/ingresar", data={"password": CONTRASENA, "csrf": _csrf(cliente)})
    return cliente


@pytest.fixture
def navegador(tmp_path, fabrica):
    return _entrar(crear_app(CONFIG, tmp_path / "turnos.db", clave_secreta="pruebas", fabrica_hoja=fabrica))


def _csrf(navegador) -> str:  # noqa: ANN001
    with navegador.session_transaction() as sesion:
        return sesion["csrf"]


def _texto(respuesta) -> str:  # noqa: ANN001
    return respuesta.get_data(as_text=True)


def _agregar(navegador, nombre, apellido, telefono="", clienta_id=None):  # noqa: ANN001, ANN202
    url = f"/clientas/{clienta_id}/editar" if clienta_id else "/clientas/nueva"
    return navegador.post(url, data={"nombre": nombre, "apellido": apellido, "telefono": telefono, "pais": "AR",
                                     "csrf": _csrf(navegador)})


def _actualizar(navegador):  # noqa: ANN001, ANN202
    respuesta = navegador.post("/clientas/hoja", data={"csrf": _csrf(navegador)})
    assert respuesta.status_code == 302 and respuesta.headers["Location"] == "/clientas"
    return _texto(navegador.get("/clientas"))


def _barra(texto: str) -> str:
    m = re.search(r'<div class="hoja-google[^"]*" id="hoja-google">.*?\n</div>', texto, re.S)
    assert m, "no está la barra de la hoja"
    return m.group(0)


def test_la_primera_vez_ofrece_crear_la_hoja(navegador):
    barra = _barra(_texto(navegador.get("/clientas")))
    assert "Pasá la lista a una <b>hoja de Google</b>" in barra
    assert ">Crear la hoja</button>" in barra and 'data-esperando="Creando…"' in barra
    assert "Bajar como Excel" not in barra


def test_crear_y_actualizar_la_hoja(navegador, servicio_sheets):
    _agregar(navegador, "Ana", "Ruiz", "11 2233-4455")
    _agregar(navegador, "Bea", "Sosa")

    texto = _actualizar(navegador)

    assert ("Listo: se creó la hoja «Clientas - Sistema de turnos» en el Drive de la cuenta de Google del sistema, "
            "con las 2 clientas.") in texto
    barra = _barra(texto)
    assert "<b>Hoja de Google al día</b>" in barra and "actualizada hoy a las " in barra
    assert 'href="https://docs.google.com/spreadsheets/d/hoja-1/edit" target="_blank"' in barra
    assert 'href="https://docs.google.com/spreadsheets/d/hoja-1/export?format=xlsx">Bajar como Excel' in barra
    assert ">Actualizar</button>" in barra and 'class="hoja-google"' in barra
    assert [f[:3] for f in servicio_sheets.filas("hoja-1")[1:]] == [["Ana", "Ruiz", "+54 9 11 2233-4455"],
                                                                   ["Bea", "Sosa", ""]]

    _agregar(navegador, "Ana", "Ruiz", "11 4455-6677", clienta_id=1)
    _agregar(navegador, "Caro", "Díaz")
    barra = _barra(_texto(navegador.get("/clientas")))
    assert 'class="hoja-google con-cambios"' in barra and "la lista cambió desde la última vez" in barra
    assert 'class="boton chico">Actualizar</button>' in barra

    texto = _actualizar(navegador)
    assert "Listo: la hoja de Google quedó al día (1 nueva y 1 con cambios)." in texto
    assert "Ya estaba" not in texto and "<b>Hoja de Google al día</b>" in _barra(texto)

    assert "La hoja de Google ya estaba al día." in _actualizar(navegador)
    _agregar(navegador, "Bea", "Sosa", "11 5544-3322", clienta_id=2)
    assert "Listo: la hoja de Google quedó al día (1 con cambios)." in _actualizar(navegador)


def test_si_la_borraron_avisa_que_creo_otra(navegador, servicio_sheets):
    _agregar(navegador, "Ana", "Ruiz")
    _actualizar(navegador)
    servicio_sheets.archivos.clear()

    texto = _actualizar(navegador)

    assert ("La hoja de antes ya no estaba (se borró o es de otra cuenta de Google): se creó una nueva con la "
            "1 clienta.") in texto
    assert "/d/hoja-2/edit" in _barra(texto)


def test_sin_permiso_o_sin_la_api_lo_dice(navegador, fabrica, servicio_sheets):
    fabrica.error = SesionRequeridaError(FALTA_PERMISO)
    assert f"No se pudo actualizar la hoja de Google. {FALTA_PERMISO}" in _actualizar(navegador)

    fabrica.error = None
    servicio_sheets.falla = _error_http(403, "accessNotConfigured", "Google Sheets API has not been used in "
                                                                    "project 1 before or it is disabled.")
    texto = _actualizar(navegador)
    assert f"No se pudo actualizar la hoja de Google. {FALTA_SHEETS_API}" in texto
    assert ">Crear la hoja</button>" in _barra(texto)  # no quedó nada a medias


def test_sin_google_no_aparece(tmp_path):
    navegador = _entrar(crear_app(CONFIG, tmp_path / "otra.db", clave_secreta="pruebas"))
    assert 'id="hoja-google"' not in _texto(navegador.get("/clientas"))

    respuesta = navegador.post("/clientas/hoja", data={"csrf": _csrf(navegador)})
    assert "La hoja de Google no está disponible" in _texto(navegador.get(respuesta.headers["Location"]))
