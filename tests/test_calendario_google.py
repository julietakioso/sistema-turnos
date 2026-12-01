"""Pruebas de la conexión con Google Calendar sin internet (Etapa 2)."""

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import httplib2
import pytest
from google.auth.exceptions import RefreshError, TransportError

from turnos.calendario_google import (
    ClienteCalendar,
    EventoCambiadoError,
    EventoNoEncontradoError,
    ModoSoloLecturaError,
    colores_fuera_de_paleta,
    evento_desde_api,
    nuevo_id_evento,
    validar_id_evento,
)
from turnos.modelos import Empleada, FranjaHoraria
from turnos.sesion_google import (
    ErrorGoogle,
    ErrorTemporalGoogleError,
    SesionRequeridaError,
    SinConexionError,
)

TZ = ZoneInfo("America/Argentina/Buenos_Aires")


def _dt(dia: int, hora: int, minuto: int = 0) -> datetime:
    return datetime(2026, 12, dia, hora, minuto, tzinfo=TZ)


def _horario(dia: int, hora: int, minuto: int = 0) -> dict[str, str]:
    return {"dateTime": _dt(dia, hora, minuto).isoformat(), "timeZone": TZ.key}


# --- Conversión de eventos de la API -------------------------------------------------


def test_evento_con_horario_se_convierte_a_zona_argentina() -> None:
    item = {
        "id": "abc123def",
        "summary": "María Pérez - Elena",
        "start": {"dateTime": "2026-12-01T18:00:00Z"},
        "end": {"dateTime": "2026-12-01T19:30:00Z"},
        "colorId": "1",
        "eventLabelId": "9f0c2a40-1111-4c1e-9a5e-2b7f6e8d0c11",
        "recurringEventId": "serie1",
        "eventType": "default",
        "etag": '"7"',
        "updated": "2026-11-30T22:48:23.456Z",
        "description": "nota",
    }
    evento = evento_desde_api(item, TZ)
    assert evento.inicio == _dt(1, 15)  # 18:00 UTC = 15:00 en Argentina
    assert evento.inicio.utcoffset() == timedelta(hours=-3)
    assert evento.fin == _dt(1, 16, 30)
    assert evento.todo_el_dia is False
    assert evento.color_id == "1"
    assert evento.etiqueta_id == "9f0c2a40-1111-4c1e-9a5e-2b7f6e8d0c11"
    assert evento.es_de_serie is True
    assert evento.etag == '"7"'
    assert evento.actualizado == datetime(2026, 11, 30, 22, 48, 23, 456000, tzinfo=timezone.utc)
    assert evento.descripcion == "nota"


def test_evento_de_dia_completo_usa_medianoche_local_y_fin_exclusivo() -> None:
    item = {
        "id": "franco01",
        "summary": "FRANCO - Elena",
        "start": {"date": "2026-12-05"},
        "end": {"date": "2026-12-07"},
    }
    evento = evento_desde_api(item, TZ)
    assert evento.todo_el_dia is True
    assert evento.inicio == datetime(2026, 12, 5, 0, 0, tzinfo=TZ)
    assert evento.fin == datetime(2026, 12, 7, 0, 0, tzinfo=TZ)


def test_evento_sin_titulo_ni_color() -> None:
    evento = evento_desde_api(
        {"id": "sincolor1", "start": _horario(1, 10), "end": _horario(1, 11), "colorId": ""}, TZ
    )
    assert evento.titulo == ""
    assert evento.color_id is None
    assert evento.etiqueta_id is None
    assert evento.es_de_serie is False


def test_evento_sin_fecha_es_invalido() -> None:
    with pytest.raises(ValueError):
        evento_desde_api({"id": "roto1", "start": {}, "end": _horario(1, 11)}, TZ)


def test_ids_de_evento_nuevos_tienen_formato_de_google() -> None:
    eid = nuevo_id_evento()
    validar_id_evento(eid)
    assert eid != nuevo_id_evento()
    for invalido in ("abc", "con-guion-123", "MAYUSCULAS123", "wxyz12345"):
        with pytest.raises(ValueError):
            validar_id_evento(invalido)


