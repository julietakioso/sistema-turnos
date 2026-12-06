"""Hoja de Google Sheets con la lista de clientas (RF20): del sistema a la hoja, a demanda."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from tests.conftest import ServicioSheetsFalso, _error_http
from turnos.base_datos import conectar
from turnos.clientas import guardar_clienta
from turnos.config import cargar_config_desde_dict
from turnos.hoja import (
    CLAVE_ACTUALIZADA,
    CLAVE_ID,
    ENCABEZADO,
    FALTA_PERMISO,
    FALTA_SHEETS_API,
    GOOGLE_NO_RESPONDE,
    SCOPE_HOJA,
    SIN_INTERNET,
    ClienteHoja,
    actualizar_hoja,
    crear_cliente,
    estado_de_la_hoja,
    por_que,
)
from turnos.repositorio import Repositorio
from turnos.sesion_google import SCOPES_CALENDAR, SCOPES_INICIO, ErrorGoogle, SesionRequeridaError

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
AHORA = datetime(2026, 12, 6, 16, 20, 45, tzinfo=TZ)


@pytest.fixture
def repo(tmp_path):
    conexion = conectar(tmp_path / "turnos.db")
    yield Repositorio(conexion, TZ)
    conexion.close()


@pytest.fixture
def cliente(servicio_sheets):
    return ClienteHoja(servicio_sheets, reintentos=0)


def _clienta(repo, nombre, apellido, telefono=None, clienta_id=None):  # noqa: ANN001, ANN202
    return guardar_clienta(repo.conexion, nombre=nombre, apellido=apellido, telefono=telefono, clienta_id=clienta_id)


def _datos(servicio: ServicioSheetsFalso, hoja_id: str = "hoja-1") -> list[list[str]]:
    """Las filas debajo del encabezado."""
    return servicio.filas(hoja_id)[1:]


def test_la_primera_vez_crea_la_hoja_ordenada_y_con_el_numero_oculto(repo, cliente, servicio_sheets) -> None:
    carla = _clienta(repo, "Carla", "Gómez", "11 5555-6666")
    ruiz = _clienta(repo, "Ana", "Ruiz")
    perez = _clienta(repo, "Ana", "Pérez", "11 2233-4455")

    r = actualizar_hoja(repo, cliente, AHORA)

    assert (r.total, r.nuevas, r.cambiadas, r.creada, r.habia_otra) == (3, 3, 0, True, False)
    assert servicio_sheets.llamadas == ["create", "batchUpdate", "values.batchUpdate", "batchUpdate"]
    assert r.url == "https://docs.google.com/spreadsheets/d/hoja-1/edit"
    assert servicio_sheets.filas("hoja-1") == [
        ENCABEZADO,
        ["Ana", "Pérez", "+54 9 11 2233-4455", str(perez.id)],
        ["Ana", "Ruiz", "", str(ruiz.id)],
        ["Carla", "Gómez", "+54 9 11 5555-6666", str(carla.id)],
    ]
    archivo = servicio_sheets.archivos["hoja-1"]
    assert archivo["properties"]["title"] == "Clientas - Sistema de turnos"
    assert archivo["properties"]["locale"] == "es_AR" and archivo["congeladas"] == 1
    columnas_ocultas = [p["updateDimensionProperties"]["range"]["startIndex"] for p in servicio_sheets.pedidos("hoja-1")
                        if p.get("updateDimensionProperties", {}).get("properties", {}).get("hiddenByUser")]
    assert columnas_ocultas == [3]  # la D, con el número
    assert any("repeatCell" in p for p in servicio_sheets.pedidos("hoja-1"))  # encabezado en negrita
    assert repo.leer_estado(CLAVE_ID) == "hoja-1"
    assert repo.leer_estado(CLAVE_ACTUALIZADA) == "2026-12-06T16:20:45-03:00"


def test_actualizar_de_nuevo_sin_cambios_no_escribe_nada(repo, cliente, servicio_sheets) -> None:
    _clienta(repo, "Ana", "Ruiz", "11 2233-4455")
    actualizar_hoja(repo, cliente, AHORA)
    servicio_sheets.llamadas.clear()

    r = actualizar_hoja(repo, cliente, AHORA + timedelta(hours=1))

    assert (r.total, r.nuevas, r.cambiadas, r.creada) == (1, 0, 0, False)
    assert servicio_sheets.llamadas == ["get", "values.get"]
    assert len(servicio_sheets.archivos) == 1


def test_cada_clienta_se_actualiza_en_su_fila_aunque_en_la_hoja_esten_en_otro_orden(repo, cliente,
                                                                                     servicio_sheets) -> None:
    ana = _clienta(repo, "Ana", "Ruiz", "11 2233-4455")
    bea = _clienta(repo, "Bea", "Sosa")
    actualizar_hoja(repo, cliente, AHORA)
    filas = servicio_sheets.archivos["hoja-1"]["pestanas"][0]["filas"]
    filas[1:] = list(reversed(filas[1:]))  # en la hoja las ordenaron al revés
    filas[2] = filas[2] + ["viene los martes"]  # y le anotaron algo a Ana en la columna E
    filas.append(["Prueba", "a mano"])  # y escribieron una fila a mano

    _clienta(repo, "Ana", "Ruiz", "11 4455-6677", clienta_id=ana.id)  # cambió de teléfono
    caro = _clienta(repo, "Caro", "Díaz")
    r = actualizar_hoja(repo, cliente, AHORA)

    assert (r.total, r.nuevas, r.cambiadas) == (3, 1, 1)
    assert _datos(servicio_sheets) == [
        ["Ana", "Ruiz", "+54 9 11 4455-6677", str(ana.id), "viene los martes"],
        ["Bea", "Sosa", "", str(bea.id)],
        ["Caro", "Díaz", "", str(caro.id)],
        ["Prueba", "a mano"],
    ]


def test_si_cambia_un_nombre_la_fila_se_reordena(repo, cliente, servicio_sheets) -> None:
    ana = _clienta(repo, "Ana", "Ruiz")
    _clienta(repo, "Bea", "Sosa")
    actualizar_hoja(repo, cliente, AHORA)

    _clienta(repo, "Zoe", "Ruiz", clienta_id=ana.id)
    r = actualizar_hoja(repo, cliente, AHORA)

    assert (r.nuevas, r.cambiadas) == (0, 1)
    assert [f[0] for f in _datos(servicio_sheets)] == ["Bea", "Zoe"]


def test_si_borraron_la_pestana_se_crea_otra_hoja(repo, cliente, servicio_sheets) -> None:
    _clienta(repo, "Ana", "Ruiz")
    actualizar_hoja(repo, cliente, AHORA)
    servicio_sheets.archivos["hoja-1"]["pestanas"] = {7: {"title": "Otra cosa", "filas": []}}

    r = actualizar_hoja(repo, cliente, AHORA)

    assert (r.creada, r.habia_otra) == (True, True) and repo.leer_estado(CLAVE_ID) == "hoja-2"


def test_un_numero_con_separador_de_miles_se_reconoce(repo, cliente, servicio_sheets) -> None:
    ana = _clienta(repo, "Ana", "Ruiz")
    actualizar_hoja(repo, cliente, AHORA)
    repo.conexion.execute("UPDATE clientas SET id = 1234 WHERE id = ?", (ana.id,))
    repo.commit()
    servicio_sheets.archivos["hoja-1"]["pestanas"][0]["filas"][1][3] = "1.234"

    r = actualizar_hoja(repo, cliente, AHORA)

    assert (r.nuevas, r.cambiadas) == (0, 0)


def test_si_la_hoja_ya_no_esta_se_crea_otra(repo, cliente, servicio_sheets) -> None:
    _clienta(repo, "Ana", "Ruiz")
    actualizar_hoja(repo, cliente, AHORA)
    del servicio_sheets.archivos["hoja-1"]  # la borraron de Drive (o es de otra cuenta)

    r = actualizar_hoja(repo, cliente, AHORA)

    assert (r.creada, r.habia_otra, r.nuevas) == (True, True, 1)
    assert repo.leer_estado(CLAVE_ID) == "hoja-2"
    assert _datos(servicio_sheets, "hoja-2") == [["Ana", "Ruiz", "", "1"]]


def test_si_le_cambiaron_el_nombre_a_la_pestana_la_sigue_usando(repo, cliente, servicio_sheets) -> None:
    _clienta(repo, "Ana", "Ruiz")
    actualizar_hoja(repo, cliente, AHORA)
    servicio_sheets.archivos["hoja-1"]["pestanas"][0]["title"] = "Las chicas's"
    _clienta(repo, "Bea", "Sosa")

    r = actualizar_hoja(repo, cliente, AHORA)

    assert (r.creada, r.nuevas) == (False, 1)
    assert [f[0] for f in _datos(servicio_sheets)] == ["Ana", "Bea"]


def test_al_dia_hasta_que_cambia_la_lista(repo, cliente) -> None:
    ana = _clienta(repo, "Ana", "Ruiz")
    assert estado_de_la_hoja(repo, [ana]) is None  # todavía no hay hoja

    actualizar_hoja(repo, cliente, AHORA)
    estado = estado_de_la_hoja(repo, [ana])
    assert estado.al_dia and estado.actualizada == AHORA.replace(microsecond=0)
    assert estado.url.endswith("/hoja-1/edit")
    assert estado.excel == "https://docs.google.com/spreadsheets/d/hoja-1/export?format=xlsx"

    ana = _clienta(repo, "Ana", "Ruiz", "11 2233-4455", clienta_id=ana.id)
    assert not estado_de_la_hoja(repo, [ana]).al_dia
    bea = _clienta(repo, "Bea", "Sosa")
    assert not estado_de_la_hoja(repo, [ana, bea]).al_dia


@pytest.mark.parametrize(("falla", "tipo", "texto"), [
    (_error_http(403, "accessNotConfigured", "Google Sheets API has not been used in project 1 before or it is "
                                             "disabled."), ErrorGoogle, FALTA_SHEETS_API),
    (_error_http(403, "", "Request had insufficient authentication scopes."), SesionRequeridaError, FALTA_PERMISO),
    (_error_http(403, "rateLimitExceeded", "Rate limit"), ErrorGoogle, GOOGLE_NO_RESPONDE),
    (_error_http(503, "backendError", "Backend Error"), ErrorGoogle, GOOGLE_NO_RESPONDE),
    (_error_http(403, "forbidden", "The caller does not have permission"), ErrorGoogle,
     "Google no dejó crear la hoja en la cuenta con la que se inició sesión."),
    (OSError("sin red"), ErrorGoogle, SIN_INTERNET),
])
def test_los_errores_se_dicen_en_palabras_y_no_se_anota_nada(repo, cliente, servicio_sheets, falla, tipo,
                                                              texto) -> None:
    _clienta(repo, "Ana", "Ruiz")
    servicio_sheets.falla = falla

    with pytest.raises(tipo) as error:
        actualizar_hoja(repo, cliente, AHORA)

    assert por_que(error.value) == texto
    assert repo.leer_estado(CLAVE_ID) is None and repo.leer_estado(CLAVE_ACTUALIZADA) is None


def test_si_falla_a_mitad_de_camino_la_hoja_creada_se_sigue_usando(repo, cliente, servicio_sheets) -> None:
    _clienta(repo, "Ana", "Ruiz")
    servicio_sheets.falla = None
    original = servicio_sheets.values

    def sin_red():  # noqa: ANN202
        raise OSError("se cortó")
    servicio_sheets.values = sin_red
    with pytest.raises(OSError):
        actualizar_hoja(repo, cliente, AHORA)
    servicio_sheets.values = original

    r = actualizar_hoja(repo, cliente, AHORA)

    assert (r.creada, r.nuevas) == (False, 1) and len(servicio_sheets.archivos) == 1


def test_sin_el_permiso_de_la_hoja_pide_volver_a_iniciar_sesion(tmp_path) -> None:
    config = cargar_config_desde_dict({
        "zona_horaria": "America/Argentina/Buenos_Aires", "fecha_implementacion": "2026-12-01",
        "modo_solo_lectura": False, "calendario_id": "cal", "password_local": "x",
        "empleadas": [{"id": 1, "nombre": "Lara", "color_id": "4", "bloque_habitual_min": 60,
                       "horarios_por_dia": {"martes": {"inicio": "10:00", "fin": "19:00"}}}]})
    token = tmp_path / "credenciales" / "token.json"
    token.parent.mkdir()
    datos = {"token": "acceso", "refresh_token": "renovacion", "token_uri": "https://oauth2.googleapis.com/token",
             "client_id": "c.apps.googleusercontent.com", "client_secret": "s", "scopes": list(SCOPES_CALENDAR),
             "expiry": (datetime.now(timezone.utc) + timedelta(hours=1)).replace(tzinfo=None).isoformat() + "Z"}
    token.write_text(json.dumps(datos), encoding="utf-8")

    with pytest.raises(SesionRequeridaError) as error:
        crear_cliente(config, tmp_path)
    assert str(error.value) == FALTA_PERMISO

    token.write_text(json.dumps({**datos, "scopes": list(SCOPES_INICIO)}), encoding="utf-8")
    assert isinstance(crear_cliente(config, tmp_path), ClienteHoja)


def test_al_iniciar_sesion_se_pide_el_permiso_de_la_hoja() -> None:
    assert SCOPE_HOJA in SCOPES_INICIO
    assert SCOPE_HOJA == "https://www.googleapis.com/auth/drive.file"  # solo los archivos que crea el sistema
