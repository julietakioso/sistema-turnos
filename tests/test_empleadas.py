"""Alta, edición y baja de empleadas (pestaña Nosotras) y sus reglas de seguridad."""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from turnos.base_datos import conectar
from turnos.calendario_google import ColorGoogle, EtiquetaColor, _color_sin_asignar_de
from turnos.config import cargar_config, cargar_config_desde_dict, config_a_dict
from turnos.empleadas import (
    BajaNoPermitidaError,
    DatosEmpleadaInvalidosError,
    OpcionColor,
    borrar_empleada,
    colores_de_google,
    colores_disponibles,
    guardar_colores,
    guardar_empleada,
    leer_hora,
    resumen_horario,
)
from turnos.modelos import EstadoVerificacion, FranjaHoraria, MotivoVerificacion, Turno
from turnos.repositorio import ORIGEN_CALENDAR, Repositorio
from turnos.titulos import _buscar_empleada_por_color

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
AHORA = datetime(2026, 12, 1, 15, 30, tzinfo=TZ)  # martes
LARA, NATI = "4", "2"

CONFIG = {
    "zona_horaria": "America/Argentina/Buenos_Aires",
    "fecha_implementacion": "2026-12-01",
    "password_local": "x",
    "empleadas": [
        {"id": 1, "nombre": "Lara", "color_id": LARA, "bloque_habitual_min": 90,
         "horarios_por_dia": {"miercoles": {"inicio": "15:00", "fin": "19:30"}}},
        {"id": 2, "nombre": "Nati", "color_id": NATI, "bloque_habitual_min": 60,
         "horarios_por_dia": {"miercoles": {"inicio": "14:00", "fin": "19:00"}}},
    ],
}
LUNES_CORTADO = {0: [("9:00", "13:00"), ("15:00", "19:00")]}


@pytest.fixture
def ruta(tmp_path):
    archivo = tmp_path / "config.json"
    archivo.write_text(json.dumps(CONFIG), encoding="utf-8")
    return archivo


@pytest.fixture
def repo(tmp_path, ruta):
    conexion = conectar(tmp_path / "turnos.db")
    repositorio = Repositorio(conexion, TZ)
    repositorio.sincronizar_empleadas(cargar_config(ruta).empleadas)
    repositorio.commit()
    yield repositorio
    conexion.close()


def _alta(ruta, repo, **cambios):
    datos = {"nombre": "Vero", "color": "7", "bloque": "60", "horarios": LUNES_CORTADO, "ahora": AHORA, **cambios}
    return guardar_empleada(ruta, repo, **datos)


def _turno(repo, empleada_id, color, dias=1, hora=10, titulo="Ana Ruiz"):
    inicio = datetime.combine(AHORA.date() + timedelta(days=dias), time(hora), tzinfo=TZ)
    turno = Turno(inicio, inicio + timedelta(hours=1), empleada_id=empleada_id, evento_google_id=f"ev{dias}{hora}{empleada_id}")
    guardado = repo.insertar_turno(turno, titulo, color, ORIGEN_CALENDAR)
    repo.commit()
    return guardado


def _errores(ruta, repo, **cambios) -> dict[str, str]:
    with pytest.raises(DatosEmpleadaInvalidosError) as exc:
        _alta(ruta, repo, **cambios)
    return exc.value.errores


# --- Alta --------------------------------------------------------------------------------


def test_agregar_empleada_la_guarda_en_config_y_en_la_base(ruta, repo):
    vero = _alta(ruta, repo, nombre="  Vero   Paz ")
    assert vero.id == 3 and vero.nombre == "Vero Paz"
    config = cargar_config(ruta)
    assert [e.nombre for e in config.empleadas] == ["Lara", "Nati", "Vero Paz"]
    guardada = config.empleadas[2]
    assert guardada.horarios_por_dia == {0: (FranjaHoraria(time(9), time(13)), FranjaHoraria(time(15), time(19)))}
    assert guardada.color_id == "7" and guardada.bloque_habitual_min == 60
    fila = repo.conexion.execute("SELECT nombre, color_id FROM empleadas WHERE id = 3").fetchone()
    assert tuple(fila) == ("Vero Paz", "7")
    assert resumen_horario(guardada) == [("Lun", "9:00–13:00 y 15:00–19:00")]


