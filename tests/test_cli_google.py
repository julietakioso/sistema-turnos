"""Pruebas de los comandos de consola de la Etapa 2 contra un calendario falso."""

import io
import json
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from turnos import cli_google
from turnos.calendario_google import ClienteCalendar
from turnos.sesion_google import SesionRequeridaError, SinConexionError

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
ETIQUETA_A = "6e39f010-5f9a-40fd-a5c6-c4853f8236ca"
ETIQUETA_B = "292859ef-c00e-4d3d-b7a9-4a874d9eda3c"


def _escribir_config(tmp_path: Path, **cambios) -> Path:
    horario = {"martes": {"inicio": "15:00", "fin": "19:30"}}
    data = {
        "zona_horaria": "America/Argentina/Buenos_Aires",
        "fecha_implementacion": "2026-12-01",
        "modo_solo_lectura": False,
        "calendario_id": "cal-prueba",
        "credenciales_path": "credenciales/client_secret.json",
        "semanas_libre_adelante": 6,
        "empleadas": [
            {"id": 1, "nombre": "Elena", "color_id": "1", "bloque_habitual_min": 90, "horarios_por_dia": horario},
            {"id": 2, "nombre": "Paula", "color_id": "3", "bloque_habitual_min": 60, "horarios_por_dia": horario},
        ],
    }
    data.update(cambios)
    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps(data), encoding="utf-8")
    return ruta


def _correr(argv, servicio, *, confirmar=lambda _pregunta: "s", preparar_cliente=None):
    salida = io.StringIO()

    def fabrica(config, base):
        cliente = ClienteCalendar(
            servicio, config.calendario_id, config.zona_horaria, solo_lectura=config.modo_solo_lectura
        )
        if preparar_cliente is not None:
            preparar_cliente(cliente)
        return cliente

    codigo = cli_google.main(argv, fabrica_cliente=fabrica, salida=salida, confirmar=confirmar)
    return codigo, salida.getvalue()


def _horario(fecha, hora: int, minuto: int = 0) -> dict:
    return {"dateTime": datetime.combine(fecha, time(hora, minuto), tzinfo=TZ).isoformat()}


def _manana():
    return datetime.now(TZ).date() + timedelta(days=1)


# --- prueba ------------------------------------------------------------------------------


def test_prueba_completa_crea_edita_y_borra(tmp_path, servicio_falso) -> None:
    ruta = _escribir_config(tmp_path)
    codigo, salida = _correr(["prueba", "--config", str(ruta)], servicio_falso)

    assert codigo == 0, salida
    assert "OK  Crear evento" in salida
    assert "OK  Editar título y color clásico: color 1" in salida
    assert "OK  No pisar cambios ajenos" in salida
    assert "OK  Crear evento de día completo" in salida
    assert "Todo OK" in salida
    assert servicio_falso.eventos_activos() == []


def test_prueba_no_escribe_en_modo_solo_lectura(tmp_path, servicio_falso, capsys) -> None:
    ruta = _escribir_config(tmp_path, modo_solo_lectura=True)
    codigo, _ = _correr(["prueba", "--config", str(ruta)], servicio_falso)

    assert codigo == 1
    assert "modo_solo_lectura" in capsys.readouterr().err
    assert servicio_falso.llamadas == []


def test_prueba_se_cancela_si_no_se_confirma(tmp_path, servicio_falso) -> None:
    ruta = _escribir_config(tmp_path)
    codigo, salida = _correr(["prueba", "--config", str(ruta)], servicio_falso, confirmar=lambda _p: "n")

    assert codigo == 1
    assert "Cancelado" in salida
    assert servicio_falso.llamadas == []


def test_prueba_borra_lo_creado_si_algo_falla(tmp_path, servicio_falso, capsys) -> None:
    ruta = _escribir_config(tmp_path)

    def cortar_edicion(cliente):
        def sin_red(*args, **kwargs):
            raise SinConexionError("Se cortó internet.")

        cliente.actualizar_evento = sin_red

    codigo, _ = _correr(["prueba", "--config", str(ruta), "--si"], servicio_falso, preparar_cliente=cortar_edicion)

    assert codigo == 1
    assert "Se cortó internet." in capsys.readouterr().err
    assert servicio_falso.llamadas_de("events.insert")
    assert servicio_falso.eventos_activos() == []


