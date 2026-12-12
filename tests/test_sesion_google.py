"""Pruebas del inicio de sesión con Google y del token local (RNF3), sin internet."""

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from google.auth.exceptions import RefreshError, TransportError
from google.oauth2.credentials import Credentials
from oauthlib.oauth2.rfc6749.errors import AccessDeniedError

from turnos import sesion_google
from turnos.config import cargar_config_desde_dict
from turnos.sesion_google import (
    SCOPE_GMAIL_ENVIAR,
    SCOPES_CALENDAR,
    SCOPES_INICIO,
    CredencialesFaltantesError,
    RutasCredenciales,
    SesionRequeridaError,
    SinConexionError,
    cargar_credenciales,
    cerrar_sesion,
    iniciar_sesion,
    rutas_credenciales,
)

TOKEN_URI = "https://oauth2.googleapis.com/token"


def _ahora_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _config(credenciales_path: str = "credenciales/client_secret.json"):
    return cargar_config_desde_dict(
        {
            "zona_horaria": "America/Argentina/Buenos_Aires",
            "fecha_implementacion": "2026-12-01",
            "calendario_id": "cal-prueba",
            "credenciales_path": credenciales_path,
            "empleadas": [
                {
                    "id": 1,
                    "nombre": "Elena",
                    "color_id": "1",
                    "bloque_habitual_min": 90,
                    "horarios_por_dia": {"martes": {"inicio": "15:00", "fin": "19:30"}},
                }
            ],
        }
    )


@pytest.fixture
def rutas(tmp_path: Path) -> RutasCredenciales:
    carpeta = tmp_path / "credenciales"
    return RutasCredenciales(client_secret=carpeta / "client_secret.json", token=carpeta / "token.json")


def _escribir_token(
    ruta: Path,
    *,
    expira_en: timedelta = timedelta(hours=1),
    scopes=SCOPES_CALENDAR,
    refresh_token: str = "renovacion-1",
) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "token": "acceso-1",
        "refresh_token": refresh_token,
        "token_uri": TOKEN_URI,
        "client_id": "cliente.apps.googleusercontent.com",
        "client_secret": "secreto",
        "scopes": list(scopes),
        "expiry": (_ahora_utc() + expira_en).isoformat(timespec="seconds") + "Z",
    }
    ruta.write_text(json.dumps(data), encoding="utf-8")


def _escribir_client_secret(ruta: Path, tipo: str = "installed") -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    datos = {
        tipo: {
            "client_id": "cliente.apps.googleusercontent.com",
            "client_secret": "secreto",
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": TOKEN_URI,
            "redirect_uris": ["http://localhost"],
        }
    }
    ruta.write_text(json.dumps(datos), encoding="utf-8")


# --- Rutas -------------------------------------------------------------------------------


def test_rutas_se_resuelven_desde_la_carpeta_de_la_config(tmp_path: Path) -> None:
    rutas = rutas_credenciales(_config(), base=tmp_path)
    assert rutas.client_secret == tmp_path / "credenciales" / "client_secret.json"
    assert rutas.token == tmp_path / "credenciales" / "token.json"

    por_defecto = rutas_credenciales(_config(credenciales_path=""), base=tmp_path)
    assert por_defecto.client_secret == tmp_path / "credenciales" / "client_secret.json"


# --- Cargar y renovar el token -------------------------------------------------------------


def test_sin_token_pide_iniciar_sesion(rutas) -> None:
    with pytest.raises(SesionRequeridaError, match="Todavía no"):
        cargar_credenciales(rutas.token)


@pytest.mark.parametrize("contenido", ["esto no es json", "[]", json.dumps({"token": "x"})])
def test_token_danado_pide_iniciar_sesion(rutas, contenido) -> None:
    rutas.token.parent.mkdir(parents=True)
    rutas.token.write_text(contenido, encoding="utf-8")
    with pytest.raises(SesionRequeridaError, match="dañado"):
        cargar_credenciales(rutas.token)


def test_token_vigente_se_usa_sin_renovar(rutas, monkeypatch) -> None:
    _escribir_token(rutas.token)

    def no_renovar(self, request):
        raise AssertionError("No debería renovar un token vigente")

    monkeypatch.setattr(Credentials, "refresh", no_renovar)
    credenciales = cargar_credenciales(rutas.token)
    assert credenciales.token == "acceso-1"
    assert credenciales.valid


def test_token_sin_los_permisos_necesarios_pide_iniciar_sesion(rutas) -> None:
    _escribir_token(rutas.token, scopes=["https://www.googleapis.com/auth/calendar.readonly"])
    with pytest.raises(SesionRequeridaError, match="permisos nuevos"):
        cargar_credenciales(rutas.token)


