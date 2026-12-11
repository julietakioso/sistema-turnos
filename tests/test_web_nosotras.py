"""Pestaña Nosotras: agregar, editar y borrar empleadas desde la pantalla."""

from __future__ import annotations

import json
import re
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from turnos.base_datos import conectar
from turnos.config import cargar_config
from turnos.empleadas import OpcionColor
from turnos.modelos import MotivoVerificacion, Turno
from turnos.proceso_sync import CLAVE_PEDIDO
from turnos.repositorio import ORIGEN_CALENDAR, Repositorio
from turnos.web import crear_app

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
CONTRASENA = "clave-del-local"
COLORES = [OpcionColor(str(i), f"#{i:02d}{i:02d}{i:02d}", nombre)
           for i, nombre in enumerate(["Lavanda", "Salvia", "Uva", "Flamenco", "Banana", "Mandarina",
                                       "Pavo real", "Grafito", "Arándano"], start=1)]
CONFIG = {
    "zona_horaria": "America/Argentina/Buenos_Aires",
    "fecha_implementacion": "2026-01-01",
    "modo_solo_lectura": False,
    "password_local": CONTRASENA,
    "empleadas": [
        {"id": 1, "nombre": "Lara", "color_id": "4", "bloque_habitual_min": 90,
         "horarios_por_dia": {"miercoles": {"inicio": "15:00", "fin": "19:30"}}},
        {"id": 2, "nombre": "Nati", "color_id": "2", "bloque_habitual_min": 60,
         "horarios_por_dia": {"lunes": [{"inicio": "09:00", "fin": "13:00"}, {"inicio": "15:00", "fin": "19:00"}]}},
    ],
}


class Lector:
    """Colores de Google de mentira; ``falla`` simula estar sin conexión."""

    def __init__(self) -> None:
        self.falla = False
        self.llamadas = 0

    def __call__(self) -> list[OpcionColor]:
        self.llamadas += 1
        if self.falla:
            raise OSError("sin internet")
        return COLORES


@pytest.fixture
def ruta_config(tmp_path):
    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps(CONFIG), encoding="utf-8")
    return ruta


@pytest.fixture
def lector():
    return Lector()


@pytest.fixture
def app(tmp_path, ruta_config, lector):
    aplicacion = crear_app(cargar_config(ruta_config), tmp_path / "turnos.db", clave_secreta="pruebas",
                           ruta_config=ruta_config, leer_colores=lector)
    aplicacion.config["TESTING"] = True
    return aplicacion


@pytest.fixture
def navegador(app):
    cliente = app.test_client()
    cliente.get("/ingresar")
    respuesta = cliente.post("/ingresar", data={"password": CONTRASENA, "csrf": _csrf(cliente)})
    assert respuesta.status_code == 302
    return cliente


def _csrf(navegador) -> str:
    with navegador.session_transaction() as sesion:
        return sesion["csrf"]


def _texto(respuesta) -> str:
    return respuesta.get_data(as_text=True)


def _formulario(navegador, url="/nosotras/nueva", *, dias=None, **campos):
    datos = {"nombre": "Vero", "color": "7", "bloque": "60", **campos, "csrf": _csrf(navegador)}
    for dia, franjas in (dias if dias is not None else {0: [("09:00", "13:00"), ("15:00", "19:00")]}).items():
        datos[f"dia_{dia}"] = "1"
        datos[f"desde_{dia}"] = [desde for desde, _ in franjas]
        datos[f"hasta_{dia}"] = [hasta for _, hasta in franjas]
    return navegador.post(url, data=datos)


def _repo(tmp_path) -> Repositorio:
    return Repositorio(conectar(tmp_path / "turnos.db"), TZ)


# --- Lista ---------------------------------------------------------------------------------


def test_lista_de_empleadas_con_color_y_horarios(navegador):
    texto = _texto(navegador.get("/nosotras"))
    assert '<a href="/nosotras" class="pestana activa"' in texto
    assert "Lara" in texto and "Turnos de 1h30" in texto and "Mié</dt><dd>15:00–19:30" in texto
    assert "Lun</dt><dd>9:00–13:00 y 15:00–19:00" in texto  # horario cortado
    assert 'style="background-color: #040404"' in texto  # el color de Lara, leído de Google
    assert '<meta name="darkreader-lock">' in texto  # los modos oscuros no le cambian los colores


def test_sin_config_no_hay_pestana_nosotras(tmp_path, ruta_config):
    app = crear_app(cargar_config(ruta_config), tmp_path / "otra.db", clave_secreta="pruebas")
    cliente = app.test_client()
    cliente.get("/ingresar")
    cliente.post("/ingresar", data={"password": CONTRASENA, "csrf": _csrf(cliente)})
    assert cliente.get("/nosotras").status_code == 404
    assert '<span class="pestana deshabilitada" title="Próximamente">Nosotras</span>' in _texto(cliente.get("/clientas"))


def test_sin_ingresar_no_se_ve(app):
    respuesta = app.test_client().get("/nosotras")
    assert respuesta.status_code == 302 and "/ingresar" in respuesta.headers["Location"]


# --- Alta --------------------------------------------------------------------------------


def test_formulario_nuevo_marca_los_colores_de_otras(navegador):
    texto = _texto(navegador.get("/nosotras/nueva"))
    assert re.search(r'value="4"\s+disabled', texto) and "de Lara" in texto
    assert re.search(r'value="7">', texto) and "Pavo real" in texto
    assert 'value="60" checked' in texto


def test_agregar_empleada(navegador, ruta_config, tmp_path):
    respuesta = _formulario(navegador)
    assert respuesta.status_code == 302
    assert respuesta.headers["Location"].endswith("/nosotras?resaltar=3#empleada-3")
    vero = cargar_config(ruta_config).empleadas[2]
    assert (vero.id, vero.nombre, vero.color_id, vero.bloque_habitual_min) == (3, "Vero", "7", 60)
    assert [(f.inicio, f.fin) for f in vero.horarios_por_dia[0]] == [(time(9), time(13)), (time(15), time(19))]
    assert "Se agregó a Vero." in _texto(navegador.get("/nosotras"))
    assert _repo(tmp_path).leer_estado(CLAVE_PEDIDO)  # pide sincronizar enseguida


def test_en_solo_lectura_avisa_que_los_libre_no_cambian(navegador, ruta_config):
    ruta_config.write_text(json.dumps({**CONFIG, "modo_solo_lectura": True}), encoding="utf-8")
    _formulario(navegador)
    assert "modo solo lectura" in _texto(navegador.get("/nosotras"))


def test_errores_quedan_marcados_y_se_conserva_lo_escrito(navegador, ruta_config):
    respuesta = _formulario(navegador, nombre="lara", dias={2: [("10:00", "09:00")], 4: [("", "")]})
    texto = _texto(respuesta)
    assert respuesta.status_code == 422
    assert "Ya hay una empleada que se llama Lara" in texto
    assert "termina antes de empezar" in texto and "Cargá el horario de este día" in texto
    assert 'value="lara"' in texto and 'value="10:00"' in texto and 'name="dia_2" value="1" checked' in texto
    assert len(cargar_config(ruta_config).empleadas) == 2