def test_turnos_habituales_de_2h(ruta, repo):
    vero = _alta(ruta, repo, bloque="120")
    assert vero.bloque_habitual_min == 120 and cargar_config(ruta).empleadas[2].bloque_habitual_min == 120


def test_el_numero_de_una_empleada_borrada_no_se_repite(ruta, repo):
    _alta(ruta, repo)
    borrar_empleada(ruta, repo, 3, AHORA)
    assert _alta(ruta, repo, nombre="Sofi").id == 4


@pytest.mark.parametrize(
    ("cambios", "campo", "texto"),
    [
        ({"nombre": "  "}, "nombre", "Falta el nombre"),
        ({"nombre": "LÁRA"}, "nombre", "Ya hay una empleada que se llama Lara"),
        ({"nombre": "Ana-Laura"}, "nombre", "Sin guiones"),
        ({"color": ""}, "color", "Elegí un color"),
        ({"color": LARA}, "color", "Ese color ya es de Lara"),
        ({"bloque": "45"}, "bloque", "1h, 1h30 o 2h"),
        ({"horarios": {}}, "horarios", "al menos un día"),
        ({"horarios": {2: [("", "")]}}, "dia_2", "Cargá el horario de este día"),
        ({"horarios": {2: [("25:00", "13:00")]}}, "dia_2", "Completá las dos horas"),
        ({"horarios": {2: [("9:00", "")]}}, "dia_2", "Completá las dos horas"),
        ({"horarios": {2: [("9:10", "13:00")]}}, "dia_2", "en punto, y cuarto"),
        ({"horarios": {2: [("13:00", "9:00")]}}, "dia_2", "termina antes de empezar"),
        ({"horarios": {2: [("9:00", "13:00"), ("12:00", "15:00")]}}, "dia_2", "se pisan"),
    ],
)
def test_validaciones(ruta, repo, cambios, campo, texto):
    errores = _errores(ruta, repo, **cambios)
    assert texto in errores[campo]
    assert len(cargar_config(ruta).empleadas) == 2  # no se guardó nada


def test_horas_escritas_de_distintas_formas():
    assert leer_hora("9") == time(9) and leer_hora("09:30") == time(9, 30) and leer_hora("1430") == time(14, 30)
    assert leer_hora("9.15") == time(9, 15) and leer_hora("24:00") is None and leer_hora("hola") is None


def test_franjas_pegadas_quedan_como_una_sola(ruta, repo):
    vero = _alta(ruta, repo, horarios={4: [("9:00", "13:00"), ("13:00", "17:00")]})
    assert vero.horarios_por_dia == {4: (FranjaHoraria(time(9), time(17)),)}


# --- Edición y colores ---------------------------------------------------------------------


def test_editar_conserva_el_numero_y_recuerda_el_color_anterior(ruta, repo):
    lara = guardar_empleada(ruta, repo, empleada_id=1, nombre="Lara", color="9", bloque="90",
                            horarios={2: [("15:00", "19:30")]}, ahora=AHORA)
    assert lara.id == 1 and lara.colores_anteriores == (LARA,)
    guardada = cargar_config(ruta).empleadas[0]
    assert guardada.color_id == "9" and guardada.colores_anteriores == (LARA,)
    # Los turnos ya cargados con su color viejo se siguen reconociendo como de ella.
    assert _buscar_empleada_por_color(LARA, cargar_config(ruta).empleadas).nombre == "Lara"
    # Y vuelve a su color de antes sin problema.
    vuelta = guardar_empleada(ruta, repo, empleada_id=1, nombre="Lara", color=LARA, bloque="90",
                              horarios={2: [("15:00", "19:30")]}, ahora=AHORA)
    assert vuelta.colores_anteriores == ("9",)


def test_color_anterior_libre_pasa_a_la_empleada_nueva(ruta, repo):
    guardar_empleada(ruta, repo, empleada_id=1, nombre="Lara", color="9", bloque="90",
                     horarios={2: [("15:00", "19:30")]}, ahora=AHORA)
    _alta(ruta, repo, color=LARA)  # Lara no tiene turnos futuros con el 4
    config = cargar_config(ruta)
    assert config.empleadas[0].colores_anteriores == ()
    assert _buscar_empleada_por_color(LARA, config.empleadas).nombre == "Vero"


