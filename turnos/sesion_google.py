"""Inicio de sesión con Google (OAuth 2.0) y manejo del token local (RNF3).

Pensado para una app de escritorio (cliente OAuth "App de escritorio" de Google Cloud): la
primera vez se abre el navegador para elegir la cuenta y aceptar los permisos, el token queda
guardado en ``credenciales/token.json`` (ignorado por Git) y después se renueva solo. Con la
app en modo Producción no vence; en modo Prueba Google lo invalida a los 7 días y
cargar_credenciales pide volver a iniciar sesión con un mensaje claro. Para avisar antes, se anota
cuándo se inició sesión y cuándo vence (``credenciales/sesion.json``): Google lo dice al dar el permiso
(``refresh_token_expires_in``, solo si vence). Si no lo dice, la app está publicada y no se avisa.
"""

from __future__ import annotations

import itertools
import json
import os
import tempfile
import urllib.parse
import urllib.request
import webbrowser
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from google.auth.exceptions import RefreshError, TransportError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow, WSGITimeoutError
from oauthlib.oauth2.rfc6749.errors import OAuth2Error

from turnos.modelos import ConfigSistema

# Permisos mínimos para la Etapa 2: leer y escribir eventos, y leer calendarios y colores.
# Al sumar Google Sheets (Etapa 5) se agrega su permiso acá y el sistema pide iniciar
# sesión una sola vez más (cargar_credenciales detecta que falta).
SCOPES_CALENDAR: tuple[str, ...] = (
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.readonly",
)
# Mandar mails (solo mandar: no lee ni borra nada del correo), para avisar los cambios de Avanzados.
SCOPE_GMAIL_ENVIAR = "https://www.googleapis.com/auth/gmail.send"
# La hoja de clientas (RF20): solo los archivos que crea el sistema, ningún otro de Drive.
SCOPE_HOJA = "https://www.googleapis.com/auth/drive.file"
# Al iniciar sesión se piden todos. El Calendar sigue andando con un token de antes que no tiene los otros:
# solo los mails y la hoja esperan a que se vuelva a iniciar sesión.
SCOPES_INICIO: tuple[str, ...] = (*SCOPES_CALENDAR, SCOPE_GMAIL_ENVIAR, SCOPE_HOJA)
CLIENT_SECRET_POR_DEFECTO = "credenciales/client_secret.json"
NOMBRE_TOKEN = "token.json"
NOMBRE_SESION = "sesion.json"  # cuándo se inició sesión (para avisar antes de que venza en modo Prueba)
DURACION_EN_PRUEBA = timedelta(days=7)
URL_REVOCAR_TOKEN = "https://oauth2.googleapis.com/revoke"

MENSAJE_LINK_LOGIN = (
    "Si el navegador no se abre solo, copiá este enlace en el navegador para iniciar sesión "
    "con Google:\n{url}"
)
MENSAJE_LOGIN_EXITOSO = (
    "Listo, ya iniciaste sesión. Podés cerrar esta pestaña y volver al sistema de turnos."
)


class ErrorGoogle(Exception):
    """Error al hablar con Google, con un mensaje listo para mostrar en pantalla."""

    reintentable: bool = False


class CredencialesFaltantesError(ErrorGoogle):
    """Falta (o no sirve) el archivo client_secret.json del proyecto de Google Cloud."""


class SesionRequeridaError(ErrorGoogle):
    """Hay que (volver a) iniciar sesión con Google (RNF3)."""


class SinConexionError(ErrorGoogle):
    """No hay internet o Google no responde: se reintenta en el próximo ciclo (RNF4)."""

    reintentable = True


class ErrorTemporalGoogleError(ErrorGoogle):
    """Google pidió esperar (límite de uso) o tuvo un error interno: se puede reintentar."""

    reintentable = True


@dataclass(frozen=True)
class RutasCredenciales:
    client_secret: Path
    token: Path


@dataclass(frozen=True)
class ResultadoCierreSesion:
    habia_sesion: bool
    revocada_en_google: bool