def test_sin_token_no_se_guarda(navegador, ruta_config):
    respuesta = navegador.post("/nosotras/nueva", data={"nombre": "Vero", "color": "7", "bloque": "60"})
    assert respuesta.status_code == 400 and len(cargar_config(ruta_config).empleadas) == 2


# --- Edición -----------------------------------------------------------------------------


def test_editar_trae_los_datos_y_guarda_el_cambio_de_color(navegador, ruta_config):
    texto = _texto(navegador.get("/nosotras/1/editar"))
    assert 'value="Lara"' in texto and 'value="4" checked' in texto and 'value="90" checked' in texto
    assert 'name="dia_2" value="1" checked' in texto and 'value="15:00"' in texto and 'value="19:30"' in texto
    respuesta = _formulario(navegador, "/nosotras/1/editar", nombre="Lara", color="9", bloque="90",
                            dias={2: [("15:00", "19:30")], 5: [("09:00", "13:00")]})
    assert respuesta.status_code == 302
    lara = cargar_config(ruta_config).empleadas[0]
    assert (lara.id, lara.color_id, lara.colores_anteriores) == (1, "9", ("4",))
    assert sorted(lara.horarios_por_dia) == [2, 5]


def test_cambiar_el_nombre_avisa_que_se_pasa_en_los_titulos(navegador, ruta_config):
    _formulario(navegador, "/nosotras/1/editar", nombre="Larisa", color="4", bloque="90", dias={2: [("15:00", "19:30")]})
    texto = _texto(navegador.get("/nosotras"))
    assert "Se guardaron los cambios de Larisa." in texto and "cambia «Lara» por «Larisa»" in texto
    assert cargar_config(ruta_config).empleadas[0].nombres_anteriores == ("Lara",)


def test_avisa_si_siguen_las_empleadas_de_ejemplo(navegador, ruta_config):
    datos = json.loads(ruta_config.read_text(encoding="utf-8"))
    datos["empleadas"][1]["nombre"] = "EmpleadaDos"
    ruta_config.write_text(json.dumps(datos), encoding="utf-8")
    assert "Todavía están las empleadas de ejemplo (EmpleadaDos)" in _texto(navegador.get("/nosotras"))
    _formulario(navegador, "/nosotras/2/editar", nombre="Juli", color="2", bloque="60", dias={0: [("09:00", "13:00")]})
    texto = _texto(navegador.get("/nosotras"))
    assert "empleadas de ejemplo" not in texto and "cambia «EmpleadaDos» por «Juli»" in texto


def test_empleada_inexistente(navegador):
    assert navegador.get("/nosotras/9/editar").status_code == 404
    assert navegador.get("/nosotras/9/borrar").status_code == 404


def test_sin_conexion_con_google_usa_la_copia_o_avisa(navegador, lector):
    lector.falla = True
    texto = _texto(navegador.get("/nosotras/1/editar"))
    assert "No se pudieron leer los colores" in texto
    assert re.search(r'value="4" checked', texto) and "Color actual" in texto  # se puede guardar igual
    lector.falla = False
    assert "No se pudieron leer" not in _texto(navegador.get("/nosotras/nueva"))
    lector.falla = True
    assert lector.llamadas == 2 and "No se pudieron leer" not in _texto(navegador.get("/nosotras/nueva"))
    assert lector.llamadas == 2  # recién leídos: no se vuelven a pedir


# --- Baja --------------------------------------------------------------------------------


def _turno_de_nati(tmp_path, dias=2) -> int:
    repo = _repo(tmp_path)
    repo.sincronizar_empleadas(cargar_config(tmp_path / "config.json").empleadas)
    inicio = datetime.combine(datetime.now(TZ).date() + timedelta(days=dias), time(10), tzinfo=TZ)
    g = repo.insertar_turno(Turno(inicio, inicio + timedelta(hours=1), empleada_id=2, evento_google_id=f"ev{dias}"),
                            "Ana Ruiz - Nati", "2", ORIGEN_CALENDAR)
    repo.commit()
    return g.turno.id


def test_borrar_pide_confirmacion_y_no_borra_sus_turnos(navegador, ruta_config, tmp_path):
    turno_id = _turno_de_nati(tmp_path)
    texto = _texto(navegador.get("/nosotras/2/borrar"))
    assert "¿Borrar a Nati?" in texto and "Ningún turno se borra" in texto and "Ana Ruiz - Nati" in texto
    respuesta = navegador.post("/nosotras/2/borrar", data={"csrf": _csrf(navegador)})
    assert respuesta.status_code == 302
    assert [e.nombre for e in cargar_config(ruta_config).empleadas] == ["Lara"]
    assert "Su turno desde hoy no se borró" in _texto(navegador.get("/nosotras"))
    repo = _repo(tmp_path)
    assert repo.obtener_turno(turno_id).turno.empleada_id == 2
    [pendiente] = repo.verificaciones(motivo=MotivoVerificacion.EMPLEADA_DE_BAJA)
    assert list(pendiente.turno_ids) == [turno_id]


def test_no_se_puede_borrar_a_la_ultima(navegador, ruta_config):
    navegador.post("/nosotras/2/borrar", data={"csrf": _csrf(navegador)})
    texto = _texto(navegador.get("/nosotras/1/borrar"))
    assert "Tiene que quedar al menos una empleada" in texto and "Sí, borrar" not in texto
    navegador.post("/nosotras/1/borrar", data={"csrf": _csrf(navegador)})
    assert "Tiene que quedar al menos una empleada" in _texto(navegador.get("/nosotras"))
    assert [e.nombre for e in cargar_config(ruta_config).empleadas] == ["Lara"]


def test_el_color_de_la_borrada_con_turnos_queda_reservado(navegador, tmp_path):
    _turno_de_nati(tmp_path)
    navegador.post("/nosotras/2/borrar", data={"csrf": _csrf(navegador)})
    texto = _texto(navegador.get("/nosotras/nueva"))
    assert re.search(r'value="2"\s+disabled', texto) and "turnos de Nati" in texto
    respuesta = _formulario(navegador, color="2")
    assert respuesta.status_code == 422 and "1 turno de Nati" in _texto(respuesta)