# --- eventos ------------------------------------------------------------------------------


def test_eventos_muestra_como_interpreta_cada_uno(tmp_path, servicio_falso) -> None:
    manana = _manana()
    servicio_falso.agregar_evento(
        summary="LIBRE", colorId="1", start=_horario(manana, 15), end=_horario(manana, 16, 30), recurringEventId="serie1"
    )
    servicio_falso.agregar_evento(summary="María Pérez", colorId="3", start=_horario(manana, 14), end=_horario(manana, 15))
    servicio_falso.agregar_evento(
        summary="Ana Ruiz - Elena", colorId="3", start=_horario(manana, 16), end=_horario(manana, 17)
    )
    servicio_falso.agregar_evento(
        summary="FRANCO - Elena", start={"date": manana.isoformat()}, end={"date": (manana + timedelta(days=1)).isoformat()}
    )
    ruta = _escribir_config(tmp_path)
    codigo, salida = _correr(["eventos", "--config", str(ruta), "--dias", "3"], servicio_falso)

    assert codigo == 0, salida
    assert "Eventos de los próximos 3 días: 4" in salida
    assert "LIBRE de Elena" in salida
    assert "[color 1, serie]" in salida
    assert "TURNO de Paula | clienta: María Pérez | se normalizaría a 'María Pérez - Paula' (color 3)" in salida
    assert "a verificar: conflicto_empleada" in salida
    assert "todo el día" in salida
    assert "BLOQUEO de Elena" in salida
    assert "nombre_desconocido" not in salida


def test_eventos_con_dias_invalidos(tmp_path, servicio_falso, capsys) -> None:
    ruta = _escribir_config(tmp_path)
    codigo, _ = _correr(["eventos", "--config", str(ruta), "--dias", "0"], servicio_falso)
    assert codigo == 1
    assert "--dias" in capsys.readouterr().err


# --- colores y calendarios ----------------------------------------------------------------


def test_colores_avisa_etiquetas_sin_duena_y_colores_inexistentes(tmp_path, servicio_falso) -> None:
    servicio = servicio_falso
    servicio.paleta = {str(i): {"background": "#a4bdfc", "foreground": "#1d1d1d"} for i in range(1, 12)}
    servicio.etiquetas = [
        {"id": "1b4e28ba-2fa1-11d2-883f-0016d3cca427", "backgroundColor": "#039be5", "name": "Celeste"}
    ]
    manana = _manana()
    servicio.agregar_evento(summary="LIBRE", colorId="1", start=_horario(manana, 9), end=_horario(manana, 10))
    servicio.agregar_evento(
        summary="Turno",
        eventLabelId="1b4e28ba-2fa1-11d2-883f-0016d3cca427",
        start=_horario(manana, 10),
        end=_horario(manana, 11),
    )
    servicio.agregar_evento(summary="Sin color", start=_horario(manana, 11), end=_horario(manana, 12))
    empleadas_config = json.loads(_escribir_config(tmp_path).read_text(encoding="utf-8"))["empleadas"]
    empleadas_config[1]["color_id"] = "14"
    ruta = _escribir_config(tmp_path, empleadas=empleadas_config)

    codigo, salida = _correr(["colores", "--config", str(ruta)], servicio)

    assert codigo == 0, salida
    assert "Paleta clásica de Google (colors.get): 11 colores" in salida
    assert "Etiquetas de color del calendario (sistema nuevo de Google): 1" in salida
    assert "Elena: color 1 (#a4bdfc, paleta clásica)" in salida
    assert "Paula: color 14  -> NO EXISTE en este calendario" in salida
    assert "color 1 (#a4bdfc, paleta clásica): 1 eventos, ej. 'LIBRE'" in salida
    assert "-> Elena" in salida
    assert "etiqueta 1b4e28ba (#039be5, Celeste): 1 eventos, ej. 'Turno'" in salida
    assert "-> sin empleada asignada" in salida
    assert "sin color: 1 eventos" in salida
    assert "asignar-color NOMBRE COLOR" in salida
    assert "ATENCIÓN: hay empleadas con un color que no existe" in salida