# --- Lecturas --------------------------------------------------------------------------


def test_listar_eventos_recorre_todas_las_paginas_y_expande_series(servicio_falso, cliente) -> None:
    servicio_falso.tamano_pagina = 2
    for hora in (9, 10, 11, 12, 13):
        servicio_falso.agregar_evento(summary=f"LIBRE {hora}", start=_horario(2, hora), end=_horario(2, hora, 30))
    eventos = cliente.listar_eventos(_dt(2, 0), _dt(3, 0))

    assert [e.inicio.hour for e in eventos] == [9, 10, 11, 12, 13]
    llamadas = servicio_falso.llamadas_de("events.list")
    assert len(llamadas) == 3
    parametros = llamadas[0]["parametros"]
    assert parametros["singleEvents"] is True
    assert parametros["orderBy"] == "startTime"
    assert parametros["timeZone"] == "America/Argentina/Buenos_Aires"
    assert parametros["timeMin"] == "2026-12-02T00:00:00-03:00"
    assert llamadas[0]["num_retries"] == 3


def test_listar_eventos_incluye_los_que_empiezan_antes_y_omite_cancelados(servicio_falso, cliente) -> None:
    servicio_falso.agregar_evento(summary="Empezó antes", start=_horario(2, 8), end=_horario(2, 10))
    servicio_falso.agregar_evento(summary="Fuera", start=_horario(2, 6), end=_horario(2, 7))
    servicio_falso.agregar_evento(summary="Cancelado", start=_horario(2, 9), end=_horario(2, 10), status="cancelled")
    eventos = cliente.listar_eventos(_dt(2, 9), _dt(2, 12))
    assert [e.titulo for e in eventos] == ["Empezó antes"]


def test_listar_eventos_exige_fechas_con_zona_y_rango_valido(cliente) -> None:
    with pytest.raises(ValueError):
        cliente.listar_eventos(datetime(2026, 12, 1, 9), datetime(2026, 12, 1, 18))
    with pytest.raises(ValueError):
        cliente.listar_eventos(_dt(2, 10), _dt(2, 9))


def test_listar_eventos_de_calendario_inexistente_da_mensaje_claro(servicio_falso) -> None:
    cliente = ClienteCalendar(servicio_falso, "otro-calendario", TZ)
    with pytest.raises(ErrorGoogle, match="calendario_id"):
        cliente.listar_eventos(_dt(2, 0), _dt(3, 0))


def test_sin_calendario_configurado_lo_avisa(servicio_falso) -> None:
    cliente = ClienteCalendar(servicio_falso, "  ", TZ)
    with pytest.raises(ErrorGoogle, match="Falta 'calendario_id'"):
        cliente.listar_eventos(_dt(2, 0), _dt(3, 0))


def test_obtener_evento_inexistente_o_borrado(servicio_falso, cliente) -> None:
    with pytest.raises(EventoNoEncontradoError):
        cliente.obtener_evento("noexiste01")
    servicio_falso.agregar_evento(id="borrado01", summary="x", start=_horario(2, 9), end=_horario(2, 10), status="cancelled")
    with pytest.raises(EventoNoEncontradoError):
        cliente.obtener_evento("borrado01")


def test_paleta_de_colores_se_lee_completa_y_ordenada(servicio_falso, cliente) -> None:
    paleta = cliente.obtener_paleta_colores()
    assert len(paleta) == 24
    assert list(paleta)[:3] == ["1", "2", "3"]
    assert list(paleta)[-1] == "24"
    assert paleta["14"].fondo == "#00000e"

    servicio_falso.paleta = {str(i): {"background": "#fff", "foreground": "#000"} for i in range(1, 12)}
    assert len(cliente.obtener_paleta_colores()) == 11  # Sin límite fijo (RF17)