def test_muestra_el_color_que_usan_sus_turnos_del_calendar(navegador, tmp_path):
    repo = _repo(tmp_path)
    repo.sincronizar_empleadas(cargar_config(tmp_path / "config.json").empleadas)
    inicio = datetime.combine(datetime.now(TZ).date() + timedelta(days=2), time(10), tzinfo=TZ)
    repo.insertar_turno(Turno(inicio, inicio + timedelta(hours=1), empleada_id=2, evento_google_id="e1"),
                        "Julieta Martínez - nati", "6", ORIGEN_CALENDAR)
    repo.commit()
    texto = _texto(navegador.get("/nosotras"))
    assert "Sus turnos del Calendar tienen el color Mandarina" in texto
    texto = _texto(navegador.get("/nosotras/2/editar"))
    assert "tienen el color <strong>Mandarina</strong>, no el elegido" in texto and "sus turnos</span>" in texto
    _formulario(navegador, "/nosotras/2/editar", nombre="Nati", color="6", bloque="60", dias={0: [("09:00", "13:00")]})
    assert "Es el color de sus turnos del Calendar" in _texto(navegador.get("/nosotras/2/editar"))
    assert "revisá su color" not in _texto(navegador.get("/nosotras"))


# --- Horario del local y feriados -----------------------------------------------------------


def _horario(navegador, **por_dia):
    """Lunes a sábado de 9 a 19:30 con último turno 18:30, domingo no abre; ``por_dia`` cambia algún día."""
    datos = {"csrf": _csrf(navegador)}
    for i in range(7):
        abre, cierra, ultimo = por_dia.get(f"d{i}", ("9:00", "19:30", "18:30"))
        if i == 6 and f"d{i}" not in por_dia:
            datos[f"no_abre_{i}"] = "1"
            continue
        datos.update({f"abre_{i}": abre, f"cierra_{i}": cierra, f"ultimo_{i}": ultimo})
    return navegador.post("/nosotras/horario", data=datos)


def test_horario_del_local_se_propone_y_se_guarda(navegador, ruta_config, tmp_path):
    # Está en Avanzados; en Empleadas se avisa que falta guardarlo.
    assert "Todavía no está guardado el horario del local" in _texto(navegador.get("/nosotras"))
    texto = _texto(navegador.get("/nosotras/avanzados"))
    assert "Horario del local" in texto and "Todavía no está guardado" in texto
    # Propuesto según los horarios de cada una: el lunes Nati de 9 a 19, el miércoles Lara de 15 a 19:30.
    assert 'name="abre_0" value="9:00"' in texto and 'name="cierra_0" value="19:00"' in texto
    assert 'name="ultimo_0" value="18:00"' in texto and 'name="ultimo_2" value="18:30"' in texto
    assert 'name="no_abre_1" value="1" checked' in texto  # el martes no atiende nadie

    respuesta = _horario(navegador, d5=("9:00", "14:00", "13:00"))
    assert respuesta.status_code == 302 and respuesta.headers["Location"].endswith("/nosotras/avanzados#horario-local")
    cfg = cargar_config(ruta_config)
    assert cfg.horario_local[5].cierra == time(14) and cfg.horario_local[6] is None
    assert _repo(tmp_path).leer_estado(CLAVE_PEDIDO)  # los LIBRE se acomodan enseguida
    texto = _texto(navegador.get("/nosotras/avanzados"))
    assert "quedó guardado el horario del local" in texto and "Todavía no está guardado" not in texto
    assert "Todavía no está guardado" not in _texto(navegador.get("/nosotras"))

    respuesta = _horario(navegador, d0=("19:00", "18:00", "18:30"))
    texto = _texto(respuesta)
    assert respuesta.status_code == 422 and "Lunes: El local tiene que cerrar después de abrir." in texto
    assert 'name="abre_0" value="19:00"' in texto  # vuelve con lo escrito
    assert cargar_config(ruta_config).horario_local[0].abre == time(9)


class CorreoFalso:
    """Gmail de mentira: guarda lo que se manda; ``falla`` simula que no sale."""

    def __init__(self) -> None:
        self.mandados: list[tuple[str, str, str]] = []
        self.falla: Exception | None = None

    def enviar(self, para: str, asunto: str, cuerpo: str) -> None:
        if self.falla is not None:
            raise self.falla
        self.mandados.append((para, asunto, cuerpo))

    def mi_mail(self) -> str:
        return "juli@gmail.com"


@pytest.fixture
def correo():
    return CorreoFalso()


@pytest.fixture
def navegador_google(tmp_path, ruta_config, lector, servicio_falso, correo):
    from turnos.calendario_google import ClienteCalendar
    cliente_cal = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False)
    aplicacion = crear_app(cargar_config(ruta_config), tmp_path / "turnos.db", clave_secreta="pruebas",
                           ruta_config=ruta_config, leer_colores=lector, fabrica_cliente=lambda: cliente_cal,
                           fabrica_correo=lambda: correo)
    aplicacion.config["TESTING"] = True
    cliente = aplicacion.test_client()
    cliente.get("/ingresar")
    cliente.post("/ingresar", data={"password": CONTRASENA, "csrf": _csrf(cliente)})
    return cliente


def test_feriados_y_dias_sin_trabajar(navegador_google, ruta_config, servicio_falso, tmp_path):
    navegador = navegador_google
    hoy = datetime.now(TZ).date()
    dia = hoy + timedelta(days=10)
    repo = _repo(tmp_path)
    repo.sincronizar_empleadas(cargar_config(ruta_config).empleadas)
    inicio = datetime.combine(dia, time(16), tzinfo=TZ)
    repo.insertar_turno(Turno(inicio, inicio + timedelta(hours=1), empleada_id=1, evento_google_id="t1"),
                        "Ana Ruiz - Lara", "4", ORIGEN_CALENDAR)
    repo.commit()
    respuesta = navegador.post("/nosotras/cerrados", data={
        "desde": dia.isoformat(), "hasta": "", "motivo": "navidad", "tipo": "feriado", "csrf": _csrf(navegador)})
    assert respuesta.status_code == 302
    [evento] = servicio_falso.eventos_activos()
    assert evento["summary"] == "FERIADO - Navidad" and evento["start"] == {"date": dia.isoformat()}
    assert evento["reminders"] == {"useDefault": False, "overrides": []}
    [d] = cargar_config(ruta_config).dias_cerrados
    assert (d.desde, d.hasta, d.motivo, d.evento_google_id) == (dia, dia, "Navidad", evento["id"])
    texto = _texto(navegador.get("/nosotras/avanzados"))
    assert "el local no trabaja" in texto and "ya hay 1 turno" in texto and "· Navidad" in texto

    respuesta = navegador.post("/nosotras/cerrados", data={
        "desde": (dia - timedelta(days=1)).isoformat(), "hasta": (dia + timedelta(days=2)).isoformat(),
        "motivo": "Vacaciones", "tipo": "cerrado", "csrf": _csrf(navegador)})
    assert respuesta.status_code == 422 and "Ya está cargado" in _texto(respuesta)
    respuesta = navegador.post("/nosotras/cerrados", data={
        "desde": (hoy - timedelta(days=3)).isoformat(), "hasta": "", "motivo": "", "tipo": "cerrado",
        "csrf": _csrf(navegador)})
    assert "Esos días ya pasaron." in _texto(respuesta)

    respuesta = navegador.post(f"/nosotras/cerrados/{d.id}/quitar", data={"csrf": _csrf(navegador)})
    assert respuesta.status_code == 302 and servicio_falso.eventos_activos() == []
    assert cargar_config(ruta_config).dias_cerrados == ()
    assert "Esos días vuelven a tener turnos." in _texto(navegador.get("/nosotras/avanzados"))