def rutas_credenciales(config: ConfigSistema, base: str | Path = ".") -> RutasCredenciales:
    """Ubica client_secret.json y token.json (en la misma carpeta) a partir de la config.

    Las rutas relativas se resuelven desde ``base``, que debería ser la carpeta del config.json.
    """
    ruta = Path(config.credenciales_path or CLIENT_SECRET_POR_DEFECTO)
    if not ruta.is_absolute():
        ruta = Path(base) / ruta
    return RutasCredenciales(client_secret=ruta, token=ruta.parent / NOMBRE_TOKEN)


def _como_conjunto_scopes(valor: Any) -> set[str]:
    if not valor:
        return set()
    if isinstance(valor, str):
        return set(valor.split())
    return {str(s) for s in valor}


def _escribir_archivo_privado(ruta: Path, contenido: str) -> None:
    """Escribe de forma atómica y, donde se puede, legible solo por el usuario actual."""
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=ruta.parent,
            prefix=f".{ruta.name}.",
            suffix=".tmp",
            delete=False,
        ) as fh:
            tmp_path = Path(fh.name)
            fh.write(contenido)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, ruta)
    except OSError:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


def guardar_token(
    credenciales: Credentials,
    ruta_token: str | Path,
    scopes_otorgados: Iterable[str] | None = None,
) -> None:
    """Guarda el token en disco. Si se conocen los permisos realmente otorgados, guarda esos."""
    data = json.loads(credenciales.to_json())
    if scopes_otorgados is not None:
        data["scopes"] = sorted(scopes_otorgados)
    _escribir_archivo_privado(Path(ruta_token), json.dumps(data, indent=2) + "\n")


def cargar_credenciales(
    ruta_token: str | Path,
    scopes: Sequence[str] = SCOPES_CALENDAR,
) -> Credentials:
    """Carga el token guardado y lo renueva si venció, sin abrir el navegador.

    - SesionRequeridaError: nunca se inició sesión, el token se revocó o venció sin poder
      renovarse, o hacen falta permisos nuevos.
    - SinConexionError: no hay internet para renovarlo (el sistema igual arranca, RNF4).
    """
    path = Path(ruta_token)
    if not path.exists():
        raise SesionRequeridaError(
            "Todavía no se inició sesión con Google. Iniciá sesión para conectar el calendario."
        )
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(info, dict):
            raise ValueError("El token no es un objeto JSON.")
        credenciales = Credentials.from_authorized_user_info(info)
    except (OSError, ValueError, TypeError) as exc:
        raise SesionRequeridaError(
            "El archivo de sesión de Google está dañado. Volvé a iniciar sesión."
        ) from exc

    if not _como_conjunto_scopes(credenciales.scopes) >= set(scopes):
        raise SesionRequeridaError(
            "El sistema necesita permisos nuevos de Google. Volvé a iniciar sesión para aceptarlos."
        )
    if credenciales.valid:
        return credenciales
    if not credenciales.refresh_token:
        raise SesionRequeridaError("La sesión de Google venció. Volvé a iniciar sesión.")

    try:
        credenciales.refresh(Request())
    except RefreshError as exc:
        if getattr(exc, "retryable", False):
            raise ErrorTemporalGoogleError(
                "Google no pudo renovar la sesión en este momento. Se reintenta automáticamente."
            ) from exc
        raise SesionRequeridaError(
            "La sesión de Google venció o fue revocada. Volvé a iniciar sesión."
        ) from exc
    except TransportError as exc:
        raise SinConexionError(
            "No hay conexión a internet para renovar la sesión de Google. "
            "Se reintenta automáticamente."
        ) from exc

    guardar_token(credenciales, path)
    return credenciales


def _leer_client_secret(ruta: Path) -> dict[str, Any]:
    if not ruta.exists():
        raise CredencialesFaltantesError(
            f"No se encontró el archivo de credenciales de Google en '{ruta}'. Descargalo desde "
            "Google Cloud (cliente OAuth de tipo 'App de escritorio') y guardalo con ese nombre. "
            "Los pasos están en el README."
        )
    try:
        data = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CredencialesFaltantesError(
            f"El archivo '{ruta}' no es un JSON válido descargado de Google Cloud."
        ) from exc
    if not isinstance(data, dict) or "installed" not in data:
        raise CredencialesFaltantesError(
            f"El archivo '{ruta}' no es de un cliente OAuth de tipo 'App de escritorio'. "
            "En Google Cloud creá un cliente OAuth eligiendo 'App de escritorio' y descargá ese JSON."
        )
    return data