def test_etiquetas_de_color_del_calendario(servicio_falso, cliente) -> None:
    assert cliente.obtener_etiquetas_color() == []
    servicio_falso.etiquetas = [
        {"id": "a1b2c3d4-0000-4000-8000-000000000001", "backgroundColor": "#039be5", "name": "Elena"},
        {"id": "a1b2c3d4-0000-4000-8000-000000000002", "backgroundColor": "#d50000"},
    ]
    etiquetas = cliente.obtener_etiquetas_color()
    assert [e.fondo for e in etiquetas] == ["#039be5", "#d50000"]
    assert etiquetas[0].nombre == "Elena"
    assert etiquetas[1].nombre is None


def test_colores_de_empleadas_fuera_de_paleta(cliente) -> None:
    franja = {1: FranjaHoraria(time(15, 0), time(19, 0))}
    empleadas = [
        Empleada(id=1, nombre="Elena", color_id="1", bloque_habitual_min=90, horarios_por_dia=franja),
        Empleada(id=2, nombre="Paula", color_id="30", bloque_habitual_min=60, horarios_por_dia=franja),
    ]
    fuera = colores_fuera_de_paleta(empleadas, cliente.obtener_paleta_colores())
    assert [e.nombre for e in fuera] == ["Paula"]


def test_listar_calendarios_con_paginas(servicio_falso, cliente) -> None:
    servicio_falso.tamano_pagina = 1
    servicio_falso.calendarios = [
        {"id": "yo@gmail.com", "summary": "yo@gmail.com", "primary": True, "accessRole": "owner"},
        {"id": "cal-prueba", "summary": "Turnos prueba", "summaryOverride": "Prueba", "accessRole": "writer"},
    ]
    calendarios = cliente.listar_calendarios()
    assert [(c.id, c.nombre, c.principal, c.rol) for c in calendarios] == [
        ("yo@gmail.com", "yo@gmail.com", True, "owner"),
        ("cal-prueba", "Prueba", False, "writer"),
    ]


# --- Escrituras ------------------------------------------------------------------------


def test_crear_evento_envia_hora_argentina_color_e_id_propio(servicio_falso, cliente) -> None:
    evento = cliente.crear_evento("María Pérez - Elena", _dt(2, 15), _dt(2, 16, 30), color_id="1")
    cuerpo = servicio_falso.llamadas_de("events.insert")[0]["parametros"]["body"]
    assert cuerpo["start"] == {"dateTime": "2026-12-02T15:00:00-03:00", "timeZone": TZ.key}
    assert cuerpo["end"]["dateTime"] == "2026-12-02T16:30:00-03:00"
    assert cuerpo["colorId"] == "1"
    validar_id_evento(cuerpo["id"])
    assert evento.id == cuerpo["id"]
    assert evento.inicio == _dt(2, 15)
    assert evento.etag is not None
    # Los colores se escriben con colorId sin activar el sistema de etiquetas.
    assert "eventLabelVersion" not in servicio_falso.llamadas_de("events.insert")[0]["parametros"]


def test_crear_evento_convierte_horas_de_otra_zona(servicio_falso, cliente) -> None:
    inicio_utc = datetime(2026, 12, 2, 18, 0, tzinfo=timezone.utc)
    cliente.crear_evento("Turno", inicio_utc, inicio_utc + timedelta(hours=1))
    cuerpo = servicio_falso.llamadas_de("events.insert")[0]["parametros"]["body"]
    assert cuerpo["start"]["dateTime"] == "2026-12-02T15:00:00-03:00"


def test_crear_evento_valida_datos(cliente) -> None:
    with pytest.raises(ValueError):
        cliente.crear_evento("x", _dt(2, 10), _dt(2, 10))
    with pytest.raises(ValueError):
        cliente.crear_evento("x", datetime(2026, 12, 2, 10), datetime(2026, 12, 2, 11))
    with pytest.raises(ValueError):
        cliente.crear_evento("x", _dt(2, 10), _dt(2, 11), evento_id="ID-INVALIDO")