def test_quitar_un_cierre_que_ya_empezo_deja_lo_que_paso(navegador_google, ruta_config, servicio_falso):
    # Vacaciones de hace dos días hasta dentro de tres: se vuelve a trabajar desde hoy, pero los días que
    # ya pasaron quedan en el Calendar como estaban (lo que pasó no se borra).
    from dataclasses import replace

    from turnos.config import guardar_config
    from turnos.modelos import DiaCerrado
    navegador = navegador_google
    hoy = datetime.now(TZ).date()
    desde, hasta = hoy - timedelta(days=2), hoy + timedelta(days=3)
    evento = servicio_falso.agregar_evento(summary="CERRADO - Vacaciones", start={"date": desde.isoformat()},
                                           end={"date": (hasta + timedelta(days=1)).isoformat()})
    cfg = cargar_config(ruta_config)
    guardar_config(replace(cfg, dias_cerrados=(DiaCerrado(id="vacaciones", desde=desde, hasta=hasta, motivo="Vacaciones",
                                                          feriado=False, evento_google_id=evento["id"]),)), ruta_config)
    assert "Quitar desde hoy" in _texto(navegador.get("/nosotras/avanzados"))

    respuesta = navegador.post("/nosotras/cerrados/vacaciones/quitar", data={"csrf": _csrf(navegador)})
    assert respuesta.status_code == 302 and servicio_falso.llamadas_de("events.delete") == []
    acortado = servicio_falso.eventos[evento["id"]]
    assert acortado["status"] == "confirmed"
    assert (acortado["start"], acortado["end"]) == ({"date": desde.isoformat()}, {"date": hoy.isoformat()})
    [d] = cargar_config(ruta_config).dias_cerrados
    assert (d.desde, d.hasta) == (desde, hoy - timedelta(days=1))
    texto = _texto(navegador.get("/nosotras/avanzados"))
    assert "desde hoy el local vuelve a trabajar (Vacaciones)" in texto and "queda en el Calendar como estaba" in texto
    assert "Quitar desde hoy" not in texto  # ya no figura: lo que queda es pasado


# --- Empleadas y Avanzados; cambiar el horario por fecha ------------------------------------------


def _miercoles(semanas: int = 1):  # noqa: ANN202
    """El miércoles (Lara trabaja de 15 a 19:30) de dentro de ``semanas`` semanas."""
    hoy = datetime.now(TZ).date()
    return hoy + timedelta(days=(2 - hoy.weekday()) % 7 + 7 * semanas)


def _dia_corto(d) -> str:  # noqa: ANN001
    return f"{('lun', 'mar', 'mié', 'jue', 'vie', 'sáb', 'dom')[d.weekday()]} {d.day}/{d.month}"


def test_nosotras_tiene_empleadas_y_avanzados(navegador):
    texto = _texto(navegador.get("/nosotras"))
    assert 'href="/nosotras/avanzados"' in texto and 'aria-current="page">Empleadas' in texto
    assert 'href="/nosotras/1/horario">Cambiar horario' in texto and "form-horario-local" not in texto
    texto = _texto(navegador.get("/nosotras/avanzados"))
    assert 'aria-current="page">Avanzados' in texto
    for seccion in ("Días y horas sin trabajar", "Horario del local", "¿Quién no está?", "¿Cuánto tiempo?", "¿Cuándo?"):
        assert seccion in texto
    assert all(f'name="quien" value="{v}"' in texto for v in ("local", "1", "2"))


def test_otro_horario_un_dia_para_varias(navegador, ruta_config):
    dia = _miercoles()
    texto = _texto(navegador.get("/nosotras/1/horario"))
    assert "Cambiar el horario de Lara" in texto and "Su horario ahora" in texto and "15:00–19:30" in texto
    assert 'name="tambien" value="2"' in texto  # «También para» Nati
    respuesta = navegador.post("/nosotras/1/horario", data={
        "modo": "dia", "fecha": dia.isoformat(), "ese_dia": "trabaja", "franja_desde": ["15", ""],
        "franja_hasta": ["18", ""], "motivo": "acto escolar", "tambien": ["2"], "csrf": _csrf(navegador)})
    assert respuesta.status_code == 302 and respuesta.headers["Location"].endswith("/nosotras?resaltar=1#empleada-1")
    lara, nati = cargar_config(ruta_config).empleadas
    assert lara.dia_especial(dia).franjas == nati.dia_especial(dia).franjas == lara.franjas_del_dia(dia)
    assert lara.franjas_del_dia(dia)[0].fin == time(18) and lara.dia_especial(dia).motivo == "Acto escolar"
    texto = _texto(navegador.get("/nosotras"))
    assert f"Listo: el {_dia_corto(dia)} Lara y Nati trabajan de 15:00 a 18:00." in texto
    assert "Lo que viene" in texto and "15:00–18:00</span> · Acto escolar" in texto
    editar = f"/nosotras/1/horario?dia={dia.isoformat()}"
    assert f'href="{editar}"' in texto
    texto = _texto(navegador.get(editar))
    assert 'name="franja_hasta" value="18:00"' in texto and f'name="original_dia" value="{dia.isoformat()}"' in texto
    assert '<span class="horario">15:00–18:00</span>' in _texto(navegador.get(f"/agenda?fecha={dia.isoformat()}"))

    respuesta = navegador.post(f"/nosotras/1/horario/dia/{dia.isoformat()}/quitar", data={"csrf": _csrf(navegador)})
    assert respuesta.status_code == 302 and cargar_config(ruta_config).empleadas[0].dias_especiales == ()
    assert "Lara vuelve a su horario de siempre" in _texto(navegador.get("/nosotras"))

    respuesta = navegador.post("/nosotras/1/horario", data={
        "modo": "dia", "fecha": "", "ese_dia": "trabaja", "franja_desde": "9", "franja_hasta": "12",
        "motivo": "algo", "csrf": _csrf(navegador)})
    texto = _texto(respuesta)
    assert respuesta.status_code == 422 and "Elegí el día." in texto and 'value="algo"' in texto
    assert 'name="franja_desde" value="9"' in texto