class _AnotarDireccion(webbrowser.BaseBrowser):
    """«Navegador» que no abre nada: le pasa la dirección de Google a la pantalla, que la abre en una pestaña."""

    def __init__(self, nombre: str, anotar: Callable[[str], None]) -> None:
        super().__init__(nombre)
        self._anotar = anotar

    def open(self, url: str, new: int = 0, autoraise: bool = True) -> bool:  # noqa: A003, FBT001, FBT002
        self._anotar(url)
        return True


_NUMERO_DE_LOGIN = itertools.count(1)


def iniciar_sesion(
    rutas: RutasCredenciales,
    scopes: Sequence[str] = SCOPES_INICIO,
    abrir_navegador: bool = True,
    *,
    al_tener_url: Callable[[str], None] | None = None,
    espera_maxima: float | None = None,
) -> Credentials:
    """Abre el navegador para iniciar sesión con Google y guarda el token (RNF3).

    Siempre deja elegir la cuenta, así que también sirve para cambiar de la cuenta personal
    (calendario de prueba) a la del local. Desde la pantalla, ``al_tener_url`` recibe la dirección
    de Google en lugar de abrir el navegador, y ``espera_maxima`` (segundos) corta si no se termina.
    """
    configuracion_cliente = _leer_client_secret(rutas.client_secret)
    # Google puede devolver los permisos en otro orden o con casillas sin marcar: se controla
    # abajo con un mensaje claro en lugar de la advertencia genérica de oauthlib.
    os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")
    flujo = InstalledAppFlow.from_client_config(configuracion_cliente, scopes=list(scopes))
    opciones: dict[str, Any] = {"open_browser": abrir_navegador, "authorization_prompt_message": MENSAJE_LINK_LOGIN}
    if al_tener_url is not None:
        nombre = f"turnos-login-{next(_NUMERO_DE_LOGIN)}"
        webbrowser.register(nombre, None, _AnotarDireccion(nombre, al_tener_url))
        opciones = {"open_browser": True, "browser": nombre, "authorization_prompt_message": None}
    try:
        credenciales = flujo.run_local_server(
            host="localhost",
            port=0,
            success_message=MENSAJE_LOGIN_EXITOSO,
            prompt="select_account consent",
            timeout_seconds=espera_maxima,
            **opciones,
        )
    except WSGITimeoutError as exc:
        minutos = round((espera_maxima or 0) / 60)
        raise SesionRequeridaError(
            f"Pasaron {minutos} minutos sin terminar el inicio de sesión con Google. Probá de nuevo."
        ) from exc
    except OAuth2Error as exc:
        raise SesionRequeridaError(
            "No se completó el inicio de sesión con Google (se canceló o no se aceptaron los "
            "permisos). Probá de nuevo."
        ) from exc
    except OSError as exc:
        raise SinConexionError(
            "No se pudo completar el inicio de sesión: revisá la conexión a internet y probá de nuevo."
        ) from exc

    otorgados = _como_conjunto_scopes(getattr(credenciales, "granted_scopes", None)) or set(scopes)
    faltantes = sorted(set(scopes) - otorgados)
    if faltantes:
        raise SesionRequeridaError(
            "Google no otorgó todos los permisos necesarios. Volvé a iniciar sesión y marcá todas "
            f"las casillas de permisos (faltan: {', '.join(faltantes)})."
        )
    if not credenciales.refresh_token:
        raise SesionRequeridaError(
            "Google no devolvió el permiso para renovar la sesión sola. Volvé a iniciar sesión."
        )
    guardar_token(credenciales, rutas.token, scopes_otorgados=otorgados)
    anotar_inicio_de_sesion(rutas, vigencia=vigencia_del_permiso(flujo))
    return credenciales


