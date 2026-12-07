"""Hoja de Google Sheets con la lista de clientas (RF20): del sistema a la hoja, cuando se pide.

Cada fila lleva el número de la clienta en el sistema en una columna oculta: así, aunque en la hoja se ordenen las
filas o se agreguen columnas a la derecha, cada clienta se actualiza en su fila y nunca se duplica. Lo que se
escriba a mano en la hoja no vuelve al sistema (va en un solo sentido).

El permiso de Google es ``drive.file``: el sistema solo ve los archivos que creó él (esta hoja), ningún otro.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import httplib2
from google.auth.exceptions import RefreshError, TransportError
from googleapiclient.errors import HttpError

from turnos.clientas import listar_clientas
from turnos.config import ConfigError, cargar_config
from turnos.modelos import Clienta, ConfigSistema
from turnos.repositorio import Repositorio
from turnos.sesion_google import (
    SCOPE_HOJA,
    ErrorGoogle,
    ErrorTemporalGoogleError,
    SesionRequeridaError,
    SinConexionError,
    cargar_credenciales,
    rutas_credenciales,
)
from turnos.telefonos import formatear_telefono_visual

TITULO_ARCHIVO = "Clientas - Sistema de turnos"
TITULO_PESTANA = "Clientas"
ENCABEZADO = ["Nombre", "Apellido", "Teléfono", "N.º en el sistema"]
COLUMNA_ID = 3  # la D, oculta
CLAVE_ID = "hoja_clientas_id"
CLAVE_PESTANA = "hoja_clientas_pestana"
CLAVE_ACTUALIZADA = "hoja_clientas_actualizada"
CLAVE_FIRMA = "hoja_clientas_firma"
TIMEOUT_SEGUNDOS = 30

FALTA_PERMISO = ("Falta darle permiso al sistema para la hoja de Google: tocá «Iniciar sesión con Google» "
                 "arriba (o corré «py -m turnos.cli_google login») y aceptá todos los permisos.")
FALTA_SHEETS_API = ("Falta habilitar Google Sheets API en Google Cloud (APIs y servicios → Biblioteca → "
                    "Google Sheets API → Habilitar).")
SIN_INTERNET = "Sin conexión a internet: probá de nuevo cuando vuelva."
GOOGLE_NO_RESPONDE = "Google Sheets no está respondiendo bien: probá de nuevo en un rato."
_LIMITE_DE_USO = ("rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded", "RATE_LIMIT_EXCEEDED",
                  "RESOURCE_EXHAUSTED")


class HojaNoEncontradaError(ErrorGoogle):
    """La hoja guardada ya no existe o es de otra cuenta: se crea una nueva."""


@dataclass(frozen=True)
class ResultadoHoja:
    total: int
    nuevas: int
    cambiadas: int
    creada: bool  # se creó la hoja (la primera vez, o porque la anterior ya no estaba)
    habia_otra: bool  # había una hoja guardada que ya no está (borrada, o de otra cuenta de Google)
    url: str


@dataclass(frozen=True)
class EstadoHoja:
    url: str
    excel: str
    actualizada: datetime
    al_dia: bool  # la lista no cambió desde la última vez que se pasó


def url_de(hoja_id: str) -> str:
    return f"https://docs.google.com/spreadsheets/d/{hoja_id}/edit"


def url_excel(hoja_id: str) -> str:
    """Baja la hoja como Excel (.xlsx) desde el navegador, con la cuenta de Google ya iniciada."""
    return f"https://docs.google.com/spreadsheets/d/{hoja_id}/export?format=xlsx"


def _mensaje_http(exc: Any) -> str:
    contenido = getattr(exc, "content", b"")
    texto = contenido.decode("utf-8", "replace") if isinstance(contenido, bytes) else str(contenido)
    try:
        error = json.loads(texto).get("error", {})
        return json.dumps(error, ensure_ascii=False) if isinstance(error, dict) else texto
    except ValueError:
        return texto


class ClienteHoja:
    """Lo poco que hace falta de la API de Google Sheets, con los errores en palabras."""

    def __init__(self, servicio: Any, reintentos: int = 2) -> None:
        self.servicio = servicio
        self.reintentos = reintentos

    def _ejecutar(self, solicitud: Any) -> Any:
        try:
            return solicitud.execute(num_retries=self.reintentos)
        except HttpError as exc:
            raise self._traducir(exc) from exc
        except RefreshError as exc:
            raise SesionRequeridaError("La sesión de Google venció o fue revocada. Volvé a iniciar sesión.") from exc
        except (TransportError, httplib2.HttpLib2Error, OSError) as exc:
            raise SinConexionError(SIN_INTERNET) from exc

    @staticmethod
    def _traducir(exc: Any) -> ErrorGoogle:
        estado = int(getattr(getattr(exc, "resp", None), "status", 0) or 0)
        detalle = _mensaje_http(exc)
        if estado == 401:
            return SesionRequeridaError("Google rechazó la sesión guardada. Volvé a iniciar sesión.")
        if any(s in detalle for s in ("accessNotConfigured", "SERVICE_DISABLED", "has not been used", "is disabled")):
            return ErrorGoogle(FALTA_SHEETS_API)
        if "insufficient" in detalle.lower() and "scope" in detalle.lower():
            return SesionRequeridaError(FALTA_PERMISO)
        if estado == 429 or estado >= 500 or any(m in detalle for m in _LIMITE_DE_USO):
            return ErrorTemporalGoogleError(GOOGLE_NO_RESPONDE)
        if estado in (403, 404):  # borrada del todo, o de otra cuenta: el sistema no la puede ver
            return HojaNoEncontradaError("La hoja de Google ya no está: tocá «Actualizar» para crear una nueva.")
        return ErrorGoogle(f"Google Sheets no aceptó el pedido ({estado}): {detalle[:200]}")

    def crear(self) -> tuple[str, int]:
        """Crea el archivo con la pestaña de clientas (encabezado fijo, en negrita) y la columna del número oculta."""
        cuerpo = {
            "properties": {"title": TITULO_ARCHIVO, "locale": "es_AR",
                           "timeZone": "America/Argentina/Buenos_Aires"},
            "sheets": [{"properties": {"title": TITULO_PESTANA, "gridProperties": {"frozenRowCount": 1}}}],
        }
        try:
            creada = self._ejecutar(self.servicio.spreadsheets().create(
                body=cuerpo, fields="spreadsheetId,sheets.properties.sheetId"))
        except HojaNoEncontradaError as exc:
            raise ErrorGoogle("Google no dejó crear la hoja en la cuenta con la que se inició sesión.") from exc
        hoja_id, pestana_id = creada["spreadsheetId"], creada["sheets"][0]["properties"]["sheetId"]
        columnas = [(0, 170), (1, 170), (2, 200)]
        pedidos: list[dict[str, Any]] = [
            {"repeatCell": {"range": {"sheetId": pestana_id, "startRowIndex": 0, "endRowIndex": 1},
                            "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
                            "fields": "userEnteredFormat.textFormat.bold"}},
            {"updateDimensionProperties": {
                "range": {"sheetId": pestana_id, "dimension": "COLUMNS", "startIndex": COLUMNA_ID,
                          "endIndex": COLUMNA_ID + 1},
                "properties": {"hiddenByUser": True}, "fields": "hiddenByUser"}},
            *({"updateDimensionProperties": {
                "range": {"sheetId": pestana_id, "dimension": "COLUMNS", "startIndex": i, "endIndex": i + 1},
                "properties": {"pixelSize": ancho}, "fields": "pixelSize"}} for i, ancho in columnas),
        ]
        self._ejecutar(self.servicio.spreadsheets().batchUpdate(spreadsheetId=hoja_id, body={"requests": pedidos}))
        return hoja_id, pestana_id

    def titulo_pestana(self, hoja_id: str, pestana_id: int) -> str:
        """El nombre de la pestaña ahora (por si se cambió en la hoja). HojaNoEncontradaError si ya no está."""
        datos = self._ejecutar(self.servicio.spreadsheets().get(
            spreadsheetId=hoja_id, fields="sheets.properties(sheetId,title)"))
        for pestana in datos.get("sheets", []):
            propiedades = pestana.get("properties", {})
            if propiedades.get("sheetId") == pestana_id:
                return propiedades["title"]
        raise HojaNoEncontradaError("La pestaña de las clientas ya no está.")

    def leer(self, hoja_id: str, titulo: str) -> list[list[str]]:
        """Las filas debajo del encabezado (de la columna A a la del número)."""
        datos = self._ejecutar(self.servicio.spreadsheets().values().get(
            spreadsheetId=hoja_id, range=f"{_pestana(titulo)}!A2:D"))
        return [[str(v) for v in fila] for fila in datos.get("values", [])]

    def escribir(self, hoja_id: str, titulo: str, filas: dict[int, Sequence[Any]]) -> None:
        """Escribe cada fila (número de fila → valores) tal cual, sin interpretar fórmulas ni números."""
        if not filas:
            return
        datos = [{"range": f"{_pestana(titulo)}!A{n}:D{n}", "values": [list(valores)]} for n, valores in sorted(filas.items())]
        self._ejecutar(self.servicio.spreadsheets().values().batchUpdate(
            spreadsheetId=hoja_id, body={"valueInputOption": "RAW", "data": datos}))

    def ordenar(self, hoja_id: str, pestana_id: int) -> None:
        """Por nombre y apellido, como la lista del sistema. Las filas se mueven enteras (con lo agregado a mano)."""
        pedido = {"sortRange": {"range": {"sheetId": pestana_id, "startRowIndex": 1},
                                "sortSpecs": [{"dimensionIndex": 0, "sortOrder": "ASCENDING"},
                                              {"dimensionIndex": 1, "sortOrder": "ASCENDING"}]}}
        self._ejecutar(self.servicio.spreadsheets().batchUpdate(spreadsheetId=hoja_id, body={"requests": [pedido]}))


def _pestana(titulo: str) -> str:
    """El nombre de la pestaña como va en un rango («'Clientas'», con las comillas simples duplicadas)."""
    return "'" + titulo.replace("'", "''") + "'"


def _fila(clienta: Clienta) -> list[Any]:
    return [clienta.nombre, clienta.apellido, formatear_telefono_visual(clienta.telefono) or "", clienta.id]


def firma_de(clientas: Sequence[Clienta]) -> str:
    """Resume la lista: si cambia una clienta (o se agrega una), cambia la firma."""
    datos = sorted((c.id, c.nombre, c.apellido, c.telefono or "") for c in clientas)
    return hashlib.sha256(json.dumps(datos, ensure_ascii=False).encode("utf-8")).hexdigest()


def actualizar_hoja(repo: Repositorio, cliente: ClienteHoja, ahora: datetime) -> ResultadoHoja:
    """Pasa la lista de clientas a la hoja (la crea si todavía no hay o si la anterior ya no está)."""
    clientas = listar_clientas(repo.conexion)
    hoja_id = repo.leer_estado(CLAVE_ID)
    pestana_texto = repo.leer_estado(CLAVE_PESTANA)
    habia_otra = bool(hoja_id)
    creada = False
    titulo = None
    if hoja_id and pestana_texto is not None:
        try:
            pestana_id = int(pestana_texto)
            titulo = cliente.titulo_pestana(hoja_id, pestana_id)
        except (ValueError, HojaNoEncontradaError):
            titulo = None
    if titulo is None:
        hoja_id, pestana_id = cliente.crear()
        titulo, creada = TITULO_PESTANA, True
        repo.guardar_estado(CLAVE_ID, hoja_id)
        repo.guardar_estado(CLAVE_PESTANA, str(pestana_id))
        repo.commit()

    filas = [] if creada else cliente.leer(hoja_id, titulo)
    en_la_hoja: dict[int, tuple[int, list[str]]] = {}
    for i, fila in enumerate(filas):
        numero = "".join(ch for ch in fila[COLUMNA_ID] if ch.isdigit()) if len(fila) > COLUMNA_ID else ""
        if numero:  # «1.234» si la hoja le puso separador de miles
            en_la_hoja.setdefault(int(numero), (i + 2, (fila + ["", "", ""])[:3]))
    ultima = len(filas) + 1  # el encabezado es la fila 1
    a_escribir: dict[int, list[Any]] = {1: ENCABEZADO} if creada else {}
    nuevas = cambiadas = 0
    for c in clientas:
        valores = _fila(c)
        if c.id in en_la_hoja:
            numero_fila, actuales = en_la_hoja[c.id]
            if actuales != [str(v) for v in valores[:3]]:
                a_escribir[numero_fila] = valores
                cambiadas += 1
        else:
            ultima += 1
            a_escribir[ultima] = valores
            nuevas += 1
    cliente.escribir(hoja_id, titulo, a_escribir)
    if nuevas or cambiadas:  # un nombre cambiado también puede cambiar de lugar
        cliente.ordenar(hoja_id, pestana_id)

    repo.guardar_estado(CLAVE_ACTUALIZADA, ahora.replace(microsecond=0).isoformat())
    repo.guardar_estado(CLAVE_FIRMA, firma_de(clientas))
    repo.commit()
    return ResultadoHoja(total=len(clientas), nuevas=nuevas, cambiadas=cambiadas, creada=creada,
                         habia_otra=creada and habia_otra, url=url_de(hoja_id))


def estado_de_la_hoja(repo: Repositorio, clientas: Sequence[Clienta]) -> EstadoHoja | None:
    """La hoja que hay (None si todavía no se creó) y si está al día con ``clientas``."""
    hoja_id = repo.leer_estado(CLAVE_ID)
    actualizada = repo.leer_estado(CLAVE_ACTUALIZADA)
    if not hoja_id or not actualizada:
        return None
    return EstadoHoja(url=url_de(hoja_id), excel=url_excel(hoja_id), actualizada=datetime.fromisoformat(actualizada),
                      al_dia=repo.leer_estado(CLAVE_FIRMA) == firma_de(clientas))


def por_que(exc: BaseException) -> str:
    """El problema en palabras, con lo que hay que hacer."""
    if isinstance(exc, SinConexionError):
        return SIN_INTERNET
    if isinstance(exc, ErrorTemporalGoogleError):
        return GOOGLE_NO_RESPONDE
    if isinstance(exc, ErrorGoogle):
        return str(exc)
    if isinstance(exc, (OSError, TimeoutError)) or type(exc).__name__ == "ServerNotFoundError":
        return SIN_INTERNET
    return f"No se pudo actualizar la hoja: {exc}"


# ---------------------------------------------------------------- conexión con Google
def crear_cliente(config: ConfigSistema, base: str | Path = ".") -> ClienteHoja:
    """Con el token guardado. SesionRequeridaError si falta el permiso de la hoja (hay que volver a iniciar sesión)."""
    import google_auth_httplib2
    import httplib2
    from googleapiclient.discovery import build

    try:
        credenciales = cargar_credenciales(rutas_credenciales(config, base).token, scopes=(SCOPE_HOJA,))
    except SesionRequeridaError as exc:
        raise SesionRequeridaError(FALTA_PERMISO) from exc
    http = google_auth_httplib2.AuthorizedHttp(credenciales, http=httplib2.Http(timeout=TIMEOUT_SEGUNDOS))
    return ClienteHoja(build("sheets", "v4", http=http, cache_discovery=False, static_discovery=True))


def fabrica_desde_config(config: ConfigSistema, base: Path,
                         ruta_config: str | Path | None = None) -> Callable[[], ClienteHoja]:
    """Crea el cliente de la hoja; con ``ruta_config`` relee la config cada vez (por si cambió la sesión)."""
    def crear() -> ClienteHoja:
        actual = config
        if ruta_config is not None:
            try:
                actual = cargar_config(ruta_config)
            except ConfigError:
                pass
        return crear_cliente(actual, base)

    return crear