def test_token_vencido_se_renueva_y_se_guarda(rutas, monkeypatch) -> None:
    _escribir_token(rutas.token, expira_en=timedelta(hours=-1))

    def renovar(self, request):
        self.token = "acceso-2"
        self.expiry = _ahora_utc() + timedelta(hours=1)

    monkeypatch.setattr(Credentials, "refresh", renovar)
    credenciales = cargar_credenciales(rutas.token)
    assert credenciales.token == "acceso-2"
    guardado = json.loads(rutas.token.read_text(encoding="utf-8"))
    assert guardado["token"] == "acceso-2"
    assert guardado["refresh_token"] == "renovacion-1"
    if os.name == "posix":
        assert rutas.token.stat().st_mode & 0o777 == 0o600


def test_token_revocado_pide_iniciar_sesion(rutas, monkeypatch) -> None:
    _escribir_token(rutas.token, expira_en=timedelta(hours=-1))

    def revocado(self, request):
        raise RefreshError("invalid_grant: Token has been expired or revoked.")

    monkeypatch.setattr(Credentials, "refresh", revocado)
    with pytest.raises(SesionRequeridaError, match="revocada"):
        cargar_credenciales(rutas.token)


def test_sin_internet_para_renovar_no_obliga_a_iniciar_sesion(rutas, monkeypatch) -> None:
    _escribir_token(rutas.token, expira_en=timedelta(hours=-1))

    def sin_red(self, request):
        raise TransportError("Failed to establish a new connection")

    monkeypatch.setattr(Credentials, "refresh", sin_red)
    with pytest.raises(SinConexionError):
        cargar_credenciales(rutas.token)
    assert rutas.token.exists()  # La sesión guardada no se pierde


def test_token_vencido_sin_renovacion_pide_iniciar_sesion(rutas) -> None:
    _escribir_token(rutas.token, expira_en=timedelta(hours=-1), refresh_token="")
    with pytest.raises(SesionRequeridaError, match="venció"):
        cargar_credenciales(rutas.token)


# --- Iniciar sesión ------------------------------------------------------------------------


class _FlujoFalso:
    """Reemplaza al flujo de Google: devuelve credenciales sin abrir el navegador."""

    otorgados: tuple[str, ...] = SCOPES_INICIO
    refresh_token: str | None = "renovacion-nueva"
    error: Exception | None = None
    ultimo_pedido: dict = {}
    respuesta: dict = {}  # lo que contesta Google al dar el permiso (con refresh_token_expires_in si vence)

    def __init__(self, scopes):
        self.scopes = scopes

    @classmethod
    def from_client_config(cls, config, scopes):
        assert "installed" in config
        return cls(scopes)

    def run_local_server(self, **kwargs):
        type(self).ultimo_pedido = kwargs
        if kwargs.get("open_browser") and kwargs.get("browser"):  # el «navegador» de la pantalla
            import webbrowser
            webbrowser.get(kwargs["browser"]).open("https://accounts.google.com/o/oauth2/auth?prueba=1")
        if self.error is not None:
            raise self.error
        self.oauth2session = SimpleNamespace(token=dict(self.respuesta))
        return Credentials(
            token="acceso-nuevo",
            refresh_token=self.refresh_token,
            token_uri=TOKEN_URI,
            client_id="cliente.apps.googleusercontent.com",
            client_secret="secreto",
            scopes=list(self.scopes),
            granted_scopes=list(self.otorgados),
            expiry=_ahora_utc() + timedelta(hours=1),
        )


@pytest.fixture
def flujo_falso(monkeypatch):
    class Flujo(_FlujoFalso):
        pass

    monkeypatch.setattr(sesion_google, "InstalledAppFlow", Flujo)
    monkeypatch.delenv("OAUTHLIB_RELAX_TOKEN_SCOPE", raising=False)
    return Flujo


def test_iniciar_sesion_sin_client_secret(rutas) -> None:
    with pytest.raises(CredencialesFaltantesError, match="No se encontró"):
        iniciar_sesion(rutas)


def test_iniciar_sesion_con_client_secret_que_no_es_de_escritorio(rutas) -> None:
    _escribir_client_secret(rutas.client_secret, tipo="web")
    with pytest.raises(CredencialesFaltantesError, match="App de escritorio"):
        iniciar_sesion(rutas)


