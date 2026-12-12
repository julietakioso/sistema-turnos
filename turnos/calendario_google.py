"""Conexión con Google Calendar: leer, crear, actualizar y borrar eventos (Etapa 2).

Todo lo que entra y sale se maneja en la zona horaria de la configuración
(America/Argentina/Buenos_Aires). Pensado para que la sincronización de la Etapa 3 nunca
duplique turnos ni pise cambios hechos a mano desde el celular:

- Los eventos nuevos llevan un ID generado acá. Si un reintento llega dos veces a Google,
  el segundo choca con el mismo ID y se devuelve el evento ya creado, sin duplicarlo.
- Las ediciones y los borrados aceptan el ``etag`` leído antes (RF12). Si alguien cambió el
  evento en el medio, Google rechaza la escritura y se avisa con EventoCambiadoError.
- Con ``modo_solo_lectura`` (Etapa 7) cualquier escritura se corta antes de llegar a Google.

Colores: desde junio de 2026 Google guarda los 24 colores de eventos como "etiquetas" del
calendario (``labelProperties.eventLabels``, con IDs largos tipo UUID) y los eventos nuevos
llevan ``eventLabelId`` en lugar de ``colorId``. La paleta clásica de ``colors.get`` (11
colores) sigue existiendo para eventos viejos. Por eso el "color" de una empleada puede ser
un colorId clásico ("1" a "11") o el ID de una etiqueta del calendario:

- Al leer, ``EventoCalendar.color`` devuelve la etiqueta si la hay y, si no, el colorId.
- Al escribir una etiqueta se manda ``eventLabelId`` con ``eventLabelVersion=1``. En el resto
  de las ediciones no se manda ``eventLabelVersion``, así Google no toca la etiqueta existente.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import google_auth_httplib2
import httplib2
from google.auth.exceptions import RefreshError, TransportError
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from turnos.modelos import ConfigSistema, Empleada
from turnos.sesion_google import (
    ErrorGoogle,
    ErrorTemporalGoogleError,
    SesionRequeridaError,
    SinConexionError,
    cargar_credenciales,
    rutas_credenciales,
)

REINTENTOS_POR_DEFECTO = 3
TIMEOUT_SEGUNDOS = 30
MAX_RESULTADOS_POR_PAGINA = 2500
# Google exige IDs en base32hex (letras a-v y dígitos) de 5 a 1024 caracteres.
_PATRON_ID_EVENTO = re.compile(r"[a-v0-9]{5,1024}")
_MOTIVOS_LIMITE_USO = {"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded", "dailyLimitExceeded"}

MENSAJE_SIN_CONEXION = (
    "No hay conexión con Google Calendar (sin internet o Google no responde). "
    "Se reintenta automáticamente."
)
MENSAJE_EVENTO_CAMBIADO = (
    "Alguien modificó este evento en Google Calendar después de que el sistema lo leyó. "
    "No se pisó ese cambio: hay que volver a leer el evento."
)


class EventoNoEncontradoError(ErrorGoogle):
    """El evento no existe o fue borrado de Google Calendar."""


class EventoCambiadoError(ErrorGoogle):
    """El evento cambió después de leerlo: no se pisa ese cambio (RF12)."""

    def __init__(self, mensaje: str, evento_actual: EventoCalendar | None = None) -> None:
        super().__init__(mensaje)
        self.evento_actual = evento_actual


class ModoSoloLecturaError(ErrorGoogle):
    """Se intentó escribir en Google Calendar con modo_solo_lectura activado."""


class _IdEnUsoError(ErrorGoogle):
    """Google ya tiene un evento con ese ID (por ejemplo, por un reintento)."""


@dataclass(frozen=True)
class EventoCalendar:
    """Evento de Google Calendar ya convertido a la zona horaria del sistema."""

    id: str
    titulo: str
    inicio: datetime
    fin: datetime  # Exclusivo. En eventos de día completo es la medianoche del día siguiente.
    todo_el_dia: bool = False
    color_id: str | None = None
    etiqueta_id: str | None = None  # eventLabelId: sistema nuevo de colores de Google (2026)
    descripcion: str | None = None
    evento_recurrente_id: str | None = None  # Ocurrencia de una serie (ej. LIBRE repetido)
    tipo_evento: str = "default"
    estado: str = "confirmed"
    etag: str | None = None
    actualizado: datetime | None = None
    # extendedProperties.private: datos que deja el sistema al crear el evento (no los ven las empleadas).
    propiedades: Mapping[str, str] = field(default_factory=dict, compare=False, hash=False)
    # Tiene notificaciones (las de siempre del calendario, como mail y celular 30 min antes, u otras).
    con_avisos: bool = field(default=False, compare=False)

    @property
    def es_de_serie(self) -> bool:
        return self.evento_recurrente_id is not None

    @property
    def color(self) -> str | None:
        """Color efectivo: la etiqueta (sistema nuevo de Google) o, si no tiene, el colorId."""
        return self.etiqueta_id or self.color_id


@dataclass(frozen=True)
class ColorGoogle:
    """Color de la paleta de eventos que devuelve colors.get."""

    id: str
    fondo: str
    texto: str


@dataclass(frozen=True)
class EtiquetaColor:
    """Etiqueta de color definida en el calendario (labelProperties.eventLabels)."""

    id: str
    fondo: str
    nombre: str | None = None


@dataclass(frozen=True)
class CalendarioGoogle:
    id: str
    nombre: str
    principal: bool
    rol: str  # owner / writer / reader / freeBusyReader
    zona_horaria: str | None = None


@dataclass(frozen=True)
class SerieCalendar:
    """Evento repetido (la serie entera, no una ocurrencia) con sus reglas de repetición."""

    evento: EventoCalendar
    reglas: tuple[str, ...]  # líneas RRULE/EXDATE/RDATE tal como las guarda Google


def nuevo_id_evento() -> str:
    """ID para un evento nuevo, en el formato que acepta Google (hex de un UUID4)."""
    return uuid.uuid4().hex


def validar_id_evento(evento_id: str) -> None:
    if not isinstance(evento_id, str) or not _PATRON_ID_EVENTO.fullmatch(evento_id):
        raise ValueError(
            f"ID de evento inválido: {evento_id!r} (solo letras a-v y dígitos, de 5 a 1024 caracteres)."
        )


def _parsear_fecha_hora(valor: str, tz: ZoneInfo) -> datetime:
    texto = valor.strip()
    if texto[-1:] in ("Z", "z"):
        texto = texto[:-1] + "+00:00"  # datetime.fromisoformat de Python 3.10 no acepta 'Z'
    dt = datetime.fromisoformat(texto)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def _parsear_fecha_hora_opcional(valor: Any, tz: ZoneInfo) -> datetime | None:
    if not valor:
        return None
    try:
        return _parsear_fecha_hora(str(valor), tz)
    except ValueError:
        return None


def _parsear_extremo(dato: Any, tz: ZoneInfo, campo: str) -> tuple[datetime, bool]:
    if isinstance(dato, Mapping):
        if dato.get("dateTime"):
            return _parsear_fecha_hora(str(dato["dateTime"]), tz), False
        if dato.get("date"):
            return datetime.combine(date.fromisoformat(str(dato["date"])), time(0), tzinfo=tz), True
    raise ValueError(f"El evento no tiene '{campo}' con fecha u hora.")


def _texto_o_none(valor: Any) -> str | None:
    if valor is None:
        return None
    texto = str(valor).strip()
    return texto or None


def evento_desde_api(item: Mapping[str, Any], tz: ZoneInfo) -> EventoCalendar:
    """Convierte un evento tal como lo devuelve la API al modelo del sistema."""
    inicio, todo_el_dia = _parsear_extremo(item.get("start"), tz, "start")
    fin, _ = _parsear_extremo(item.get("end"), tz, "end")
    return EventoCalendar(
        id=str(item["id"]),
        titulo=str(item.get("summary") or ""),
        inicio=inicio,
        fin=fin,
        todo_el_dia=todo_el_dia,
        color_id=_texto_o_none(item.get("colorId")),
        etiqueta_id=_texto_o_none(item.get("eventLabelId")),
        descripcion=item.get("description") or None,
        evento_recurrente_id=_texto_o_none(item.get("recurringEventId")),
        tipo_evento=str(item.get("eventType") or "default"),
        estado=str(item.get("status") or "confirmed"),
        etag=item.get("etag"),
        actualizado=_parsear_fecha_hora_opcional(item.get("updated"), tz),
        propiedades={
            str(k): str(v)
            for k, v in ((item.get("extendedProperties") or {}).get("private") or {}).items()
        },
        con_avisos=_tiene_avisos(item.get("reminders")),
    )


# Los eventos que crea el sistema van sin notificaciones: ni las del calendario (por ejemplo, mail y
# celular 30 min antes) ni otras.
SIN_AVISOS: dict[str, Any] = {"useDefault": False, "overrides": []}


def _tiene_avisos(recordatorios: Any) -> bool:
    """Si Google no informa las notificaciones, se toma como que no tiene (no se toca)."""
    if not isinstance(recordatorios, Mapping):
        return False
    return bool(recordatorios.get("useDefault")) or bool(recordatorios.get("overrides"))


def _a_texto_api(dt: datetime, tz: ZoneInfo) -> str:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(
            f"La fecha {dt!r} no tiene zona horaria: usar datetimes con tzinfo (ej. la zona de la config)."
        )
    return dt.astimezone(tz).isoformat(timespec="seconds")


def es_etiqueta(color: str) -> bool:
    """True si el color es el ID de una etiqueta del calendario y no un colorId clásico (número)."""
    return not str(color).strip().isdigit()


def _campos_color(color: str) -> tuple[dict[str, str], dict[str, int]]:
    """Campos del cuerpo y parámetros del pedido para poner un color en un evento."""
    if es_etiqueta(color):
        return {"eventLabelId": color}, {"eventLabelVersion": 1}
    return {"colorId": color}, {}


def colores_fuera_de_paleta(
    empleadas: Sequence[Empleada],
    paleta: Mapping[str, ColorGoogle],
    etiquetas: Sequence[EtiquetaColor] = (),
) -> list[Empleada]:
    """Empleadas cuyo color no está ni en la paleta clásica ni entre las etiquetas del calendario."""
    ids_etiquetas = {etiqueta.id for etiqueta in etiquetas}
    return [emp for emp in empleadas if emp.color_id not in paleta and emp.color_id not in ids_etiquetas]


def resolver_color(
    valor: str,
    paleta: Mapping[str, ColorGoogle],
    etiquetas: Sequence[EtiquetaColor],
) -> str:
    """Devuelve el color completo a partir de lo que escribe la usuaria.

    Acepta un colorId clásico ("1" a "11"), el ID de una etiqueta, el comienzo de ese ID
    (por ejemplo los 8 primeros caracteres que muestra ``eventos``) o el color en hexadecimal
    de la etiqueta ("#7986cb").
    """
    texto = valor.strip().lower()
    if not texto:
        raise ValueError("Falta indicar el color.")
    if texto in paleta:
        return texto
    if texto.startswith("#"):
        coincidencias = [e.id for e in etiquetas if e.fondo.lower() == texto]
    else:
        coincidencias = [e.id for e in etiquetas if e.id.lower().startswith(texto)]
    if len(coincidencias) == 1:
        return coincidencias[0]
    if not coincidencias:
        raise ValueError(
            f"No hay ningún color ni etiqueta '{valor}' en este calendario. Mirá los disponibles con: "
            "python -m turnos.cli_google colores --todos"
        )
    raise ValueError(f"'{valor}' coincide con varias etiquetas: escribí más caracteres del ID.")


def _orden_id(valor: str) -> tuple[int, int, str]:
    return (0, int(valor), "") if valor.isdigit() else (1, 0, valor)


def _motivo_error_http(exc: HttpError) -> str | None:
    try:
        contenido = exc.content.decode("utf-8") if isinstance(exc.content, bytes) else str(exc.content)
        error = json.loads(contenido).get("error", {})
    except (ValueError, AttributeError):
        return None
    if not isinstance(error, dict):
        return None
    errores = error.get("errors")
    if isinstance(errores, list) and errores and isinstance(errores[0], dict):
        return errores[0].get("reason")
    return error.get("status")


def crear_servicio(credenciales: Any, timeout_segundos: int = TIMEOUT_SEGUNDOS) -> Any:
    """Arma el cliente de la API de Calendar. No usa internet (descubrimiento estático)."""
    http = google_auth_httplib2.AuthorizedHttp(
        credenciales, http=httplib2.Http(timeout=timeout_segundos)
    )
    return build("calendar", "v3", http=http, cache_discovery=False, static_discovery=True)


def _color_sin_asignar_de(config: ConfigSistema) -> tuple[str, datetime] | None:
    """El color de la empleada a la que se le atribuyen los turnos sin color (config.json), con su fecha límite."""
    if not config.sin_color_de or config.sin_color_hasta is None:
        return None
    for emp in config.empleadas:
        if emp.nombre.strip().lower() == config.sin_color_de.strip().lower():
            limite = datetime.combine(config.sin_color_hasta, time(0), tzinfo=config.zona_horaria)
            return emp.color_id, limite
    return None


class ClienteCalendar:
    """Operaciones sobre un calendario de Google, en la zona horaria del sistema."""

    def __init__(
        self,
        servicio: Any,
        calendario_id: str,
        zona_horaria: ZoneInfo,
        *,
        solo_lectura: bool = True,
        reintentos: int = REINTENTOS_POR_DEFECTO,
        color_sin_asignar: tuple[str, datetime] | None = None,
    ) -> None:
        # (color de una empleada, fecha límite): los eventos sin color que empiezan antes de esa fecha se leen con
        # ese color. Es para el pasaje: el color «predeterminado» del calendario se ve como el de una de las chicas.
        self._color_sin_asignar = color_sin_asignar
        self._servicio = servicio
        self.calendario_id = calendario_id.strip()
        self.zona_horaria = zona_horaria
        self.solo_lectura = solo_lectura
        self.reintentos = reintentos

    @classmethod
    def desde_config(cls, config: ConfigSistema, base: str | Path = ".") -> ClienteCalendar:
        """Crea el cliente con el token guardado (sin abrir el navegador)."""
        credenciales = cargar_credenciales(rutas_credenciales(config, base).token)
        return cls(
            crear_servicio(credenciales),
            config.calendario_id,
            config.zona_horaria,
            solo_lectura=config.modo_solo_lectura,
            color_sin_asignar=_color_sin_asignar_de(config),
        )

    def _leer(self, item: Mapping[str, Any]) -> EventoCalendar:
        """El evento de la API; con el color sin asignar del pasaje (si hay) en los que no tienen color."""
        ev = evento_desde_api(item, self.zona_horaria)
        if self._color_sin_asignar and ev.color is None and not ev.todo_el_dia:
            color, limite = self._color_sin_asignar
            if ev.inicio < limite:
                return replace(ev, color_id=color)
        return ev

    # --- Infraestructura -------------------------------------------------------------

    def _calendario(self) -> str:
        if not self.calendario_id:
            raise ErrorGoogle(
                "Falta 'calendario_id' en config.json. Podés ver los IDs con: "
                "python -m turnos.cli_google calendarios"
            )
        return self.calendario_id

    def _verificar_escritura(self) -> None:
        if self.solo_lectura:
            raise ModoSoloLecturaError(
                "El sistema está en modo solo lectura (modo_solo_lectura: true en config.json): "
                "no se escribe nada en Google Calendar."
            )

    def _ejecutar(self, solicitud: Any, accion: str, evento_id: str | None = None) -> Any:
        try:
            return solicitud.execute(num_retries=self.reintentos)
        except HttpError as exc:
            raise self._traducir_error_http(exc, accion, evento_id) from exc
        except RefreshError as exc:
            if getattr(exc, "retryable", False):
                raise ErrorTemporalGoogleError(
                    "Google no pudo renovar la sesión en este momento. Se reintenta automáticamente."
                ) from exc
            raise SesionRequeridaError(
                "La sesión de Google venció o fue revocada. Volvé a iniciar sesión."
            ) from exc
        except (TransportError, httplib2.HttpLib2Error, OSError) as exc:
            raise SinConexionError(MENSAJE_SIN_CONEXION) from exc

    def _traducir_error_http(self, exc: HttpError, accion: str, evento_id: str | None) -> ErrorGoogle:
        estado = int(getattr(exc.resp, "status", 0) or 0)
        motivo = _motivo_error_http(exc)
        if estado == 401:
            return SesionRequeridaError(
                "Google rechazó la sesión guardada. Volvé a iniciar sesión."
            )
        if estado == 403:
            if motivo in _MOTIVOS_LIMITE_USO:
                return ErrorTemporalGoogleError(
                    "Google pidió esperar un poco por la cantidad de pedidos. Se reintenta automáticamente."
                )
            return ErrorGoogle(
                f"La cuenta de Google no tiene permiso para {accion}. Revisá que el calendario sea "
                "de esa cuenta o esté compartido con permiso para hacer cambios."
            )
        if estado in (404, 410):
            if evento_id is not None:
                return EventoNoEncontradoError(
                    f"El evento {evento_id} no existe o fue borrado de Google Calendar."
                )
            return ErrorGoogle(
                f"No se encontró el calendario '{self.calendario_id}'. Revisá 'calendario_id' en config.json."
            )
        if estado == 409:
            return _IdEnUsoError("Ya existe un evento con ese ID.")
        if estado == 412:
            return EventoCambiadoError(MENSAJE_EVENTO_CAMBIADO)
        if estado == 429 or estado >= 500:
            return ErrorTemporalGoogleError(
                "Google Calendar no está respondiendo bien en este momento. Se reintenta automáticamente."
            )
        detalle = getattr(exc, "reason", "") or motivo or ""
        return ErrorGoogle(f"Google Calendar rechazó el pedido para {accion} ({estado}): {detalle}")

    def _cuerpo_horario(self, dt: datetime) -> dict[str, str]:
        return {"dateTime": _a_texto_api(dt, self.zona_horaria), "timeZone": self.zona_horaria.key}

    # --- Lecturas ----------------------------------------------------------------------

    def listar_calendarios(self) -> list[CalendarioGoogle]:
        """Calendarios de la cuenta, para elegir el 'calendario_id' de la config."""
        calendarios: list[CalendarioGoogle] = []
        token_pagina: str | None = None
        while True:
            parametros = {"pageToken": token_pagina} if token_pagina else {}
            respuesta = self._ejecutar(
                self._servicio.calendarList().list(**parametros), "listar los calendarios"
            )
            for item in respuesta.get("items", []):
                calendarios.append(
                    CalendarioGoogle(
                        id=str(item["id"]),
                        nombre=str(item.get("summaryOverride") or item.get("summary") or item["id"]),
                        principal=bool(item.get("primary")),
                        rol=str(item.get("accessRole") or ""),
                        zona_horaria=item.get("timeZone"),
                    )
                )
            token_pagina = respuesta.get("nextPageToken")
            if not token_pagina:
                return calendarios

    def obtener_paleta_colores(self) -> dict[str, ColorGoogle]:
        """Paleta de colores de eventos (colors.get → event), con la cantidad que tenga."""
        respuesta = self._ejecutar(self._servicio.colors().get(), "leer la paleta de colores")
        eventos = respuesta.get("event") or {}
        paleta = {
            str(color_id): ColorGoogle(
                id=str(color_id),
                fondo=str(datos.get("background", "")),
                texto=str(datos.get("foreground", "")),
            )
            for color_id, datos in eventos.items()
            if isinstance(datos, Mapping)
        }
        return dict(sorted(paleta.items(), key=lambda par: _orden_id(par[0])))

    def obtener_etiquetas_color(self) -> list[EtiquetaColor]:
        """Etiquetas de color del calendario (sistema nuevo de Google). Vacío si no hay."""
        respuesta = self._ejecutar(
            self._servicio.calendars().get(calendarId=self._calendario()), "leer el calendario"
        )
        crudas: Any = (respuesta.get("labelProperties") or {}).get("eventLabels") or []
        if isinstance(crudas, Mapping):
            crudas = [{**datos, "id": datos.get("id", clave)} for clave, datos in crudas.items()]
        return [
            EtiquetaColor(
                id=str(etiqueta.get("id", "")),
                fondo=str(etiqueta.get("backgroundColor", "")),
                nombre=etiqueta.get("name") or None,
            )
            for etiqueta in crudas
            if isinstance(etiqueta, Mapping)
        ]

    def listar_eventos(self, desde: datetime, hasta: datetime) -> list[EventoCalendar]:
        """Eventos que se superponen con [desde, hasta), con las series ya expandidas (RF10).

        Usa ``singleEvents=true``: cada ocurrencia de un LIBRE repetido llega como un evento
        aparte, con ``evento_recurrente_id`` apuntando a su serie.
        """
        if hasta <= desde:
            raise ValueError("'hasta' debe ser posterior a 'desde'.")
        tz = self.zona_horaria
        parametros: dict[str, Any] = {
            "calendarId": self._calendario(),
            "timeMin": _a_texto_api(desde, tz),
            "timeMax": _a_texto_api(hasta, tz),
            "singleEvents": True,
            "orderBy": "startTime",
            "showDeleted": False,
            "maxResults": MAX_RESULTADOS_POR_PAGINA,
            "timeZone": tz.key,
        }
        eventos: list[EventoCalendar] = []
        while True:
            respuesta = self._ejecutar(self._servicio.events().list(**parametros), "listar los eventos")
            for item in respuesta.get("items", []):
                if item.get("status") == "cancelled":
                    continue
                eventos.append(self._leer(item))
            token_pagina = respuesta.get("nextPageToken")
            if not token_pagina:
                return eventos
            parametros["pageToken"] = token_pagina

    def obtener_evento(self, evento_id: str) -> EventoCalendar:
        item = self._ejecutar(
            self._servicio.events().get(
                calendarId=self._calendario(), eventId=evento_id, timeZone=self.zona_horaria.key
            ),
            "leer el evento",
            evento_id=evento_id,
        )
        if item.get("status") == "cancelled":
            raise EventoNoEncontradoError(
                f"El evento {evento_id} no existe o fue borrado de Google Calendar."
            )
        return self._leer(item)

    # --- Escrituras --------------------------------------------------------------------

    def crear_evento(
        self,
        titulo: str,
        inicio: datetime,
        fin: datetime,
        *,
        color_id: str | None = None,
        descripcion: str | None = None,
        evento_id: str | None = None,
        propiedades: Mapping[str, str] | None = None,
    ) -> EventoCalendar:
        """Crea un evento con horario. Si se pasa ``evento_id`` y ya existe, lo devuelve.

        ``color_id`` puede ser un colorId clásico ("1" a "11") o el ID de una etiqueta.
        ``propiedades`` quedan como extendedProperties privadas (por ejemplo, de qué clienta es el turno).
        """
        self._verificar_escritura()
        if fin <= inicio:
            raise ValueError("El fin del evento debe ser posterior a su inicio.")
        cuerpo: dict[str, Any] = {
            "summary": titulo,
            "start": self._cuerpo_horario(inicio),
            "end": self._cuerpo_horario(fin),
        }
        if propiedades:
            cuerpo["extendedProperties"] = {"private": {str(k): str(v) for k, v in propiedades.items()}}
        return self._insertar(cuerpo, color_id, descripcion, evento_id)

    def crear_evento_dia_completo(
        self,
        titulo: str,
        desde: date,
        hasta: date,
        *,
        color_id: str | None = None,
        descripcion: str | None = None,
        evento_id: str | None = None,
    ) -> EventoCalendar:
        """Crea un evento de día completo (ej. 'FRANCO - Empleada'). ``hasta`` es inclusivo."""
        self._verificar_escritura()
        if hasta < desde:
            raise ValueError("'hasta' no puede ser anterior a 'desde'.")
        cuerpo = {
            "summary": titulo,
            "start": {"date": desde.isoformat()},
            "end": {"date": (hasta + timedelta(days=1)).isoformat()},
        }
        return self._insertar(cuerpo, color_id, descripcion, evento_id)

    def _insertar(
        self,
        cuerpo: dict[str, Any],
        color_id: str | None,
        descripcion: str | None,
        evento_id: str | None,
    ) -> EventoCalendar:
        eid = evento_id or nuevo_id_evento()
        validar_id_evento(eid)
        cuerpo = {**cuerpo, "id": eid, "reminders": dict(SIN_AVISOS)}
        parametros: dict[str, int] = {}
        if color_id:
            campos, parametros = _campos_color(str(color_id))
            cuerpo.update(campos)
        if descripcion:
            cuerpo["description"] = descripcion
        try:
            # Sin evento_id: un 404 acá significa que no existe el calendario, no el evento.
            item = self._ejecutar(
                self._servicio.events().insert(calendarId=self._calendario(), body=cuerpo, **parametros),
                "crear el evento",
            )
        except _IdEnUsoError:
            # La creación ya había llegado a Google (reintento tras una respuesta perdida):
            # se devuelve el evento existente en lugar de duplicarlo.
            try:
                return self.obtener_evento(eid)
            except EventoNoEncontradoError as exc:
                raise ErrorGoogle(
                    f"El ID {eid} ya lo usó un evento que después se borró. Usá un ID nuevo."
                ) from exc
        return self._leer(item)

    def actualizar_evento(
        self,
        evento_id: str,
        *,
        titulo: str | None = None,
        inicio: datetime | None = None,
        fin: datetime | None = None,
        color_id: str | None = None,
        descripcion: str | None = None,
        sin_avisos: bool = False,
        etag_esperado: str | None = None,
        propiedades: Mapping[str, str] | None = None,
    ) -> EventoCalendar:
        """Cambia solo los campos indicados (los demás quedan como están).

        ``sin_avisos`` le saca las notificaciones (las del calendario y cualquier otra).
        ``propiedades``: todas las extendedProperties privadas como tienen que quedar.

        ``color_id`` puede ser un colorId clásico o el ID de una etiqueta. Si no se cambia el
        color, no se manda ``eventLabelVersion`` y Google conserva la etiqueta que tenga.

        Con ``etag_esperado`` la edición solo se aplica si el evento sigue igual que cuando se
        leyó; si no, lanza EventoCambiadoError con la versión actual en ``evento_actual``.
        """
        self._verificar_escritura()
        if (inicio is None) != (fin is None):
            raise ValueError("Para cambiar el horario hay que indicar inicio y fin juntos.")
        if inicio is not None and fin is not None and fin <= inicio:
            raise ValueError("El fin del evento debe ser posterior a su inicio.")

        cambios: dict[str, Any] = {}
        parametros: dict[str, int] = {}
        if titulo is not None:
            cambios["summary"] = titulo
        if inicio is not None and fin is not None:
            cambios["start"] = self._cuerpo_horario(inicio)
            cambios["end"] = self._cuerpo_horario(fin)
        if color_id is not None:
            campos, parametros = _campos_color(str(color_id))
            cambios.update(campos)
        if descripcion is not None:
            cambios["description"] = descripcion
        if sin_avisos:
            cambios["reminders"] = dict(SIN_AVISOS)
        if propiedades is not None:
            cambios["extendedProperties"] = {"private": {str(k): str(v) for k, v in propiedades.items()}}
        if not cambios:
            raise ValueError("No se indicó ningún cambio para el evento.")

        solicitud = self._servicio.events().patch(
            calendarId=self._calendario(), eventId=evento_id, body=cambios, **parametros
        )
        if etag_esperado:
            solicitud.headers["If-Match"] = etag_esperado
        try:
            item = self._ejecutar(solicitud, "actualizar el evento", evento_id=evento_id)
        except EventoCambiadoError:
            actual = self.obtener_evento(evento_id)
            if _ya_tiene_los_cambios(actual, titulo, inicio, fin, color_id, descripcion) and \
                    not (sin_avisos and actual.con_avisos):
                # El cambio ya estaba aplicado (ej. reintento tras una respuesta perdida).
                return actual
            raise EventoCambiadoError(MENSAJE_EVENTO_CAMBIADO, evento_actual=actual) from None
        return self._leer(item)

    def cambiar_dias(self, evento_id: str, desde: date, hasta: date) -> EventoCalendar:
        """Cambia los días de un evento de todo el día (``hasta`` incluido), por ejemplo para acortarlo."""
        self._verificar_escritura()
        if hasta < desde:
            raise ValueError("El último día no puede ser antes del primero.")
        cuerpo = {"start": {"date": desde.isoformat()}, "end": {"date": (hasta + timedelta(days=1)).isoformat()}}
        item = self._ejecutar(
            self._servicio.events().patch(calendarId=self._calendario(), eventId=evento_id, body=cuerpo),
            "cambiar los días del evento",
            evento_id=evento_id,
        )
        return self._leer(item)

    def obtener_serie(self, evento_id: str) -> SerieCalendar:
        """Lee una serie repetida (por ejemplo un LIBRE semanal) con sus reglas (RF8)."""
        item = self._ejecutar(
            self._servicio.events().get(
                calendarId=self._calendario(), eventId=evento_id, timeZone=self.zona_horaria.key
            ),
            "leer la serie",
            evento_id=evento_id,
        )
        if item.get("status") == "cancelled":
            raise EventoNoEncontradoError(f"La serie {evento_id} no existe o fue borrada de Google Calendar.")
        return SerieCalendar(self._leer(item), tuple(item.get("recurrence") or ()))

    def cambiar_recurrencia(
        self, evento_id: str, reglas: Sequence[str], *, etag_esperado: str | None = None
    ) -> SerieCalendar:
        """Reemplaza las reglas de repetición de una serie (por ejemplo para cortarla en una fecha)."""
        self._verificar_escritura()
        solicitud = self._servicio.events().patch(
            calendarId=self._calendario(), eventId=evento_id, body={"recurrence": list(reglas)}
        )
        if etag_esperado:
            solicitud.headers["If-Match"] = etag_esperado
        item = self._ejecutar(solicitud, "cambiar la repetición del evento", evento_id=evento_id)
        return SerieCalendar(self._leer(item), tuple(item.get("recurrence") or ()))

    def borrar_evento(self, evento_id: str, *, etag_esperado: str | None = None) -> None:
        """Borra el evento. Si ya no existía, no hace nada (el resultado buscado ya se cumple).

        Ojo: con el ID de una serie completa (no de una ocurrencia) se borra toda la serie.
        """
        self._verificar_escritura()
        solicitud = self._servicio.events().delete(calendarId=self._calendario(), eventId=evento_id)
        if etag_esperado:
            solicitud.headers["If-Match"] = etag_esperado
        try:
            self._ejecutar(solicitud, "borrar el evento", evento_id=evento_id)
        except EventoNoEncontradoError:
            return
        except EventoCambiadoError:
            try:
                actual = self.obtener_evento(evento_id)
            except EventoNoEncontradoError:
                return  # Ya estaba borrado (ej. reintento tras una respuesta perdida).
            raise EventoCambiadoError(MENSAJE_EVENTO_CAMBIADO, evento_actual=actual) from None


def _ya_tiene_los_cambios(
    evento: EventoCalendar,
    titulo: str | None,
    inicio: datetime | None,
    fin: datetime | None,
    color_id: str | None,
    descripcion: str | None,
) -> bool:
    if titulo is not None and evento.titulo != titulo:
        return False
    if inicio is not None and (evento.inicio != inicio or evento.fin != fin):
        return False
    if color_id is not None and evento.color != str(color_id):
        return False
    if descripcion is not None and (evento.descripcion or "") != descripcion:
        return False
    return True