def test_color_que_sigue_en_turnos_futuros_de_otra_no_se_puede_usar(ruta, repo):
    _turno(repo, 1, LARA)
    _turno(repo, 1, LARA, dias=2)
    guardar_empleada(ruta, repo, empleada_id=1, nombre="Lara", color="9", bloque="90",
                     horarios={2: [("15:00", "19:30")]}, ahora=AHORA)
    errores = _errores(ruta, repo, color=LARA)
    assert "2 turnos de Lara" in errores["color"]
    # Cuando la sincronización les pone el color nuevo, el color se libera.
    for g in repo.turnos_entre(AHORA, AHORA + timedelta(days=30)):
        repo.actualizar_turno(g.turno, g.titulo, "9", g.origen)
    repo.commit()
    assert _alta(ruta, repo, color=LARA).color_id == LARA


def test_los_turnos_pasados_no_frenan_un_color(ruta, repo):
    _turno(repo, 1, "7", dias=-1)
    assert _alta(ruta, repo, color="7").color_id == "7"


# --- Baja ------------------------------------------------------------------------------------


def test_borrar_empleada_no_borra_turnos_y_los_manda_a_verificacion(ruta, repo):
    pasado = _turno(repo, 2, NATI, dias=-1)
    futuros = [_turno(repo, 2, NATI), _turno(repo, 2, NATI, dias=3)]
    _turno(repo, 1, LARA)
    afectados = borrar_empleada(ruta, repo, 2, AHORA)
    assert [g.turno.id for g in afectados] == [g.turno.id for g in futuros]
    assert [e.nombre for e in cargar_config(ruta).empleadas] == ["Lara"]
    pendientes = repo.verificaciones(motivo=MotivoVerificacion.EMPLEADA_DE_BAJA)
    assert sorted(v.turno_ids[0] for v in pendientes) == [g.turno.id for g in futuros]
    assert all(v.estado == EstadoVerificacion.PENDIENTE for v in pendientes)
    assert repo.obtener_turno(pasado.turno.id).turno.empleada_id == 2  # nada se borró
    # Sigue en la base con el color liberado, porque sus turnos viejos la nombran.
    fila = repo.conexion.execute("SELECT nombre, color_id FROM empleadas WHERE id = 2").fetchone()
    assert tuple(fila) == ("Nati", "~baja-2")
    with pytest.raises(KeyError):
        borrar_empleada(ruta, repo, 2, AHORA)


def test_el_color_de_una_borrada_con_turnos_futuros_queda_reservado(ruta, repo):
    _turno(repo, 2, NATI)
    borrar_empleada(ruta, repo, 2, AHORA)
    assert "1 turno de Nati" in _errores(ruta, repo, color=NATI)["color"]


def test_no_se_puede_borrar_a_la_ultima(ruta, repo):
    borrar_empleada(ruta, repo, 2, AHORA)
    with pytest.raises(BajaNoPermitidaError):
        borrar_empleada(ruta, repo, 1, AHORA)
    assert [e.nombre for e in cargar_config(ruta).empleadas] == ["Lara"]


# --- Colores de Google -------------------------------------------------------------------------


class ClienteDeColores:
    def __init__(self, etiquetas=()):
        self.etiquetas = list(etiquetas)

    def obtener_etiquetas_color(self):
        return self.etiquetas

    def obtener_paleta_colores(self):
        return {"1": ColorGoogle("1", "#a4bdfc", "#1d1d1d"), "11": ColorGoogle("11", "#dc2127", "#1d1d1d")}


def test_colores_de_google_usa_las_etiquetas_del_calendario():
    etiquetas = [EtiquetaColor("6e39f010-aaaa", "#7986cb", "Lavanda"), EtiquetaColor("b2", "#33b679")]
    assert colores_de_google(ClienteDeColores(etiquetas)) == [
        OpcionColor("6e39f010-aaaa", "#7986cb", "Lavanda"), OpcionColor("b2", "#33b679", None)]
    # Sin etiquetas, la paleta clásica con los nombres que muestra Google.
    assert colores_de_google(ClienteDeColores()) == [
        OpcionColor("1", "#a4bdfc", "Lavanda"), OpcionColor("11", "#dc2127", "Tomate")]