def vigencia_del_permiso(flujo: Any) -> timedelta | None:
    """Cuánto dura el permiso que acaba de dar Google, según su respuesta (``refresh_token_expires_in``). Solo
    viene cuando vence, como en modo Prueba (7 días); si no viene, la app está publicada y la sesión no vence."""
    respuesta = getattr(getattr(flujo, "oauth2session", None), "token", None)
    if not isinstance(respuesta, Mapping):
        return None
    try:
        segundos = int(respuesta.get("refresh_token_expires_in"))
    except (TypeError, ValueError):
        return None
    return timedelta(seconds=segundos) if segundos > 0 else None


def permisos_que_faltan(rutas: RutasCredenciales, scopes: Sequence[str] = SCOPES_INICIO) -> list[str]:
    """Los permisos del sistema que el token guardado no tiene (por ejemplo, uno de antes de los mails).

    Vacío si no hay token: eso ya lo avisa la sincronización."""
    try:
        info = json.loads(rutas.token.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(info, dict):
        return []
    return sorted(set(scopes) - _como_conjunto_scopes(info.get("scopes")))


def _ruta_sesion(rutas: RutasCredenciales) -> Path:
    return rutas.token.parent / NOMBRE_SESION


def anotar_inicio_de_sesion(rutas: RutasCredenciales, momento: datetime | None = None, *,
                            vigencia: timedelta | None = DURACION_EN_PRUEBA) -> None:
    """Anota cuándo se inició sesión y cuándo vence (``vigencia`` None: no vence, la app está publicada)."""
    momento = momento or datetime.now(timezone.utc)
    vence = (momento + vigencia).isoformat() if vigencia else None
    _escribir_archivo_privado(_ruta_sesion(rutas), json.dumps({"iniciada": momento.isoformat(), "vence": vence}) + "\n")


def vencimiento_de_sesion(rutas: RutasCredenciales) -> datetime | None:
    """Cuándo vence la sesión de Google: lo que dijo Google al iniciarla. None si no vence (app publicada) o si no
    se sabe cuándo se inició. Una sesión anotada antes de guardar el vencimiento vence a los 7 días (modo Prueba)."""
    try:
        datos = json.loads(_ruta_sesion(rutas).read_text(encoding="utf-8"))
        if "vence" not in datos:
            inicio = inicio_de_sesion(rutas)
            return inicio + DURACION_EN_PRUEBA if inicio else None
        if datos["vence"] is None:
            return None
        momento = datetime.fromisoformat(datos["vence"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return momento if momento.tzinfo else momento.replace(tzinfo=timezone.utc)


def inicio_de_sesion(rutas: RutasCredenciales) -> datetime | None:
    """Cuándo se inició sesión con Google por última vez (None si no se sabe: un token de antes de anotarlo)."""
    try:
        datos = json.loads(_ruta_sesion(rutas).read_text(encoding="utf-8"))
        momento = datetime.fromisoformat(datos["iniciada"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return momento if momento.tzinfo else momento.replace(tzinfo=timezone.utc)


def _revocar_en_google(token: str, timeout_segundos: float = 10.0) -> None:
    datos = urllib.parse.urlencode({"token": token}).encode("ascii")
    solicitud = urllib.request.Request(
        URL_REVOCAR_TOKEN,
        data=datos,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(solicitud, timeout=timeout_segundos) as respuesta:
        respuesta.read()


def cerrar_sesion(rutas: RutasCredenciales) -> ResultadoCierreSesion:
    """Borra el token local y le pide a Google que lo revoque (si hay internet).

    La sesión local se borra siempre, aunque no haya conexión para avisarle a Google.
    """
    path = rutas.token
    _ruta_sesion(rutas).unlink(missing_ok=True)
    if not path.exists():
        return ResultadoCierreSesion(habia_sesion=False, revocada_en_google=False)

    token: str | None = None
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(info, dict):
            token = info.get("refresh_token") or info.get("token")
    except (OSError, ValueError):
        token = None
    path.unlink(missing_ok=True)

    revocada = False
    if token:
        try:
            _revocar_en_google(token)
            revocada = True
        except (OSError, ValueError):
            # Sin internet o token ya inválido: la sesión local igual quedó cerrada.
            revocada = False
    return ResultadoCierreSesion(habia_sesion=True, revocada_en_google=revocada)