def test_horario_nuevo_desde_una_fecha(navegador, ruta_config, tmp_path):
    desde = _miercoles() - timedelta(days=2)  # un lunes
    repo = _repo(tmp_path)
    repo.sincronizar_empleadas(cargar_config(ruta_config).empleadas)
    inicio = datetime.combine(_miercoles(2), time(16), tzinfo=TZ)  # en su horario de ahora
    repo.insertar_turno(Turno(inicio, inicio + timedelta(hours=1), empleada_id=1, evento_google_id="t-lara"),
                        "Ana Ruiz - Lara", "4", ORIGEN_CALENDAR)
    repo.commit()
    respuesta = navegador.post("/nosotras/1/horario", data={
        "modo": "desde", "desde": desde.isoformat(), "dia_3": "1", "desde_3": ["10"], "hasta_3": ["14"],
        "csrf": _csrf(navegador)})
    assert respuesta.status_code == 302
    lara = cargar_config(ruta_config).empleadas[0]
    assert [c.desde for c in lara.cambios_de_horario] == [desde] and lara.franjas_del_dia(_miercoles(2)) == ()
    texto = _texto(navegador.get("/nosotras"))
    assert (f"Listo: desde el {_dia_corto(desde)} Lara tiene el horario nuevo, hasta nuevo aviso. "
            "Hasta entonces sigue el de ahora.") in texto
    assert "hasta nuevo aviso</span>" in texto
    assert "Ojo: desde esa fecha hay un turno fuera de ese horario («Ana Ruiz - Lara»" in texto and "no se toca" in texto
    assert f"Desde el {_dia_corto(desde)}" in texto and "<dt>Jue</dt><dd>10:00–14:00</dd>" in texto
    texto = _texto(navegador.get(f"/nosotras/1/horario?desde={desde.isoformat()}"))
    assert 'name="modo" value="desde" checked' in texto and 'name="desde_3" value="10:00"' in texto
    # «Editar» trae el horario de ahora y avisa que lo que viene se cambia aparte.
    texto = _texto(navegador.get("/nosotras/1/editar"))
    assert 'name="desde_2" value="15:00"' in texto and f"desde el {_dia_corto(desde)}" in texto
    respuesta = navegador.post(f"/nosotras/1/horario/desde/{desde.isoformat()}/quitar", data={"csrf": _csrf(navegador)})
    assert respuesta.status_code == 302 and cargar_config(ruta_config).empleadas[0].cambios_de_horario == ()

    respuesta = navegador.post("/nosotras/1/horario", data={"modo": "desde", "desde": "", "csrf": _csrf(navegador)})
    texto = _texto(respuesta)
    assert respuesta.status_code == 422 and "Elegí desde qué día." in texto and "Marcá al menos un día" in texto


def test_no_trabaja_ese_dia_desde_su_tarjeta(navegador_google, ruta_config, servicio_falso):
    navegador = navegador_google
    dia = _miercoles()
    navegador.post("/nosotras/1/horario", data={"modo": "dia", "fecha": dia.isoformat(), "ese_dia": "trabaja",
                                                "franja_desde": "15", "franja_hasta": "18", "csrf": _csrf(navegador)})
    assert cargar_config(ruta_config).empleadas[0].dia_especial(dia) is not None
    respuesta = navegador.post("/nosotras/1/horario", data={
        "modo": "dia", "fecha": dia.isoformat(), "ese_dia": "no", "hasta": "", "motivo": "nati", "csrf": _csrf(navegador)})
    assert respuesta.status_code == 422 and "El motivo no puede ser el nombre de una empleada." in _texto(respuesta)
    # Ese día ya tenía otro horario: al cambiarlo por «No trabaja», el otro horario se saca.
    respuesta = navegador.post("/nosotras/1/horario", data={
        "modo": "dia", "fecha": dia.isoformat(), "ese_dia": "no", "hasta": "", "motivo": "médico",
        "original_dia": dia.isoformat(), "csrf": _csrf(navegador)})
    assert respuesta.status_code == 302 and cargar_config(ruta_config).empleadas[0].dias_especiales == ()
    [evento] = servicio_falso.eventos_activos()
    assert evento["summary"] == "NO DISPONIBLE - Médico - Lara" and evento["colorId"] == "4"
    assert evento["start"] == {"date": dia.isoformat()}
    [d] = cargar_config(ruta_config).dias_cerrados
    assert (d.empleada_id, d.desde, d.hasta, d.evento_google_id) == (1, dia, dia, evento["id"])
    texto = _texto(navegador.get("/nosotras"))
    assert f"Listo: Lara no trabaja el {_dia_corto(dia)}. En el Calendar aparece «NO DISPONIBLE - Médico - Lara»." in texto
    assert f"No trabaja el {_dia_corto(dia)}</b> · Médico" in texto
    assert '<span class="horario">No trabaja (Médico)</span>' in _texto(navegador.get(f"/agenda?fecha={dia.isoformat()}"))
    respuesta = navegador.post(f"/nosotras/cerrados/{d.id}/quitar?volver=empleadas", data={"csrf": _csrf(navegador)})
    assert respuesta.headers["Location"].endswith("/nosotras?resaltar=1#empleada-1")
    assert servicio_falso.eventos_activos() == [] and cargar_config(ruta_config).dias_cerrados == ()
    assert f"Listo: Lara vuelve a trabajar el {_dia_corto(dia)} (Médico)." in _texto(navegador.get("/nosotras"))


def test_dias_sin_trabajar_de_una_empleada_en_avanzados(navegador_google, ruta_config, servicio_falso, tmp_path):
    navegador = navegador_google
    dia = datetime.now(TZ).date() + timedelta(days=2)
    _turno_de_nati(tmp_path, dias=3)
    # Tenía otro horario cargado uno de esos días: con las vacaciones ya no corre.
    navegador.post("/nosotras/2/horario", data={"modo": "dia", "fecha": (dia + timedelta(days=1)).isoformat(),
                                                "ese_dia": "trabaja", "franja_desde": "9", "franja_hasta": "12",
                                                "csrf": _csrf(navegador)})
    assert cargar_config(ruta_config).empleadas[1].dias_especiales != ()
    respuesta = navegador.post("/nosotras/cerrados", data={
        "quien": "2", "desde": dia.isoformat(), "hasta": (dia + timedelta(days=2)).isoformat(), "motivo": "vacaciones",
        "tipo": "feriado", "csrf": _csrf(navegador)})
    assert respuesta.headers["Location"].endswith("/nosotras/avanzados")
    [evento] = servicio_falso.eventos_activos()
    assert evento["summary"] == "NO DISPONIBLE - Vacaciones - Nati" and evento["colorId"] == "2"
    [d] = cargar_config(ruta_config).dias_cerrados
    assert (d.empleada_id, d.feriado) == (2, False) and cargar_config(ruta_config).empleadas[1].dias_especiales == ()
    texto = _texto(navegador.get("/nosotras/avanzados"))
    assert "Listo: Nati no trabaja del" in texto and "ya hay 1 turno suyo: no se borra y queda en Verificación" in texto
    assert '<span class="quien">' in texto and "Nati</span>" in texto
    # Un feriado del local en medio de sus vacaciones, sí; otras vacaciones de ella encima, no.
    respuesta = navegador.post("/nosotras/cerrados", data={
        "quien": "local", "desde": (dia + timedelta(days=1)).isoformat(), "motivo": "", "tipo": "feriado",
        "csrf": _csrf(navegador)})
    assert respuesta.status_code == 302 and len(cargar_config(ruta_config).dias_cerrados) == 2
    respuesta = navegador.post("/nosotras/cerrados", data={
        "quien": "2", "desde": (dia + timedelta(days=2)).isoformat(), "motivo": "", "csrf": _csrf(navegador)})
    assert respuesta.status_code == 422 and "Ya está cargado" in _texto(respuesta)
    # Al borrarla, sus días sin trabajar salen del Calendar y de config.json (el feriado del local queda).
    navegador.post("/nosotras/2/borrar", data={"csrf": _csrf(navegador)})
    assert [x.empleada_id for x in cargar_config(ruta_config).dias_cerrados] == [None]
    assert servicio_falso.eventos[evento["id"]]["status"] == "cancelled"


