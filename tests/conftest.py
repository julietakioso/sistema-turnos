"""Servicio falso de Google Calendar para probar la Etapa 2 sin internet.

Imita la forma de uso de googleapiclient (``servicio.events().insert(...).execute()``) y las
respuestas de Google que importan: IDs repetidos (409), etag vencido (412), eventos borrados
(410), calendario inexistente (404) y paginación.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from datetime import date, datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httplib2
import pytest
from googleapiclient.errors import HttpError

from turnos.calendario_google import ClienteCalendar

TZ_AR = ZoneInfo("America/Argentina/Buenos_Aires")


def _error_http(estado: int, motivo: str = "", mensaje: str = "") -> HttpError:
    resp = httplib2.Response({"status": estado})
    resp.reason = mensaje or motivo or str(estado)
    error: dict[str, Any] = {"code": estado, "message": mensaje or motivo}
    if motivo:
        error["errors"] = [{"reason": motivo, "message": mensaje or motivo}]
    return HttpError(resp, json.dumps({"error": error}).encode("utf-8"))


def _instante(extremo: dict[str, str]) -> datetime:
    if "dateTime" in extremo:
        texto = extremo["dateTime"]
        if texto.endswith("Z"):
            texto = texto[:-1] + "+00:00"
        return datetime.fromisoformat(texto)
    return datetime.combine(date.fromisoformat(extremo["date"]), time(0), tzinfo=TZ_AR)


class SolicitudFalsa:
    def __init__(
        self,
        servicio: ServicioCalendarFalso,
        metodo: str,
        parametros: dict[str, Any],
        accion: Callable[[dict[str, str]], Any],
    ) -> None:
        self._servicio = servicio
        self.metodo = metodo
        self.parametros = parametros
        self._accion = accion
        self.headers: dict[str, str] = {}

    def execute(self, num_retries: int = 0) -> Any:
        self._servicio.llamadas.append(
            {
                "metodo": self.metodo,
                "parametros": copy.deepcopy(self.parametros),
                "headers": dict(self.headers),
                "num_retries": num_retries,
            }
        )
        if self._servicio.fallas:
            raise self._servicio.fallas.pop(0)
        return self._accion(self.headers)


class _RecursoEventos:
    def __init__(self, servicio: ServicioCalendarFalso) -> None:
        self._s = servicio

    def list(self, **kw: Any) -> SolicitudFalsa:
        return SolicitudFalsa(self._s, "events.list", kw, lambda h: self._s._listar(kw))

    def get(self, **kw: Any) -> SolicitudFalsa:
        return SolicitudFalsa(self._s, "events.get", kw, lambda h: self._s._obtener(kw))

    def insert(self, **kw: Any) -> SolicitudFalsa:
        return SolicitudFalsa(self._s, "events.insert", kw, lambda h: self._s._insertar(kw))

    def patch(self, **kw: Any) -> SolicitudFalsa:
        return SolicitudFalsa(self._s, "events.patch", kw, lambda h: self._s._parchear(kw, h))

    def delete(self, **kw: Any) -> SolicitudFalsa:
        return SolicitudFalsa(self._s, "events.delete", kw, lambda h: self._s._borrar(kw, h))


class _RecursoColores:
    def __init__(self, servicio: ServicioCalendarFalso) -> None:
        self._s = servicio

    def get(self) -> SolicitudFalsa:
        return SolicitudFalsa(
            self._s,
            "colors.get",
            {},
            lambda h: {"kind": "calendar#colors", "event": copy.deepcopy(self._s.paleta), "calendar": {}},
        )


class _RecursoCalendarios:
    def __init__(self, servicio: ServicioCalendarFalso) -> None:
        self._s = servicio

    def get(self, **kw: Any) -> SolicitudFalsa:
        return SolicitudFalsa(self._s, "calendars.get", kw, lambda h: self._s._calendario(kw))


class _RecursoListaCalendarios:
    def __init__(self, servicio: ServicioCalendarFalso) -> None:
        self._s = servicio

    def list(self, **kw: Any) -> SolicitudFalsa:
        return SolicitudFalsa(self._s, "calendarList.list", kw, lambda h: self._s._lista_calendarios(kw))


class ServicioCalendarFalso:
    """Calendario en memoria con el comportamiento de Google que usa el sistema."""

    def __init__(
        self,
        calendario_id: str = "cal-prueba",
        cantidad_colores: int = 24,
        etiquetas: list[dict[str, Any]] | None = None,
        calendarios: list[dict[str, Any]] | None = None,
        tamano_pagina: int = 2500,
    ) -> None:
        self.calendario_id = calendario_id
        self.eventos: dict[str, dict[str, Any]] = {}
        self.llamadas: list[dict[str, Any]] = []
        self.fallas: list[BaseException] = []
        self.tamano_pagina = tamano_pagina
        self.paleta = {
            str(i): {"background": f"#{i:06x}", "foreground": "#1d1d1d"}
            for i in range(1, cantidad_colores + 1)
        }
        self.etiquetas = etiquetas
        # Si es True, al cortar una serie quedan sus ocurrencias modificadas (para probar la limpieza).
        self.conservar_excepciones = False
        # Como Google en un calendario con etiquetas (2026): un colorId clásico se guarda como su etiqueta.
        self.clasicos_a_etiqueta: dict[str, str] = {}
        self.calendarios = calendarios or [
            {"id": calendario_id, "summary": "Turnos prueba", "accessRole": "owner"}
        ]
        self._version = 0

    # Recursos como en googleapiclient
    def events(self) -> _RecursoEventos:
        return _RecursoEventos(self)

    def colors(self) -> _RecursoColores:
        return _RecursoColores(self)

    def calendars(self) -> _RecursoCalendarios:
        return _RecursoCalendarios(self)

    def calendarList(self) -> _RecursoListaCalendarios:  # noqa: N802 (nombre de la API)
        return _RecursoListaCalendarios(self)

    # Ayudas para las pruebas
    def agregar_evento(self, **campos: Any) -> dict[str, Any]:
        item = {"kind": "calendar#event", "status": "confirmed", **campos}
        item.setdefault("id", f"semilla{len(self.eventos):05d}")
        self._sellar(item)
        self.eventos[item["id"]] = item
        return copy.deepcopy(item)

    def eventos_activos(self) -> list[dict[str, Any]]:
        return [e for e in self.eventos.values() if e.get("status") != "cancelled"]

    def llamadas_de(self, metodo: str) -> list[dict[str, Any]]:
        """Llamadas a un método: «events.insert», o solo «insert» para los de eventos."""
        nombre = metodo if "." in metodo else f"events.{metodo}"
        return [llamada for llamada in self.llamadas if llamada["metodo"] == nombre]

    # Comportamiento de la API
    def _sellar(self, item: dict[str, Any]) -> None:
        self._version += 1
        item["etag"] = f'"{self._version}"'
        item["updated"] = "2026-11-30T22:48:23.000Z"

    def _verificar_calendario(self, kw: dict[str, Any]) -> None:
        if kw.get("calendarId") != self.calendario_id:
            raise _error_http(404, "notFound", "Not Found")

    def _buscar(self, kw: dict[str, Any]) -> dict[str, Any]:
        self._verificar_calendario(kw)
        evento = self.eventos.get(kw["eventId"])
        if evento is None:
            raise _error_http(404, "notFound", "Not Found")
        return evento

    def _listar(self, kw: dict[str, Any]) -> dict[str, Any]:
        self._verificar_calendario(kw)
        desde = datetime.fromisoformat(kw["timeMin"])
        hasta = datetime.fromisoformat(kw["timeMax"])
        visibles = [
            e
            for e in self.eventos.values()
            if e.get("status") != "cancelled"
            and _instante(e["end"]) > desde
            and _instante(e["start"]) < hasta
        ]
        visibles.sort(key=lambda e: (_instante(e["start"]), e["id"]))
        inicio = int(kw.get("pageToken") or 0)
        respuesta: dict[str, Any] = {
            "items": [copy.deepcopy(e) for e in visibles[inicio : inicio + self.tamano_pagina]]
        }
        if inicio + self.tamano_pagina < len(visibles):
            respuesta["nextPageToken"] = str(inicio + self.tamano_pagina)
        return respuesta

    def _obtener(self, kw: dict[str, Any]) -> dict[str, Any]:
        return copy.deepcopy(self._buscar(kw))  # Los borrados vuelven con status 'cancelled'

    def _insertar(self, kw: dict[str, Any]) -> dict[str, Any]:
        self._verificar_calendario(kw)
        cuerpo = copy.deepcopy(kw["body"])
        if cuerpo["id"] in self.eventos:
            raise _error_http(409, "duplicate", "The requested identifier already exists.")
        # Como Google: con eventLabelVersion=1 se ignora colorId; sin él, se ignora eventLabelId.
        if kw.get("eventLabelVersion") == 1:
            cuerpo.pop("colorId", None)
        else:
            cuerpo.pop("eventLabelId", None)
        cuerpo.update(kind="calendar#event", status="confirmed")
        self._clasico_a_etiqueta(cuerpo)
        self._sellar(cuerpo)
        self.eventos[cuerpo["id"]] = cuerpo
        return copy.deepcopy(cuerpo)

    def _clasico_a_etiqueta(self, evento: dict[str, Any]) -> None:
        etiqueta = self.clasicos_a_etiqueta.get(str(evento.get("colorId", "")))
        if etiqueta:
            evento.pop("colorId")
            evento["eventLabelId"] = etiqueta

    def _chequear_borrado_y_etag(self, evento: dict[str, Any], headers: dict[str, str]) -> None:
        if evento.get("status") == "cancelled":
            raise _error_http(410, "deleted", "Resource has been deleted")
        esperado = headers.get("If-Match")
        if esperado is not None and esperado != evento["etag"]:
            raise _error_http(412, "conditionNotMet", "Precondition Failed")

    def _parchear(self, kw: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        evento = self._buscar(kw)
        self._chequear_borrado_y_etag(evento, headers)
        cambios = copy.deepcopy(kw["body"])
        if kw.get("eventLabelVersion") == 1:
            # Según la documentación, con la versión 1 no mandar la etiqueta la quita.
            cambios.pop("colorId", None)
            etiqueta = cambios.pop("eventLabelId", "")
            if etiqueta:
                evento["eventLabelId"] = etiqueta
            else:
                evento.pop("eventLabelId", None)
        else:
            cambios.pop("eventLabelId", None)  # Con la versión 0 la etiqueta no se toca
        evento.update(cambios)
        self._clasico_a_etiqueta(evento)
        self._sellar(evento)
        if "recurrence" in cambios:
            self._aplicar_corte(evento)
        return copy.deepcopy(evento)

    def _aplicar_corte(self, serie: dict[str, Any]) -> None:
        """Como Google: las ocurrencias que quedan fuera de la nueva regla desaparecen."""
        hasta = None
        for regla in serie.get("recurrence", []):
            for parte in regla.split(":", 1)[-1].split(";"):
                if parte.startswith("UNTIL="):
                    hasta = datetime.strptime(parte[6:], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        if hasta is None:
            return
        for ocurrencia in self.eventos.values():
            if ocurrencia.get("recurringEventId") != serie["id"] or _instante(ocurrencia["start"]) <= hasta:
                continue
            if self.conservar_excepciones and ocurrencia.get("summary") != serie.get("summary"):
                continue
            ocurrencia["status"] = "cancelled"
            self._sellar(ocurrencia)

    def _borrar(self, kw: dict[str, Any], headers: dict[str, str]) -> str:
        evento = self._buscar(kw)
        self._chequear_borrado_y_etag(evento, headers)
        evento["status"] = "cancelled"
        self._sellar(evento)
        if "recurrence" in evento:  # Borrar la serie borra todas sus ocurrencias
            for ocurrencia in self.eventos.values():
                if ocurrencia.get("recurringEventId") == evento["id"]:
                    ocurrencia["status"] = "cancelled"
        return ""

    def _calendario(self, kw: dict[str, Any]) -> dict[str, Any]:
        self._verificar_calendario(kw)
        respuesta: dict[str, Any] = {"kind": "calendar#calendar", "id": self.calendario_id}
        if self.etiquetas is not None:
            respuesta["labelProperties"] = {"eventLabels": copy.deepcopy(self.etiquetas)}
        return respuesta

    def _lista_calendarios(self, kw: dict[str, Any]) -> dict[str, Any]:
        inicio = int(kw.get("pageToken") or 0)
        respuesta: dict[str, Any] = {
            "items": copy.deepcopy(self.calendarios[inicio : inicio + self.tamano_pagina])
        }
        if inicio + self.tamano_pagina < len(self.calendarios):
            respuesta["nextPageToken"] = str(inicio + self.tamano_pagina)
        return respuesta


@pytest.fixture
def error_http() -> Callable[..., HttpError]:
    return _error_http


@pytest.fixture
def servicio_falso() -> ServicioCalendarFalso:
    return ServicioCalendarFalso()


@pytest.fixture
def cliente(servicio_falso: ServicioCalendarFalso) -> ClienteCalendar:
    return ClienteCalendar(servicio_falso, "cal-prueba", TZ_AR, solo_lectura=False)


# ==================================================================== Google Sheets falso
class _PedidoSheets:
    def __init__(self, servicio: ServicioSheetsFalso, nombre: str, accion: Callable[[], Any]) -> None:
        self._servicio, self.nombre, self._accion = servicio, nombre, accion

    def execute(self, num_retries: int = 0) -> Any:
        self._servicio.llamadas.append(self.nombre)
        if self._servicio.falla is not None:
            raise self._servicio.falla
        return self._accion()


class ServicioSheetsFalso:
    """Google Sheets de mentira: guarda las celdas de cada pestaña como texto (como las devuelve la API) y anota
    los pedidos de formato. ``falla`` hace fallar el próximo pedido (y los que sigan) con esa excepción."""

    def __init__(self) -> None:
        self.archivos: dict[str, dict[str, Any]] = {}
        self.llamadas: list[str] = []
        self.falla: BaseException | None = None
        self._siguiente = 1

    # --- para las pruebas
    def filas(self, hoja_id: str) -> list[list[str]]:
        """Las celdas de la primera pestaña (con el encabezado), sin las vacías del final."""
        return _recortar(next(iter(self.archivos[hoja_id]["pestanas"].values()))["filas"])

    def pedidos(self, hoja_id: str) -> list[dict[str, Any]]:
        return self.archivos[hoja_id]["pedidos"]

    # --- la API
    def spreadsheets(self) -> ServicioSheetsFalso:
        return self

    def values(self) -> _ValoresSheets:
        return _ValoresSheets(self)

    def _archivo(self, hoja_id: str) -> dict[str, Any]:
        if hoja_id not in self.archivos:
            raise _error_http(404, "notFound", "Requested entity was not found.")
        return self.archivos[hoja_id]

    def _pestana(self, hoja_id: str, rango: str) -> tuple[list[list[Any]], int, int | None]:
        titulo, celdas = rango.rsplit("!", 1)
        titulo = titulo[1:-1].replace("''", "'") if titulo.startswith("'") else titulo
        pestana = next((p for p in self._archivo(hoja_id)["pestanas"].values() if p["title"] == titulo), None)
        if pestana is None:
            raise _error_http(400, "badRequest", f"Unable to parse range: {rango}")
        desde, _, hasta = celdas.partition(":")
        fila_desde = int(desde[1:])
        fila_hasta = int(hasta[1:]) if hasta[1:] else None
        return pestana["filas"], fila_desde, fila_hasta

    def create(self, body: dict[str, Any], fields: str = "") -> _PedidoSheets:
        def crear() -> dict[str, Any]:
            hoja_id = f"hoja-{self._siguiente}"
            self._siguiente += 1
            pestanas = {i: {"title": h["properties"]["title"], "filas": []} for i, h in enumerate(body["sheets"])}
            self.archivos[hoja_id] = {"properties": copy.deepcopy(body["properties"]), "pestanas": pestanas,
                                      "pedidos": [], "congeladas": body["sheets"][0]["properties"].get(
                                          "gridProperties", {}).get("frozenRowCount", 0)}
            return {"spreadsheetId": hoja_id, "sheets": [{"properties": {"sheetId": i}} for i in pestanas]}
        return _PedidoSheets(self, "create", crear)

    def get(self, spreadsheetId: str, fields: str = "") -> _PedidoSheets:  # noqa: N803
        def leer() -> dict[str, Any]:
            pestanas = self._archivo(spreadsheetId)["pestanas"]
            return {"sheets": [{"properties": {"sheetId": i, "title": p["title"]}} for i, p in pestanas.items()]}
        return _PedidoSheets(self, "get", leer)

    def batchUpdate(self, spreadsheetId: str, body: dict[str, Any]) -> _PedidoSheets:  # noqa: N802, N803
        def aplicar() -> dict[str, Any]:
            archivo = self._archivo(spreadsheetId)
            for pedido in body["requests"]:
                archivo["pedidos"].append(copy.deepcopy(pedido))
                if "sortRange" in pedido:
                    orden = pedido["sortRange"]
                    filas = archivo["pestanas"][orden["range"]["sheetId"]]["filas"]
                    desde = orden["range"].get("startRowIndex", 0)
                    columnas = [s["dimensionIndex"] for s in orden["sortSpecs"]]

                    def clave(fila: list[Any]) -> tuple[Any, ...]:
                        textos = [str(fila[c]) if c < len(fila) else "" for c in columnas]
                        return (all(not t for t in textos), *[t.casefold() for t in textos])
                    filas[desde:] = sorted(filas[desde:], key=clave)
            return {}
        return _PedidoSheets(self, "batchUpdate", aplicar)


class _ValoresSheets:
    def __init__(self, servicio: ServicioSheetsFalso) -> None:
        self._s = servicio

    def get(self, spreadsheetId: str, range: str) -> _PedidoSheets:  # noqa: A002, N803
        def leer() -> dict[str, Any]:
            filas, desde, hasta = self._s._pestana(spreadsheetId, range)
            elegidas = filas[desde - 1: hasta]
            valores = _recortar([[str(v) for v in fila[:4]] for fila in elegidas])
            return {"range": range, "values": valores} if valores else {"range": range}
        return _PedidoSheets(self._s, "values.get", leer)

    def batchUpdate(self, spreadsheetId: str, body: dict[str, Any]) -> _PedidoSheets:  # noqa: N802, N803
        def escribir() -> dict[str, Any]:
            assert body["valueInputOption"] == "RAW"
            for dato in body["data"]:
                filas, desde, _ = self._s._pestana(spreadsheetId, dato["range"])
                for i, valores in enumerate(dato["values"]):
                    n = desde - 1 + i
                    while len(filas) <= n:
                        filas.append([])
                    fila = filas[n]
                    while len(fila) < len(valores):
                        fila.append("")
                    fila[:len(valores)] = valores
            return {}
        return _PedidoSheets(self._s, "values.batchUpdate", escribir)


def _recortar(filas: list[list[Any]]) -> list[list[str]]:
    """Como la API: sin celdas vacías al final de cada fila ni filas vacías al final."""
    limpias = []
    for fila in filas:
        fila = [str(v) for v in fila]
        while fila and fila[-1] == "":
            fila.pop()
        limpias.append(fila)
    while limpias and not limpias[-1]:
        limpias.pop()
    return limpias


@pytest.fixture
def servicio_sheets() -> ServicioSheetsFalso:
    return ServicioSheetsFalso()