def test_colores_todos_lista_la_paleta_y_las_etiquetas(tmp_path, servicio_falso) -> None:
    servicio_falso.etiquetas = [{"id": ETIQUETA_A, "backgroundColor": "#7986cb"}]
    ruta = _escribir_config(tmp_path)
    codigo, salida = _correr(["colores", "--todos", "--config", str(ruta)], servicio_falso)
    assert codigo == 0
    assert "color 24  #000018" in salida
    assert f"etiqueta {ETIQUETA_A}  #7986cb" in salida


def test_colores_sin_calendario_configurado_muestra_solo_la_paleta(tmp_path, servicio_falso) -> None:
    ruta = _escribir_config(tmp_path, calendario_id="")
    codigo, salida = _correr(["colores", "--config", str(ruta)], servicio_falso)
    assert codigo == 0
    assert "24 colores" in salida
    assert "Completá 'calendario_id'" in salida


def test_calendarios_lista_ids_y_marca_el_configurado(tmp_path, servicio_falso) -> None:
    servicio_falso.calendarios = [
        {"id": "julieta@gmail.com", "summary": "julieta@gmail.com", "primary": True, "accessRole": "owner"},
        {"id": "cal-prueba", "summary": "Turnos prueba", "accessRole": "writer"},
    ]
    ruta = _escribir_config(tmp_path)
    codigo, salida = _correr(["calendarios", "--config", str(ruta)], servicio_falso)

    assert codigo == 0
    assert "   julieta@gmail.com (principal)" in salida
    assert " * Turnos prueba" in salida
    assert "ID: cal-prueba   permiso: puede editar" in salida


def test_calendarios_avisa_si_el_configurado_no_esta(tmp_path, servicio_falso) -> None:
    ruta = _escribir_config(tmp_path, calendario_id="otro@group.calendar.google.com")
    _, salida = _correr(["calendarios", "--config", str(ruta)], servicio_falso)
    assert "no está en esta cuenta" in salida


# --- errores y sesión -----------------------------------------------------------------------


def test_sin_config_explica_como_crearla(tmp_path, servicio_falso, capsys) -> None:
    codigo, _ = _correr(["calendarios", "--config", str(tmp_path / "config.json")], servicio_falso)
    assert codigo == 1
    assert "config.example.json" in capsys.readouterr().err


def test_sin_sesion_sugiere_iniciarla(tmp_path, capsys) -> None:
    ruta = _escribir_config(tmp_path)

    def fabrica(config, base):
        raise SesionRequeridaError("Todavía no se inició sesión con Google.")

    codigo = cli_google.main(["eventos", "--config", str(ruta)], fabrica_cliente=fabrica, salida=io.StringIO())
    assert codigo == 1
    assert "python -m turnos.cli_google login" in capsys.readouterr().err


def test_logout_sin_sesion(tmp_path, servicio_falso) -> None:
    ruta = _escribir_config(tmp_path)
    codigo, salida = _correr(["logout", "--config", str(ruta)], servicio_falso)
    assert codigo == 0
    assert "No había ninguna sesión" in salida


def test_comando_desconocido_muestra_ayuda(capsys) -> None:
    with pytest.raises(SystemExit):
        cli_google.main(["cualquiera"])
    assert "COMANDO" in capsys.readouterr().err


# --- Empleadas con etiquetas de color -------------------------------------------------------


def _config_con_etiquetas(tmp_path: Path) -> Path:
    empleadas = json.loads(_escribir_config(tmp_path).read_text(encoding="utf-8"))["empleadas"]
    empleadas[0]["color_id"] = ETIQUETA_A
    empleadas[1]["color_id"] = ETIQUETA_B
    return _escribir_config(tmp_path, empleadas=empleadas)