def test_horario_por_un_tiempo_y_despues_vuelve_el_de_antes(navegador, ruta_config):
    desde = _miercoles() - timedelta(days=2)  # un lunes
    hasta = desde + timedelta(days=13)  # el domingo de la semana siguiente
    datos = {"modo": "desde", "desde": desde.isoformat(), "dia_3": "1", "desde_3": ["10"], "hasta_3": ["14"],
             "cambio_fin": "fecha", "cambio_hasta": "", "csrf": _csrf(navegador)}
    respuesta = navegador.post("/nosotras/1/horario", data=datos)
    texto = _texto(respuesta)
    assert respuesta.status_code == 422 and "Elegí hasta qué día" in texto
    assert 'name="cambio_fin" value="fecha" checked' in texto  # vuelve con lo elegido
    respuesta = navegador.post("/nosotras/1/horario", data={**datos, "cambio_hasta": (desde - timedelta(days=1)).isoformat()})
    assert respuesta.status_code == 422 and "El último día no puede ser antes del primero." in _texto(respuesta)

    respuesta = navegador.post("/nosotras/1/horario", data={**datos, "cambio_hasta": hasta.isoformat()})
    assert respuesta.status_code == 302
    [cambio] = cargar_config(ruta_config).empleadas[0].cambios_de_horario
    assert (cambio.desde, cambio.hasta) == (desde, hasta)
    lara = cargar_config(ruta_config).empleadas[0]
    assert lara.franjas_del_dia(desde + timedelta(days=3)) and not lara.franjas_del_dia(desde + timedelta(days=2))
    assert lara.franjas_del_dia(hasta + timedelta(days=3))[0].inicio == time(15)  # el miércoles de después: el de antes
    texto = _texto(navegador.get("/nosotras"))
    assert (f"Listo: Lara tiene otro horario desde el {_dia_corto(desde)} hasta el {_dia_corto(hasta)}; "
            "después vuelve el de antes.") in texto
    assert f"Del {_dia_corto(desde)} al {_dia_corto(hasta)}</b>" in texto and "después vuelve el de antes</span>" in texto
    texto = _texto(navegador.get(f"/nosotras/1/horario?desde={desde.isoformat()}"))
    assert 'name="cambio_fin" value="fecha" checked' in texto and 'name="cambio_hasta" min=' in texto
    assert f'value="{hasta.isoformat()}"' in texto


def test_los_cambios_de_avanzados_van_por_mail_y_los_de_empleadas_no(navegador_google, correo, ruta_config):
    from turnos.sesion_google import SesionRequeridaError
    navegador = navegador_google
    dia = _miercoles()
    texto = _texto(navegador.get("/nosotras/avanzados"))
    assert "Cada cambio que se hace acá llega por mail a" in texto
    # Avanzados: un día sin trabajar de una empleada → mail.
    navegador.post("/nosotras/cerrados", data={"quien": "2", "desde": dia.isoformat(), "motivo": "vacaciones",
                                               "csrf": _csrf(navegador)})
    [(para, asunto, cuerpo)] = correo.mandados
    assert para == "juli@gmail.com" and asunto == f"Turnos: Nati no trabaja el {_dia_corto(dia)} (Vacaciones)"
    assert f"Nati no trabaja el {_dia_corto(dia)}. En el Calendar aparece «NO DISPONIBLE - Vacaciones - Nati»." in cuerpo
    assert "Te mandé un mail a juli@gmail.com con el cambio." in _texto(navegador.get("/nosotras/avanzados"))
    # Empleadas: cambiar el horario, o que no trabaja un día desde su tarjeta → sin mail.
    navegador.post("/nosotras/1/horario", data={"modo": "dia", "fecha": dia.isoformat(), "ese_dia": "trabaja",
                                                "franja_desde": "15", "franja_hasta": "18", "csrf": _csrf(navegador)})
    navegador.post("/nosotras/1/horario", data={"modo": "dia", "fecha": (dia + timedelta(days=7)).isoformat(),
                                                "ese_dia": "no", "motivo": "médico", "csrf": _csrf(navegador)})
    de_lara = next(d for d in cargar_config(ruta_config).dias_cerrados if d.empleada_id == 1)
    navegador.post(f"/nosotras/cerrados/{de_lara.id}/quitar?volver=empleadas", data={"csrf": _csrf(navegador)})
    assert len(correo.mandados) == 1
    # Avanzados: sacarlo → mail.
    de_nati = next(d for d in cargar_config(ruta_config).dias_cerrados if d.empleada_id == 2)
    navegador.post(f"/nosotras/cerrados/{de_nati.id}/quitar", data={"csrf": _csrf(navegador)})
    assert correo.mandados[-1][1] == f"Turnos: se sacó un día sin trabajar (Nati, el {_dia_corto(dia)})"
    assert f"Nati vuelve a trabajar el {_dia_corto(dia)} (Vacaciones)." in correo.mandados[-1][2]
    # El horario del local: la primera vez van todos los días; si se guarda igual, no hay mail; si cambia, lo que cambió.
    _horario(navegador)
    assert correo.mandados[-1][1] == "Turnos: se guardó el horario del local"
    assert "- Lunes: de 9:00 a 19:30, último turno 18:30." in correo.mandados[-1][2]
    _horario(navegador)
    assert len(correo.mandados) == 3
    _horario(navegador, d5=("9:00", "13:00", "12:00"))
    assert correo.mandados[-1][1] == "Turnos: cambió el horario del local"
    assert correo.mandados[-1][2].count("\n- ") == 1 and \
        "- Sábado: antes de 9:00 a 19:30, último turno 18:30; ahora de 9:00 a 13:00, último turno 12:00." in correo.mandados[-1][2]
    # Si no sale (por ejemplo, falta el permiso), se avisa y queda para reintentar.
    correo.falla = SesionRequeridaError("El sistema necesita permisos nuevos de Google.")
    navegador.post("/nosotras/cerrados", data={"quien": "local", "desde": (dia + timedelta(days=1)).isoformat(),
                                               "motivo": "", "tipo": "feriado", "csrf": _csrf(navegador)})
    texto = _texto(navegador.get("/nosotras/avanzados"))
    assert "El mail con el cambio todavía no salió: Falta darle permiso al sistema para mandar mails" in texto
    assert "Hay un mail del sistema que todavía no salió." in texto and len(correo.mandados) == 4