def test_crear_evento_reintentado_no_se_duplica(servicio_falso, cliente) -> None:
    primero = cliente.crear_evento("Turno", _dt(2, 10), _dt(2, 11), evento_id="turno00001")
    # Un reintento con el mismo ID (por ejemplo tras perder la respuesta) devuelve el mismo evento.
    segundo = cliente.crear_evento("Turno", _dt(2, 10), _dt(2, 11), evento_id="turno00001")
    assert segundo.id == primero.id
    assert len(servicio_falso.eventos_activos()) == 1


def test_crear_evento_con_id_de_evento_borrado_falla_claro(servicio_falso, cliente) -> None:
    cliente.crear_evento("Turno", _dt(2, 10), _dt(2, 11), evento_id="turno00002")
    cliente.borrar_evento("turno00002")
    with pytest.raises(ErrorGoogle, match="ID nuevo"):
        cliente.crear_evento("Turno", _dt(2, 10), _dt(2, 11), evento_id="turno00002")


def test_crear_evento_de_dia_completo_con_fin_inclusivo(servicio_falso, cliente) -> None:
    evento = cliente.crear_evento_dia_completo("VACACIONES - Elena", date(2026, 12, 7), date(2026, 12, 9))
    cuerpo = servicio_falso.llamadas_de("events.insert")[0]["parametros"]["body"]
    assert cuerpo["start"] == {"date": "2026-12-07"}
    assert cuerpo["end"] == {"date": "2026-12-10"}
    assert evento.todo_el_dia is True
    assert evento.inicio == datetime(2026, 12, 7, tzinfo=TZ)
    with pytest.raises(ValueError):
        cliente.crear_evento_dia_completo("x", date(2026, 12, 9), date(2026, 12, 7))


def test_actualizar_evento_cambia_solo_lo_indicado(servicio_falso, cliente) -> None:
    creado = cliente.crear_evento("María Pérez", _dt(2, 15), _dt(2, 16), color_id="1", descripcion="nota")
    editado = cliente.actualizar_evento(creado.id, titulo="María Pérez - Elena")
    assert servicio_falso.llamadas_de("events.patch")[0]["parametros"]["body"] == {"summary": "María Pérez - Elena"}
    assert editado.titulo == "María Pérez - Elena"
    assert editado.color_id == "1"
    assert editado.descripcion == "nota"
    assert editado.inicio == _dt(2, 15)

    movido = cliente.actualizar_evento(creado.id, inicio=_dt(2, 17), fin=_dt(2, 18), color_id="3")
    assert (movido.inicio, movido.fin, movido.color_id) == (_dt(2, 17), _dt(2, 18), "3")


def test_actualizar_evento_valida_parametros(cliente) -> None:
    creado = cliente.crear_evento("Turno", _dt(2, 15), _dt(2, 16))
    with pytest.raises(ValueError, match="ningún cambio"):
        cliente.actualizar_evento(creado.id)
    with pytest.raises(ValueError, match="juntos"):
        cliente.actualizar_evento(creado.id, inicio=_dt(2, 16))
    with pytest.raises(ValueError):
        cliente.actualizar_evento(creado.id, inicio=_dt(2, 16), fin=_dt(2, 15))


def test_actualizar_con_etag_vigente_manda_if_match(servicio_falso, cliente) -> None:
    creado = cliente.crear_evento("Turno", _dt(2, 15), _dt(2, 16))
    cliente.actualizar_evento(creado.id, titulo="Turno editado", etag_esperado=creado.etag)
    assert servicio_falso.llamadas_de("events.patch")[0]["headers"]["If-Match"] == creado.etag


def test_actualizar_con_etag_viejo_no_pisa_el_cambio_ajeno(servicio_falso, cliente) -> None:
    creado = cliente.crear_evento("María Pérez - Elena", _dt(2, 15), _dt(2, 16))
    # Una empleada lo cambia desde el celular mientras tanto.
    servicio_falso.eventos[creado.id]["summary"] = "Lucía Gómez - Elena"
    servicio_falso._sellar(servicio_falso.eventos[creado.id])

    with pytest.raises(EventoCambiadoError) as info:
        cliente.actualizar_evento(creado.id, color_id="3", etag_esperado=creado.etag)
    assert info.value.evento_actual is not None
    assert info.value.evento_actual.titulo == "Lucía Gómez - Elena"
    assert servicio_falso.eventos[creado.id].get("colorId") is None