def test_iniciar_sesion_guarda_el_token_y_deja_elegir_cuenta(rutas, flujo_falso) -> None:
    _escribir_client_secret(rutas.client_secret)
    iniciar_sesion(rutas, abrir_navegador=False)

    assert flujo_falso.ultimo_pedido["prompt"] == "select_account consent"
    assert flujo_falso.ultimo_pedido["port"] == 0
    assert flujo_falso.ultimo_pedido["open_browser"] is False
    assert os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] == "1"
    guardado = json.loads(rutas.token.read_text(encoding="utf-8"))
    assert guardado["refresh_token"] == "renovacion-nueva"
    assert guardado["scopes"] == sorted(SCOPES_INICIO)  # el Calendar y mandar mails
    assert SCOPE_GMAIL_ENVIAR in guardado["scopes"]
    # El token recién guardado se puede volver a cargar sin abrir el navegador.
    assert cargar_credenciales(rutas.token).token == "acceso-nuevo"
    assert cargar_credenciales(rutas.token, scopes=(SCOPE_GMAIL_ENVIAR,)).token == "acceso-nuevo"


def test_un_token_de_antes_sin_gmail_sirve_para_el_calendar_pero_no_para_mandar_mails(rutas) -> None:
    _escribir_token(rutas.token, scopes=list(SCOPES_CALENDAR))
    assert cargar_credenciales(rutas.token).token
    with pytest.raises(SesionRequeridaError, match="permisos nuevos"):
        cargar_credenciales(rutas.token, scopes=(SCOPE_GMAIL_ENVIAR,))


def test_iniciar_sesion_con_permisos_sin_marcar_no_guarda_nada(rutas, flujo_falso) -> None:
    _escribir_client_secret(rutas.client_secret)
    flujo_falso.otorgados = (SCOPES_CALENDAR[1],)
    with pytest.raises(SesionRequeridaError, match="marcá todas"):
        iniciar_sesion(rutas, abrir_navegador=False)
    assert not rutas.token.exists()


def test_iniciar_sesion_cancelado(rutas, flujo_falso) -> None:
    _escribir_client_secret(rutas.client_secret)
    flujo_falso.error = AccessDeniedError()
    with pytest.raises(SesionRequeridaError, match="No se completó"):
        iniciar_sesion(rutas, abrir_navegador=False)


def test_iniciar_sesion_sin_token_de_renovacion(rutas, flujo_falso) -> None:
    _escribir_client_secret(rutas.client_secret)
    flujo_falso.refresh_token = None
    with pytest.raises(SesionRequeridaError, match="renovar la sesión"):
        iniciar_sesion(rutas, abrir_navegador=False)
    assert not rutas.token.exists()


# --- Cerrar sesión -------------------------------------------------------------------------


def test_cerrar_sesion_revoca_y_borra_el_token(rutas, monkeypatch) -> None:
    _escribir_token(rutas.token)
    revocados: list[str] = []
    monkeypatch.setattr(sesion_google, "_revocar_en_google", lambda token: revocados.append(token))

    resultado = cerrar_sesion(rutas)
    assert resultado.habia_sesion and resultado.revocada_en_google
    assert revocados == ["renovacion-1"]
    assert not rutas.token.exists()


def test_cerrar_sesion_sin_internet_igual_borra_el_token(rutas, monkeypatch) -> None:
    _escribir_token(rutas.token)

    def sin_red(token):
        raise OSError("Network is unreachable")

    monkeypatch.setattr(sesion_google, "_revocar_en_google", sin_red)
    resultado = cerrar_sesion(rutas)
    assert resultado.habia_sesion and not resultado.revocada_en_google
    assert not rutas.token.exists()


def test_cerrar_sesion_sin_sesion(rutas) -> None:
    resultado = cerrar_sesion(rutas)
    assert not resultado.habia_sesion


# --- Desde la pantalla: la dirección de Google, el tiempo máximo y cuándo se inició sesión ---------------


def test_desde_la_pantalla_pasa_la_direccion_en_vez_de_abrir_el_navegador(rutas, flujo_falso) -> None:
    _escribir_client_secret(rutas.client_secret)
    direcciones: list[str] = []
    antes = datetime.now(timezone.utc)

    iniciar_sesion(rutas, al_tener_url=direcciones.append, espera_maxima=600)

    assert direcciones == ["https://accounts.google.com/o/oauth2/auth?prueba=1"]
    pedido = flujo_falso.ultimo_pedido
    assert pedido["timeout_seconds"] == 600 and pedido["authorization_prompt_message"] is None
    assert pedido["browser"].startswith("turnos-login-")
    iniciada = sesion_google.inicio_de_sesion(rutas)
    assert iniciada is not None and antes <= iniciada <= datetime.now(timezone.utc)