def test_colores_con_copia_local_para_cuando_no_hay_conexion(repo):
    def sin_conexion():
        raise OSError("sin internet")

    assert colores_disponibles(repo, sin_conexion, AHORA) == ([], False)
    leidos = [OpcionColor("1", "#a4bdfc", "Lavanda")]
    assert colores_disponibles(repo, lambda: leidos, AHORA) == (leidos, True)
    # Recién leídos: no se vuelve a pedir a Google.
    assert colores_disponibles(repo, sin_conexion, AHORA + timedelta(hours=1)) == (leidos, True)
    # Más tarde se intenta releer; si no hay conexión, sirve la copia.
    assert colores_disponibles(repo, sin_conexion, AHORA + timedelta(hours=7)) == (leidos, False)


def test_copia_de_colores_rota_no_rompe(repo):
    repo.guardar_estado("colores_google", "{no es json")
    guardar_colores(repo, [], AHORA)
    assert colores_disponibles(repo, None, AHORA) == ([], True)


# --- Config: colores anteriores ----------------------------------------------------------------


def test_config_lee_y_guarda_los_colores_anteriores():
    datos = json.loads(json.dumps(CONFIG))
    datos["empleadas"][0]["colores_anteriores"] = ["9", "9", NATI, LARA, "11"]
    config = cargar_config_desde_dict(datos)
    # Se descartan los repetidos, el color propio y el color actual de otra empleada.
    assert config.empleadas[0].colores_anteriores == ("9", "11")
    assert config_a_dict(config)["empleadas"][0]["colores_anteriores"] == ["9", "11"]
    assert "colores_anteriores" not in config_a_dict(config)["empleadas"][1]


def test_el_color_actual_gana_sobre_el_anterior_de_otra():
    datos = json.loads(json.dumps(CONFIG))
    datos["empleadas"][0]["colores_anteriores"] = ["9"]
    datos["empleadas"][1]["color_id"] = "9"
    datos["empleadas"][1]["colores_anteriores"] = []
    config = cargar_config_desde_dict(datos)
    assert config.empleadas[0].colores_anteriores == ()
    assert _buscar_empleada_por_color("9", config.empleadas).nombre == "Nati"


def test_guardar_conserva_lo_agregado_a_mano_en_config(ruta, repo):
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    datos = {"notas": "config del local", **datos}
    datos["empleadas"][0]["apodo"] = "Lari"
    datos["empleadas"][0]["colores_anteriores"] = ["9"]
    ruta.write_text(json.dumps(datos), encoding="utf-8")
    guardar_empleada(ruta, repo, empleada_id=1, nombre="Lara", color="9", bloque="90",
                     horarios={2: [("15:00", "19:30")]}, ahora=AHORA)
    guardado = json.loads(ruta.read_text(encoding="utf-8"))
    assert list(guardado)[0] == "notas" and guardado["notas"] == "config del local"
    lara = guardado["empleadas"][0]
    assert lara["apodo"] == "Lari" and lara["color_id"] == "9" and lara["colores_anteriores"] == [LARA]
    # Si se queda sin colores anteriores, la clave se va (no vuelve la vieja).
    guardar_empleada(ruta, repo, empleada_id=2, nombre="Nati", color=LARA, bloque="60",
                     horarios={2: [("14:00", "19:00")]}, ahora=AHORA)
    lara = json.loads(ruta.read_text(encoding="utf-8"))["empleadas"][0]
    assert "colores_anteriores" not in lara and lara["apodo"] == "Lari"


def test_cambiar_el_nombre_guarda_el_anterior(ruta, repo):
    guardar_empleada(ruta, repo, empleada_id=2, nombre="Juli", color=NATI, bloque="60",
                     horarios={2: [("14:00", "19:00")]}, ahora=AHORA)
    juli = cargar_config(ruta).empleadas[1]
    assert (juli.nombre, juli.nombres_anteriores) == ("Juli", ("Nati",))
    assert json.loads(ruta.read_text(encoding="utf-8"))["empleadas"][1]["nombres_anteriores"] == ["Nati"]
    # Cambiar solo mayúsculas o tildes no cuenta como otro nombre.
    guardar_empleada(ruta, repo, empleada_id=2, nombre="JULI", color=NATI, bloque="60",
                     horarios={2: [("14:00", "19:00")]}, ahora=AHORA)
    assert cargar_config(ruta).empleadas[1].nombres_anteriores == ("Nati",)
    # Si otra pasa a llamarse como el nombre de antes, ese nombre deja de ser de la primera.
    _alta(ruta, repo, nombre="Nati")
    assert cargar_config(ruta).empleadas[1].nombres_anteriores == ()