def test_eventos_reconoce_empleadas_por_etiqueta(tmp_path, servicio_falso) -> None:
    manana = _manana()
    servicio_falso.agregar_evento(
        summary="Turno libre", eventLabelId=ETIQUETA_A, start=_horario(manana, 10), end=_horario(manana, 11)
    )
    servicio_falso.agregar_evento(
        summary="Jorgelina Kioso", eventLabelId=ETIQUETA_B, start=_horario(manana, 15), end=_horario(manana, 16)
    )
    codigo, salida = _correr(["eventos", "--config", str(_config_con_etiquetas(tmp_path))], servicio_falso)

    assert codigo == 0, salida
    assert "Turno libre  [etiqueta 6e39f010]" in salida
    assert "LIBRE de Elena" in salida
    assert (
        "TURNO de Paula | clienta: Jorgelina Kioso | se normalizaría a 'Jorgelina Kioso - Paula' "
        "(etiqueta 292859ef)"
    ) in salida
    assert "sin_color" not in salida


def test_asignar_color_con_el_comienzo_de_la_etiqueta(tmp_path, servicio_falso) -> None:
    servicio_falso.etiquetas = [
        {"id": ETIQUETA_A, "backgroundColor": "#7986cb"},
        {"id": ETIQUETA_B, "backgroundColor": "#33b679"},
    ]
    ruta = _escribir_config(tmp_path)
    codigo, salida = _correr(["asignar-color", "elena", "6e39f010", "--config", str(ruta)], servicio_falso)

    assert codigo == 0, salida
    assert "Listo: Elena ahora tiene etiqueta 6e39f010 (#7986cb)." in salida
    guardada = json.loads(ruta.read_text(encoding="utf-8"))
    assert guardada["empleadas"][0]["color_id"] == ETIQUETA_A
    assert guardada["empleadas"][1]["color_id"] == "3"
    assert guardada["calendario_id"] == "cal-prueba"

    codigo, _ = _correr(["asignar-color", "Paula", "#33b679", "--config", str(ruta)], servicio_falso)
    assert codigo == 0
    assert json.loads(ruta.read_text(encoding="utf-8"))["empleadas"][1]["color_id"] == ETIQUETA_B


@pytest.mark.parametrize(
    ("argumentos", "mensaje"),
    [
        (["Marta", "6e39f010"], "Las empleadas son: Elena, Paula"),
        (["Elena", "zzz"], "No hay ningún color"),
        (["Elena", "3"], "ya lo tiene Paula"),
    ],
)
def test_asignar_color_avisa_los_errores(tmp_path, servicio_falso, capsys, argumentos, mensaje) -> None:
    servicio_falso.etiquetas = [{"id": ETIQUETA_A, "backgroundColor": "#7986cb"}]
    ruta = _escribir_config(tmp_path)
    antes = ruta.read_text(encoding="utf-8")
    codigo, _ = _correr(["asignar-color", *argumentos, "--config", str(ruta)], servicio_falso)

    assert codigo == 1
    assert mensaje in capsys.readouterr().err
    assert ruta.read_text(encoding="utf-8") == antes


def test_prueba_verifica_las_etiquetas(tmp_path, servicio_falso) -> None:
    servicio_falso.etiquetas = [{"id": ETIQUETA_A, "backgroundColor": "#7986cb"}]
    codigo, salida = _correr(["prueba", "--si", "--config", str(_config_con_etiquetas(tmp_path))], servicio_falso)

    assert codigo == 0, salida
    assert "OK  Leer los colores: 24 de la paleta clásica y 1 etiquetas" in salida
    assert "OK  Poner color con etiqueta: etiqueta 6e39f010" in salida
    assert "OK  Cambiar el título sin perder la etiqueta" in salida
    assert servicio_falso.eventos_activos() == []


def test_prueba_avisa_si_google_borra_la_etiqueta(tmp_path, servicio_falso, capsys) -> None:
    servicio_falso.etiquetas = [{"id": ETIQUETA_A, "backgroundColor": "#7986cb"}]
    parchear_original = servicio_falso._parchear

    def parchear_que_borra_etiqueta(kw, headers):
        evento = parchear_original(kw, headers)
        if kw.get("eventLabelVersion") != 1:
            servicio_falso.eventos[kw["eventId"]].pop("eventLabelId", None)
            evento.pop("eventLabelId", None)
        return evento

    servicio_falso._parchear = parchear_que_borra_etiqueta
    codigo, _ = _correr(["prueba", "--si", "--config", str(_config_con_etiquetas(tmp_path))], servicio_falso)

    assert codigo == 1
    assert "le quitó la etiqueta" in capsys.readouterr().err
    assert servicio_falso.eventos_activos() == []