def test_actualizar_reintentado_que_ya_se_aplico_no_falla(servicio_falso, cliente) -> None:
    creado = cliente.crear_evento("Turno", _dt(2, 15), _dt(2, 16))
    # La primera edición llegó a Google pero se perdió la respuesta: el etag ya cambió.
    servicio_falso.eventos[creado.id]["summary"] = "Turno editado"
    servicio_falso._sellar(servicio_falso.eventos[creado.id])

    resultado = cliente.actualizar_evento(creado.id, titulo="Turno editado", etag_esperado=creado.etag)
    assert resultado.titulo == "Turno editado"


def test_borrar_evento(servicio_falso, cliente) -> None:
    creado = cliente.crear_evento("LIBRE", _dt(2, 15), _dt(2, 16))
    cliente.borrar_evento(creado.id, etag_esperado=creado.etag)
    assert servicio_falso.eventos_activos() == []
    with pytest.raises(EventoNoEncontradoError):
        cliente.obtener_evento(creado.id)
    # Borrar algo que ya no existe no es un error: el resultado buscado ya se cumple.
    cliente.borrar_evento(creado.id)
    cliente.borrar_evento("noexiste01")


def test_borrar_con_etag_viejo_no_borra_un_evento_cambiado(servicio_falso, cliente) -> None:
    creado = cliente.crear_evento("LIBRE", _dt(2, 15), _dt(2, 16))
    servicio_falso.eventos[creado.id]["summary"] = "Ana Ruiz - Elena"  # LIBRE sobreescrito a mano
    servicio_falso._sellar(servicio_falso.eventos[creado.id])

    with pytest.raises(EventoCambiadoError) as info:
        cliente.borrar_evento(creado.id, etag_esperado=creado.etag)
    assert info.value.evento_actual.titulo == "Ana Ruiz - Elena"
    assert len(servicio_falso.eventos_activos()) == 1


def test_modo_solo_lectura_no_escribe_nada(servicio_falso) -> None:
    servicio_falso.agregar_evento(id="existente1", summary="LIBRE", start=_horario(2, 9), end=_horario(2, 10))
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=True)

    assert len(cliente.listar_eventos(_dt(2, 0), _dt(3, 0))) == 1
    with pytest.raises(ModoSoloLecturaError):
        cliente.crear_evento("x", _dt(2, 10), _dt(2, 11))
    with pytest.raises(ModoSoloLecturaError):
        cliente.crear_evento_dia_completo("x", date(2026, 12, 2), date(2026, 12, 2))
    with pytest.raises(ModoSoloLecturaError):
        cliente.actualizar_evento("existente1", titulo="x")
    with pytest.raises(ModoSoloLecturaError):
        cliente.borrar_evento("existente1")
    metodos = {llamada["metodo"] for llamada in servicio_falso.llamadas}
    assert metodos == {"events.list"}


# --- Errores de red, cuota y sesión ---------------------------------------------------


@pytest.mark.parametrize(
    "falla",
    [
        OSError("Network is unreachable"),
        TimeoutError("timed out"),
        httplib2.ServerNotFoundError("Unable to find the server at www.googleapis.com"),
        TransportError("sin conexión"),
    ],
)
def test_sin_internet_se_informa_y_es_reintentable(servicio_falso, cliente, falla) -> None:
    servicio_falso.fallas.append(falla)
    with pytest.raises(SinConexionError) as info:
        cliente.listar_eventos(_dt(2, 0), _dt(3, 0))
    assert info.value.reintentable is True