def test_desde_la_consola_abre_el_navegador_y_tambien_anota_cuando(rutas, flujo_falso) -> None:
    _escribir_client_secret(rutas.client_secret)
    iniciar_sesion(rutas, abrir_navegador=False)
    pedido = flujo_falso.ultimo_pedido
    assert "browser" not in pedido and pedido["timeout_seconds"] is None
    assert sesion_google.inicio_de_sesion(rutas) is not None


def test_si_no_se_termina_a_tiempo_lo_dice(rutas, flujo_falso) -> None:
    from google_auth_oauthlib.flow import WSGITimeoutError

    _escribir_client_secret(rutas.client_secret)
    flujo_falso.error = WSGITimeoutError("Timed out")
    with pytest.raises(SesionRequeridaError, match="Pasaron 10 minutos sin terminar"):
        iniciar_sesion(rutas, al_tener_url=lambda _u: None, espera_maxima=600)
    assert sesion_google.inicio_de_sesion(rutas) is None and not rutas.token.exists()


def test_cuando_se_inicio_sesion_y_cerrar_sesion_lo_borra(rutas, monkeypatch) -> None:
    assert sesion_google.inicio_de_sesion(rutas) is None
    momento = datetime(2026, 12, 6, 19, 40, tzinfo=timezone.utc)
    sesion_google.anotar_inicio_de_sesion(rutas, momento)
    assert sesion_google.inicio_de_sesion(rutas) == momento
    (rutas.token.parent / sesion_google.NOMBRE_SESION).write_text("{roto", encoding="utf-8")
    assert sesion_google.inicio_de_sesion(rutas) is None

    sesion_google.anotar_inicio_de_sesion(rutas, momento)
    _escribir_token(rutas.token)
    monkeypatch.setattr(sesion_google, "_revocar_en_google", lambda token: None)
    cerrar_sesion(rutas)
    assert sesion_google.inicio_de_sesion(rutas) is None
    assert not (rutas.token.parent / sesion_google.NOMBRE_SESION).exists()


def test_permisos_que_faltan_en_el_token_guardado(rutas) -> None:
    assert sesion_google.permisos_que_faltan(rutas) == []  # sin token: lo avisa la sincronización
    _escribir_token(rutas.token, scopes=SCOPES_CALENDAR)  # uno de antes de los mails y la hoja
    assert sesion_google.permisos_que_faltan(rutas) == sorted([SCOPE_GMAIL_ENVIAR, sesion_google.SCOPE_HOJA])
    _escribir_token(rutas.token, scopes=SCOPES_INICIO)
    assert sesion_google.permisos_que_faltan(rutas) == []
    rutas.token.write_text("[]", encoding="utf-8")
    assert sesion_google.permisos_que_faltan(rutas) == []


# --- Cuándo vence: lo dice Google al dar el permiso (solo si vence, como en modo Prueba) ---------------------


def test_en_modo_prueba_google_dice_cuando_vence(rutas, flujo_falso) -> None:
    _escribir_client_secret(rutas.client_secret)
    flujo_falso.respuesta = {"refresh_token": "renovacion-nueva", "refresh_token_expires_in": 604799}
    iniciar_sesion(rutas, abrir_navegador=False)
    iniciada = sesion_google.inicio_de_sesion(rutas)
    assert sesion_google.vencimiento_de_sesion(rutas) == iniciada + timedelta(seconds=604799)


def test_con_la_app_publicada_no_vence(rutas, flujo_falso) -> None:
    _escribir_client_secret(rutas.client_secret)
    flujo_falso.respuesta = {"refresh_token": "renovacion-nueva", "expires_in": 3599}
    iniciar_sesion(rutas, abrir_navegador=False)
    assert sesion_google.inicio_de_sesion(rutas) is not None
    assert sesion_google.vencimiento_de_sesion(rutas) is None


def test_una_sesion_anotada_antes_vence_a_los_7_dias(rutas) -> None:
    momento = datetime(2026, 12, 6, 19, 40, tzinfo=timezone.utc)
    ruta = rutas.token.parent / sesion_google.NOMBRE_SESION
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps({"iniciada": momento.isoformat()}), encoding="utf-8")  # como se guardaba antes
    assert sesion_google.vencimiento_de_sesion(rutas) == momento + timedelta(days=7)
    sin_sesion = RutasCredenciales(rutas.client_secret, rutas.token.parent / "otra" / "token.json")
    assert sesion_google.vencimiento_de_sesion(sin_sesion) is None