def test_un_horario_por_un_tiempo_que_ya_empezo_se_puede_alargar(navegador, ruta_config):
    from dataclasses import replace

    from turnos.config import guardar_config
    from turnos.modelos import CambioDeHorario, FranjaHoraria
    hoy = datetime.now(TZ).date()
    desde, hasta = hoy - timedelta(days=3), hoy + timedelta(days=7)
    cfg = cargar_config(ruta_config)
    lara = replace(cfg.empleadas[0], cambios_de_horario=(
        CambioDeHorario(desde, {3: (FranjaHoraria(time(10), time(14)),)}, hasta),))
    guardar_config(replace(cfg, empleadas=(lara, cfg.empleadas[1])), ruta_config)
    texto = _texto(navegador.get("/nosotras"))
    assert f"Hasta el {_dia_corto(hasta)}</b>" in texto and "el de arriba; después vuelve el de antes" in texto
    assert "<dt>Jue</dt><dd>10:00–14:00</dd>" in texto  # el de ahora es el de ese tiempo
    datos = {"modo": "desde", "desde": desde.isoformat(), "original_desde": desde.isoformat(), "dia_3": "1",
             "desde_3": ["10"], "hasta_3": ["14"], "cambio_fin": "fecha", "csrf": _csrf(navegador)}
    respuesta = navegador.post("/nosotras/1/horario", data={**datos, "cambio_hasta": (hoy - timedelta(days=1)).isoformat()})
    assert respuesta.status_code == 422 and "Ese día ya pasó." in _texto(respuesta)
    nuevo = hasta + timedelta(days=7)
    respuesta = navegador.post("/nosotras/1/horario", data={**datos, "cambio_hasta": nuevo.isoformat()})
    assert respuesta.status_code == 302
    [cambio] = cargar_config(ruta_config).empleadas[0].cambios_de_horario
    assert (cambio.desde, cambio.hasta) == (desde, nuevo)


# ---------------------------------------------------------------- bloqueos de unas horas
def _miercoles_en(dias: int = 5):
    hoy = datetime.now(TZ).date() + timedelta(days=dias)
    return hoy


def test_bloqueo_de_unas_horas_de_una_empleada(navegador_google, ruta_config, servicio_falso, tmp_path, correo):
    navegador = navegador_google
    dia = _miercoles_en()
    repo = _repo(tmp_path)
    repo.sincronizar_empleadas(cargar_config(ruta_config).empleadas)
    inicio = datetime.combine(dia, time(16), tzinfo=TZ)
    repo.insertar_turno(Turno(inicio, inicio + timedelta(hours=1), empleada_id=1, evento_google_id="t1"),
                        "Ana Ruiz - Lara", "4", ORIGEN_CALENDAR)
    repo.commit()

    respuesta = navegador.post("/nosotras/bloqueos-horas", data={
        "quien": "1", "fecha": dia.isoformat(), "desde": "15", "hasta": "17:30", "motivo": "médico",
        "csrf": _csrf(navegador)})

    assert respuesta.status_code == 302
    [evento] = servicio_falso.eventos_activos()
    assert evento["summary"] == "NO DISPONIBLE - Médico - Lara" and evento["colorId"] == "4"
    assert evento["start"]["dateTime"].startswith(f"{dia.isoformat()}T15:00:00")
    assert evento["end"]["dateTime"].startswith(f"{dia.isoformat()}T17:30:00")
    assert evento["reminders"] == {"useDefault": False, "overrides": []}
    texto = _texto(navegador.get("/nosotras/avanzados"))
    assert "Lara no está" in texto and "de 15:00 a 17:30" in texto
    assert "«NO DISPONIBLE - Médico - Lara»" in texto and "ya hay 1 turno" in texto
    assert len(correo.mandados) == 1 and "Lara no está" in correo.mandados[0][1]


def test_bloqueo_de_unas_horas_de_todo_el_local(navegador_google, servicio_falso):
    navegador = navegador_google
    dia = _miercoles_en(3)
    respuesta = navegador.post("/nosotras/bloqueos-horas", data={
        "quien": "local", "fecha": dia.isoformat(), "desde": "10", "hasta": "12", "motivo": "reunión",
        "csrf": _csrf(navegador)})
    assert respuesta.status_code == 302
    [evento] = servicio_falso.eventos_activos()
    assert evento["summary"] == "CERRADO - Reunión" and "colorId" not in evento


def test_bloqueo_de_unas_horas_con_datos_malos(navegador_google, servicio_falso):
    navegador = navegador_google
    dia = _miercoles_en()

    def probar(**cambios):
        datos = {"quien": "1", "fecha": dia.isoformat(), "desde": "15", "hasta": "17", "motivo": "",
                 "csrf": _csrf(navegador)} | cambios
        return navegador.post("/nosotras/bloqueos-horas", data=datos)

    assert "La hora de fin tiene que ser después" in _texto(probar(hasta="14"))
    assert "Escribí desde y hasta qué hora" in _texto(probar(desde="tarde"))
    assert "El motivo no puede ser el nombre de una empleada." in _texto(probar(motivo="nati"))
    assert "Elegí el día." in _texto(probar(fecha=""))
    ayer = (datetime.now(TZ).date() - timedelta(days=2)).isoformat()
    assert "Ese horario ya pasó." in _texto(probar(fecha=ayer))
    assert probar(quien="99").status_code == 422
    assert servicio_falso.eventos_activos() == []


