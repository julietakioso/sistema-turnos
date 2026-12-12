"""El aviso de la sesión de Google y el botón para renovarla desde la pantalla (RNF3)."""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from tests.test_sesion_web import DIRECCION, GoogleFalso
from turnos.base_datos import conectar
from turnos.config import cargar_config_desde_dict
from turnos.proceso_sync import AVISO_SESION, CLAVE_ERROR, CLAVE_PEDIDO, CLAVE_SESION_NUEVA
from turnos.repositorio import Repositorio
from turnos.sesion_google import (
    SCOPES_CALENDAR,
    SCOPES_INICIO,
    CredencialesFaltantesError,
    RutasCredenciales,
    anotar_inicio_de_sesion,
)
from turnos.sesion_web import LoginGoogle
from turnos.web import crear_app

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
CONTRASENA = "clave-del-local"
CONFIG = cargar_config_desde_dict({
    "zona_horaria": "America/Argentina/Buenos_Aires", "fecha_implementacion": "2026-12-01",
    "password_local": CONTRASENA,
    "empleadas": [{"id": 1, "nombre": "Elena", "color_id": "1", "bloque_habitual_min": 90,
                   "horarios_por_dia": {"martes": {"inicio": "15:00", "fin": "19:30"}}}],
})


@pytest.fixture
def rutas(tmp_path):
    return RutasCredenciales(client_secret=tmp_path / "credenciales" / "client_secret.json",
                             token=tmp_path / "credenciales" / "token.json")


@pytest.fixture
def google():
    falso = GoogleFalso(momento=datetime.now(timezone.utc))
    yield falso
    falso.terminar.set()  # que no quede ningún hilo esperando


@pytest.fixture
def login(rutas, google):
    return LoginGoogle(rutas, iniciar=google)


def _entrar(aplicacion):  # noqa: ANN001, ANN202
    aplicacion.config["TESTING"] = True
    cliente = aplicacion.test_client()
    cliente.get("/ingresar")
    cliente.post("/ingresar", data={"password": CONTRASENA, "csrf": _csrf(cliente)})
    return cliente


def _csrf(navegador) -> str:  # noqa: ANN001
    with navegador.session_transaction() as sesion:
        return sesion["csrf"]


@pytest.fixture
def navegador(tmp_path, login):
    return _entrar(crear_app(CONFIG, tmp_path / "turnos.db", clave_secreta="pruebas", login_google=login))


def _repo(tmp_path) -> Repositorio:
    return Repositorio(conectar(tmp_path / "turnos.db"), TZ)


def _aviso(navegador, url: str = "/clientas") -> str | None:  # noqa: ANN001
    texto = navegador.get(url).get_data(as_text=True)
    m = re.search(r'<div class="aviso-sesion ([a-z_]+)" id="aviso-sesion" role="status">\s*'
                  r'<p class="aviso-sesion-texto">(.*?)</p>.*?<button type="submit" class="boton chico">(.*?)</button>',
                  texto, re.S)
    return f"{m.group(1)} | {m.group(2)} | {m.group(3)}" if m else None


def _esperar(login: LoginGoogle, estado: str) -> None:
    for _ in range(300):
        if login.estado().estado == estado:
            return
        threading.Event().wait(0.01)
    raise AssertionError(f"quedó en {login.estado()}")


def test_sin_aviso_si_la_sesion_es_nueva(navegador, rutas):
    anotar_inicio_de_sesion(rutas, datetime.now(timezone.utc) - timedelta(days=1))
    assert _aviso(navegador) is None


def test_avisa_dos_dias_antes_de_que_venza(navegador, rutas):
    iniciada = datetime.now(timezone.utc) - timedelta(days=6)
    anotar_inicio_de_sesion(rutas, iniciada)
    vence = (iniciada + timedelta(days=7)).astimezone(TZ)

    aviso = _aviso(navegador, "/agenda")

    assert aviso == (f"por_vencer | La sesión de Google vence mañana a las {vence.hour}:{vence.minute:02d}. "
                     "Renovala así el Calendar no deja de sincronizarse. | Renovar la sesión")
    assert 'target="_blank" data-login-google="/google/sesion"' in navegador.get("/agenda").get_data(as_text=True)


def test_avisa_cuando_la_sincronizacion_pide_iniciar_sesion(navegador, tmp_path):
    repo = _repo(tmp_path)
    repo.guardar_estado(CLAVE_ERROR, AVISO_SESION)
    repo.commit()

    assert _aviso(navegador) == ("falta | Hay que iniciar sesión con Google: mientras tanto el Calendar no se "
                                 "sincroniza. | Iniciar sesión con Google")