@pytest.mark.parametrize(
    ("estado", "motivo"),
    [(429, "rateLimitExceeded"), (403, "userRateLimitExceeded"), (403, "rateLimitExceeded"), (500, ""), (503, "")],
)
def test_limites_de_uso_y_errores_de_google_son_temporales(servicio_falso, cliente, error_http, estado, motivo) -> None:
    servicio_falso.fallas.append(error_http(estado, motivo))
    with pytest.raises(ErrorTemporalGoogleError) as info:
        cliente.listar_eventos(_dt(2, 0), _dt(3, 0))
    assert info.value.reintentable is True


def test_falta_de_permiso_no_es_reintentable(servicio_falso, cliente, error_http) -> None:
    servicio_falso.fallas.append(error_http(403, "forbidden", "Forbidden"))
    with pytest.raises(ErrorGoogle, match="no tiene permiso") as info:
        cliente.crear_evento("x", _dt(2, 10), _dt(2, 11))
    assert info.value.reintentable is False


def test_sesion_rechazada_o_revocada_pide_iniciar_sesion(servicio_falso, cliente, error_http) -> None:
    servicio_falso.fallas.append(error_http(401, "authError", "Invalid Credentials"))
    with pytest.raises(SesionRequeridaError):
        cliente.obtener_paleta_colores()
    servicio_falso.fallas.append(RefreshError("invalid_grant: Token has been expired or revoked."))
    with pytest.raises(SesionRequeridaError):
        cliente.obtener_paleta_colores()


def test_error_de_renovacion_temporal_se_reintenta(servicio_falso, cliente) -> None:
    servicio_falso.fallas.append(RefreshError("internal_failure", retryable=True))
    with pytest.raises(ErrorTemporalGoogleError):
        cliente.obtener_paleta_colores()


def test_pedido_rechazado_muestra_el_motivo(servicio_falso, cliente, error_http) -> None:
    servicio_falso.fallas.append(error_http(400, "timeRangeEmpty", "The specified time range is empty."))
    with pytest.raises(ErrorGoogle, match="time range is empty"):
        cliente.crear_evento("x", _dt(2, 10), _dt(2, 11))


def test_crear_evento_en_calendario_inexistente_lo_dice_claro(servicio_falso) -> None:
    cliente = ClienteCalendar(servicio_falso, "otro-calendario", TZ, solo_lectura=False)
    with pytest.raises(ErrorGoogle, match="No se encontró el calendario 'otro-calendario'"):
        cliente.crear_evento("Turno", _dt(2, 10), _dt(2, 11))


# --- Etiquetas de color (sistema de colores de Google de 2026) ---------------------------

ETIQUETA_A = "6e39f010-5f9a-40fd-a5c6-c4853f8236ca"
ETIQUETA_B = "292859ef-c00e-4d3d-b7a9-4a874d9eda3c"


def test_es_etiqueta_distingue_colores_clasicos() -> None:
    from turnos.calendario_google import es_etiqueta

    assert es_etiqueta(ETIQUETA_A) is True
    assert es_etiqueta("7") is False
    assert es_etiqueta(" 11 ") is False


def test_color_efectivo_prefiere_la_etiqueta() -> None:
    base = {"id": "conetiqueta1", "summary": "Turno libre", "start": _horario(2, 9), "end": _horario(2, 10)}
    assert evento_desde_api({**base, "eventLabelId": ETIQUETA_A, "colorId": "3"}, TZ).color == ETIQUETA_A
    assert evento_desde_api({**base, "colorId": "3"}, TZ).color == "3"
    assert evento_desde_api(base, TZ).color is None


def test_crear_evento_con_etiqueta_usa_event_label_id(servicio_falso, cliente) -> None:
    evento = cliente.crear_evento("Turno libre", _dt(2, 15), _dt(2, 16), color_id=ETIQUETA_A)
    llamada = servicio_falso.llamadas_de("events.insert")[0]
    assert llamada["parametros"]["eventLabelVersion"] == 1
    assert llamada["parametros"]["body"]["eventLabelId"] == ETIQUETA_A
    assert "colorId" not in llamada["parametros"]["body"]
    assert evento.etiqueta_id == ETIQUETA_A
    assert evento.color == ETIQUETA_A