def test_quitar_un_bloqueo_de_unas_horas(navegador_google, ruta_config, servicio_falso, tmp_path):
    navegador = navegador_google
    repo = _repo(tmp_path)
    repo.sincronizar_empleadas(cargar_config(ruta_config).empleadas)
    ahora = datetime.now(TZ)
    dia = _miercoles_en(4)
    ini, fin = datetime.combine(dia, time(15), tzinfo=TZ), datetime.combine(dia, time(17), tzinfo=TZ)
    evento = servicio_falso.agregar_evento(summary="NO DISPONIBLE - Médico - Lara", start={"dateTime": ini.isoformat()},
                                           end={"dateTime": fin.isoformat()})
    from turnos.modelos import Bloqueo
    futuro = repo.insertar_bloqueo(Bloqueo(ini, fin, empleada_id=1, evento_google_id=evento["id"], motivo="Médico"),
                                   "NO DISPONIBLE - Médico - Lara", "4")
    # Uno de día completo no se lista como bloqueo de horas (va con los días sin trabajar), y uno que ya empezó no se quita.
    dia_completo = repo.insertar_bloqueo(
        Bloqueo(datetime.combine(dia, time(0), tzinfo=TZ), datetime.combine(dia + timedelta(days=1), time(0), tzinfo=TZ),
                evento_google_id="completo"), "CERRADO - Feriado", None)
    empezado = repo.insertar_bloqueo(
        Bloqueo(ahora - timedelta(minutes=30), ahora + timedelta(hours=1), empleada_id=2, evento_google_id="ya"),
        "NO DISPONIBLE - Nati", "2")
    repo.commit()

    texto = _texto(navegador.get("/nosotras/avanzados"))
    assert "NO DISPONIBLE - Médico - Lara" in texto and "Ya empezó" in texto
    assert "CERRADO - Feriado" not in texto
    assert f"/nosotras/bloqueos-horas/{futuro.bloqueo.id}/quitar" in texto
    assert f"/nosotras/bloqueos-horas/{empezado.bloqueo.id}/quitar" not in texto

    respuesta = navegador.post(f"/nosotras/bloqueos-horas/{empezado.bloqueo.id}/quitar", data={"csrf": _csrf(navegador)})
    assert respuesta.status_code == 302 and "ya empezó" in _texto(navegador.get("/nosotras/avanzados"))
    assert dia_completo.bloqueo.id is not None and len(servicio_falso.eventos_activos()) == 1

    respuesta = navegador.post(f"/nosotras/bloqueos-horas/{futuro.bloqueo.id}/quitar", data={"csrf": _csrf(navegador)})
    assert respuesta.status_code == 302 and servicio_falso.eventos_activos() == []
    assert "Listo: se sacó «NO DISPONIBLE - Médico - Lara»" in _texto(navegador.get("/nosotras/avanzados"))


# ---------------------------------------------------------------- formulario único de Avanzados y «No está unas horas»
def test_avanzados_junta_dias_y_horas_en_un_solo_formulario(navegador_google):
    texto = _texto(navegador_google.get("/nosotras/avanzados"))
    assert texto.count('<form class="sin-trabajar"') == 1 and 'action="/nosotras/sin-trabajar"' in texto
    for pedazo in ('name="cuanto" value="dia"', 'name="cuanto" value="horas"', 'name="hora_desde"', 'name="hora_hasta"',
                   'id="resumen-previo"', "Va a quedar así"):
        assert pedazo in texto
    assert 'id="bloqueos-horas"' not in texto and "Feriados y días sin trabajar" not in texto


def test_formulario_unico_unas_horas(navegador_google, servicio_falso):
    navegador = navegador_google
    dia = _miercoles_en()
    respuesta = navegador.post("/nosotras/sin-trabajar", data={
        "quien": "1", "cuanto": "horas", "desde": dia.isoformat(), "hora_desde": "15", "hora_hasta": "17:30",
        "motivo": "médico", "csrf": _csrf(navegador)})
    assert respuesta.status_code == 302
    [evento] = servicio_falso.eventos_activos()
    assert evento["summary"] == "NO DISPONIBLE - Médico - Lara"
    assert evento["start"]["dateTime"].startswith(f"{dia.isoformat()}T15:00:00")
    texto = _texto(navegador.get("/nosotras/avanzados"))
    assert "Lara no está" in texto and "de 15:00 a 17:30" in texto  # el aviso; la lista lo muestra al sincronizar


def test_formulario_unico_todo_el_dia(navegador_google, ruta_config):
    navegador = navegador_google
    dia = _miercoles_en(6)
    respuesta = navegador.post("/nosotras/sin-trabajar", data={
        "quien": "local", "cuanto": "dia", "desde": dia.isoformat(), "hasta": "", "motivo": "Navidad",
        "tipo": "feriado", "csrf": _csrf(navegador)})
    assert respuesta.status_code == 302
    [cerrado] = cargar_config(ruta_config).dias_cerrados
    assert cerrado.desde == dia and cerrado.feriado and cerrado.motivo == "Navidad"
    texto = _texto(navegador.get("/nosotras/avanzados"))
    assert "Todo el local" in texto and "Navidad" in texto


def test_formulario_unico_con_errores_vuelve_con_lo_escrito(navegador_google, servicio_falso):
    navegador = navegador_google
    dia = _miercoles_en()
    respuesta = navegador.post("/nosotras/sin-trabajar", data={
        "quien": "1", "cuanto": "horas", "desde": dia.isoformat(), "hora_desde": "17", "hora_hasta": "15",
        "motivo": "Médico", "csrf": _csrf(navegador)})
    assert respuesta.status_code == 422
    texto = _texto(respuesta)
    assert "La hora de fin tiene que ser después" in texto
    assert 'name="hora_desde" value="17"' in texto and 'value="horas" checked' in texto
    assert servicio_falso.eventos_activos() == []


def test_horario_del_local_en_tarjetas_por_dia(navegador):
    texto = _texto(navegador.get("/nosotras/avanzados"))
    assert texto.count('class="tarjeta-dia') == 7 and 'id="copiar-lunes"' in texto
    assert all(f'name="{campo}_{i}"' in texto for i in range(7) for campo in ("abre", "ultimo", "cierra", "no_abre"))
    assert texto.index('name="abre_0"') < texto.index('name="ultimo_0"') < texto.index('name="cierra_0"')


def test_cambiar_horario_no_esta_unas_horas(navegador_google, servicio_falso):
    navegador = navegador_google
    dia = _miercoles_en()
    texto = _texto(navegador.get("/nosotras/1/horario"))
    assert "¿Qué pasa?" in texto and 'name="bloq_desde"' in texto and 'value="horas"' in texto
    respuesta = navegador.post("/nosotras/1/horario", data={
        "modo": "dia", "fecha": dia.isoformat(), "ese_dia": "horas", "bloq_desde": "15", "bloq_hasta": "17",
        "motivo": "médico", "tambien": "2", "csrf": _csrf(navegador)})
    assert respuesta.status_code == 302
    titulos = sorted(e["summary"] for e in servicio_falso.eventos_activos())
    assert titulos == ["NO DISPONIBLE - Médico - Lara", "NO DISPONIBLE - Médico - Nati"]


def test_cambiar_horario_no_esta_unas_horas_con_datos_malos(navegador_google, servicio_falso):
    navegador = navegador_google
    dia = _miercoles_en()

    def probar(**cambios):
        datos = {"modo": "dia", "fecha": dia.isoformat(), "ese_dia": "horas", "bloq_desde": "15", "bloq_hasta": "17",
                 "motivo": "", "csrf": _csrf(navegador)} | cambios
        return navegador.post("/nosotras/1/horario", data=datos)

    assert "La hora de fin tiene que ser después" in _texto(probar(bloq_hasta="14"))
    assert "Elegí el día." in _texto(probar(fecha=""))
    resp = probar(bloq_desde="19")
    assert resp.status_code == 422 and 'name="bloq_desde" value="19"' in _texto(resp)
    assert servicio_falso.eventos_activos() == []