def test_renovar_desde_la_pantalla(navegador, login, google, tmp_path):
    repo = _repo(tmp_path)
    repo.guardar_estado(CLAVE_ERROR, AVISO_SESION)
    repo.commit()

    respuesta = navegador.post("/google/iniciar-sesion", data={"csrf": _csrf(navegador)})

    assert respuesta.status_code == 302 and respuesta.headers["Location"] == DIRECCION
    assert navegador.get("/google/sesion").get_json() == {"estado": "esperando", "mensaje": ""}
    assert _aviso(navegador) == ("esperando | Se abrió Google en otra pestaña: elegí la cuenta, aceptá todos los "
                                 "permisos y volvé acá. | Abrir Google de nuevo")

    google.terminar.set()
    _esperar(login, "listo")

    datos = navegador.get("/google/sesion").get_json()
    assert datos["estado"] == "listo"
    assert re.fullmatch(r"Listo: la sesión de Google quedó renovada\. En modo Prueba dura 7 días: vence "
                        r"el [a-záéíóú]{3} \d{1,2}/\d{1,2} a las \d{1,2}:\d\d\.", datos["mensaje"])
    assert repo.leer_estado(CLAVE_SESION_NUEVA) is not None  # la sincronización deja el cliente viejo
    assert repo.leer_estado(CLAVE_PEDIDO) is not None  # y pasa enseguida
    assert _aviso(navegador) is None  # el error viejo de la sincronización ya no se muestra


def test_avisa_si_la_sesion_guardada_no_tiene_los_permisos_nuevos(navegador, rutas):
    rutas.token.parent.mkdir(parents=True, exist_ok=True)
    rutas.token.write_text(json.dumps({"token": "t", "scopes": list(SCOPES_CALENDAR)}), encoding="utf-8")

    assert _aviso(navegador) == ("permisos | Hay permisos nuevos de Google para aceptar (los mails de Avanzados y "
                                 "la hoja de clientas): volvé a iniciar sesión y marcá todos. | "
                                 "Iniciar sesión con Google")

    rutas.token.write_text(json.dumps({"token": "t", "scopes": list(SCOPES_INICIO)}), encoding="utf-8")
    assert _aviso(navegador) is None


def test_si_no_se_puede_abrir_google_lo_dice_en_la_pestana_nueva(navegador, google):
    google.antes_de_la_direccion = CredencialesFaltantesError("No se encontró el archivo de credenciales de Google.")

    respuesta = navegador.post("/google/iniciar-sesion", data={"csrf": _csrf(navegador)})

    assert respuesta.status_code == 502
    texto = respuesta.get_data(as_text=True)
    assert "No se pudo abrir Google" in texto and "No se encontró el archivo de credenciales de Google." in texto
    assert navegador.get("/google/sesion").get_json()["estado"] == "error"


def test_el_boton_pide_el_token_del_formulario(navegador):
    assert navegador.post("/google/iniciar-sesion").status_code == 400


def test_sin_google_no_hay_aviso_ni_boton(tmp_path, rutas):
    navegador = _entrar(crear_app(CONFIG, tmp_path / "otra.db", clave_secreta="pruebas"))
    anotar_inicio_de_sesion(rutas, datetime.now(timezone.utc) - timedelta(days=6))
    assert _aviso(navegador) is None
    assert navegador.post("/google/iniciar-sesion", data={"csrf": _csrf(navegador)}).status_code == 404
    assert navegador.get("/google/sesion").status_code == 404


def test_con_la_app_publicada_no_avisa_aunque_pasen_seis_dias(navegador, rutas):
    anotar_inicio_de_sesion(rutas, datetime.now(timezone.utc) - timedelta(days=6), vigencia=None)
    assert _aviso(navegador, "/agenda") is None


def test_al_renovar_con_la_app_publicada_dice_que_no_vence(navegador, login, google, tmp_path):
    google.vigencia = None  # Google no dijo cuándo vence: la app está publicada
    navegador.post("/google/iniciar-sesion", data={"csrf": _csrf(navegador)})
    google.terminar.set()
    _esperar(login, "listo")
    assert navegador.get("/google/sesion").get_json()["mensaje"] == (
        "Listo: la sesión de Google quedó renovada. La app está publicada: no vence.")
    assert _aviso(navegador, "/agenda") is None