def test_config_limpia_los_nombres_anteriores():
    datos = json.loads(json.dumps(CONFIG))
    datos["empleadas"][0]["nombres_anteriores"] = ["EmpleadaUno", "Nati", "empleadauno"]
    config = cargar_config_desde_dict(datos)
    assert config.empleadas[0].nombres_anteriores == ("EmpleadaUno",)  # 'Nati' es el nombre de otra
    assert config_a_dict(config)["empleadas"][0]["nombres_anteriores"] == ["EmpleadaUno"]
    with pytest.raises(Exception, match="nombres_anteriores"):
        datos["empleadas"][0]["nombres_anteriores"] = "EmpleadaUno"
        cargar_config_desde_dict(datos)


def test_etiquetas_sin_nombre_muestran_el_nombre_del_color():
    from turnos.empleadas import nombre_de_color
    assert nombre_de_color(OpcionColor("14d29b07", "#8E24AA")) == "Uva"
    assert nombre_de_color(OpcionColor("x", "#123456")) is None
    assert nombre_de_color(OpcionColor("y", "#8e24aa", "Juli")) == "Juli"  # el nombre que le pusieron gana


def test_colores_de_sus_turnos_mira_solo_el_nombre_del_final(ruta, repo):
    from turnos.empleadas import colores_de_sus_turnos
    _turno(repo, 2, "cacao", titulo="Julieta Martínez - Juli")
    _turno(repo, 2, "cacao", dias=2, titulo="Ana Ruiz - juli")
    _turno(repo, 2, "uva", dias=3, titulo="Julieta Martínez")  # sin guion: no dice de quién es
    _turno(repo, 1, "pistacho", dias=4, titulo="Juli Gómez - Lara")  # Juli es la clienta
    juli = guardar_empleada(ruta, repo, empleada_id=2, nombre="Juli", color=NATI, bloque="60",
                            horarios={2: [("14:00", "19:00")]}, ahora=AHORA)
    assert colores_de_sus_turnos(repo, juli) == [("cacao", 2)]
    _turno(repo, 2, "verde", dias=5, titulo="Sofía Paz - Nati")  # su nombre de antes también cuenta
    assert colores_de_sus_turnos(repo, cargar_config(ruta).empleadas[1]) == [("cacao", 2), ("verde", 1)]


# --- Pasaje de los turnos sin color (sin_color_de): un cambio de nombre o una baja no rompen la config ----------


def _con_sin_color(ruta, nombre="Lara"):
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    datos.update({"sin_color_de": nombre, "sin_color_hasta": "2027-02-01"})
    ruta.write_text(json.dumps(datos), encoding="utf-8")


def test_si_le_cambian_el_nombre_a_la_del_pasaje_sigue_siendo_ella(ruta, repo):
    _con_sin_color(ruta, "LÁRA")  # sin importar tildes ni mayúsculas
    guardar_empleada(ruta, repo, empleada_id=1, nombre="Larita", color=LARA, bloque="90",
                     horarios={2: [("15:00", "19:30")]}, ahora=AHORA)
    config = cargar_config(ruta)
    assert config.sin_color_de == "Larita" and _color_sin_asignar_de(config)[0] == LARA


def test_si_se_borra_la_del_pasaje_el_pasaje_se_saca_y_la_baja_anda(ruta, repo):
    _con_sin_color(ruta)
    borrar_empleada(ruta, repo, 1, AHORA)
    config = cargar_config(ruta)
    assert (config.sin_color_de, config.sin_color_hasta) == ("", None)
    assert "sin_color_de" not in json.loads(ruta.read_text(encoding="utf-8"))


def test_borrar_a_otra_no_toca_el_pasaje(ruta, repo):
    _con_sin_color(ruta)
    borrar_empleada(ruta, repo, 2, AHORA)
    assert cargar_config(ruta).sin_color_de == "Lara"