def test_cambiar_solo_el_titulo_no_toca_la_etiqueta(servicio_falso, cliente) -> None:
    creado = cliente.crear_evento("Turno libre", _dt(2, 15), _dt(2, 16), color_id=ETIQUETA_A)
    editado = cliente.actualizar_evento(creado.id, titulo="Ana Ruiz")
    assert "eventLabelVersion" not in servicio_falso.llamadas_de("events.patch")[0]["parametros"]
    assert editado.etiqueta_id == ETIQUETA_A


def test_cambiar_la_etiqueta_de_un_evento(servicio_falso, cliente) -> None:
    creado = cliente.crear_evento("Ana Ruiz", _dt(2, 15), _dt(2, 16), color_id="3")
    editado = cliente.actualizar_evento(creado.id, color_id=ETIQUETA_B, etag_esperado=creado.etag)
    llamada = servicio_falso.llamadas_de("events.patch")[0]
    assert llamada["parametros"]["eventLabelVersion"] == 1
    assert llamada["parametros"]["body"] == {"eventLabelId": ETIQUETA_B}
    assert editado.color == ETIQUETA_B


def test_reintento_de_cambio_de_etiqueta_ya_aplicado(servicio_falso, cliente) -> None:
    creado = cliente.crear_evento("Ana Ruiz", _dt(2, 15), _dt(2, 16), color_id=ETIQUETA_A)
    servicio_falso.eventos[creado.id]["eventLabelId"] = ETIQUETA_B  # Llegó, pero se perdió la respuesta
    servicio_falso._sellar(servicio_falso.eventos[creado.id])
    resultado = cliente.actualizar_evento(creado.id, color_id=ETIQUETA_B, etag_esperado=creado.etag)
    assert resultado.color == ETIQUETA_B


def _etiquetas_de_prueba():
    from turnos.calendario_google import EtiquetaColor

    return [
        EtiquetaColor(id=ETIQUETA_A, fondo="#7986cb"),
        EtiquetaColor(id=ETIQUETA_B, fondo="#33b679", nombre="Verde"),
        EtiquetaColor(id="6e39aaaa-0000-4000-8000-000000000000", fondo="#d50000"),
    ]


@pytest.mark.parametrize(
    ("escrito", "esperado"),
    [
        ("3", "3"),
        (ETIQUETA_B, ETIQUETA_B),
        ("292859ef", ETIQUETA_B),
        ("6E39F010", ETIQUETA_A),
        ("#33B679", ETIQUETA_B),
        ("  6e39f010  ", ETIQUETA_A),
    ],
)
def test_resolver_color_acepta_colorid_etiqueta_comienzo_o_hexa(cliente, escrito, esperado) -> None:
    from turnos.calendario_google import resolver_color

    assert resolver_color(escrito, cliente.obtener_paleta_colores(), _etiquetas_de_prueba()) == esperado


@pytest.mark.parametrize(("escrito", "mensaje"), [("6e39", "varias etiquetas"), ("zzz", "No hay ningún color"), ("", "Falta")])
def test_resolver_color_avisa_si_es_ambiguo_o_no_existe(cliente, escrito, mensaje) -> None:
    from turnos.calendario_google import resolver_color

    with pytest.raises(ValueError, match=mensaje):
        resolver_color(escrito, cliente.obtener_paleta_colores(), _etiquetas_de_prueba())


def test_colores_de_empleadas_con_etiquetas(cliente) -> None:
    franja = {1: FranjaHoraria(time(15, 0), time(19, 0))}
    empleadas = [
        Empleada(id=1, nombre="Elena", color_id=ETIQUETA_A, bloque_habitual_min=90, horarios_por_dia=franja),
        Empleada(id=2, nombre="Paula", color_id="ffffffff-0000-4000-8000-000000000000", bloque_habitual_min=60, horarios_por_dia=franja),
    ]
    fuera = colores_fuera_de_paleta(empleadas, cliente.obtener_paleta_colores(), _etiquetas_de_prueba())
    assert [e.nombre for e in fuera] == ["Paula"]
