"""Pestaña Recordatorios (RF21) y el mensaje en Nosotras → Avanzados."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

import pytest

from turnos.base_datos import conectar
from turnos.clientas import guardar_clienta
from turnos.config import cargar_config
from turnos.empleadas import OpcionColor
from turnos.modelos import MENSAJE_RECORDATORIO, EstadoTurno, Turno
from turnos.repositorio import ORIGEN_CALENDAR, Repositorio
from turnos.web import crear_app

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
CONTRASENA = "clave-del-local"
COLORES = [OpcionColor("4", "#f4b6c2", "Flamenco"), OpcionColor("2", "#b3dcc5", "Salvia")]
CONFIG = {
    "zona_horaria": "America/Argentina/Buenos_Aires",
    "fecha_implementacion": "2026-01-01",
    "modo_solo_lectura": False,
    "calendario_id": "juli.turnos@gmail.com",
    "password_local": CONTRASENA,
    "empleadas": [
        {"id": 1, "nombre": "Lara", "color_id": "4", "bloque_habitual_min": 60,
         "horarios_por_dia": {"lunes": {"inicio": "09:00", "fin": "19:00"}}},
        {"id": 2, "nombre": "Nati", "color_id": "2", "bloque_habitual_min": 60,
         "horarios_por_dia": {"lunes": {"inicio": "09:00", "fin": "19:00"}}},
    ],
}


class CorreoFalso:
    def __init__(self) -> None:
        self.mandados: list[tuple[str, str, str]] = []

    def enviar(self, para: str, asunto: str, cuerpo: str) -> None:
        self.mandados.append((para, asunto, cuerpo))

    def mi_mail(self) -> str:
        return "juli.turnos@gmail.com"


def _hoy() -> date:
    return datetime.now(TZ).date()


def _manana() -> date:
    return _hoy() + timedelta(days=1)


def _a_las(fecha: date, hora: str) -> datetime:
    h, m = hora.split(":")
    return datetime.combine(fecha, time(int(h), int(m)), tzinfo=TZ)


@pytest.fixture
def ruta_config(tmp_path):
    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps(CONFIG), encoding="utf-8")
    return ruta


@pytest.fixture
def correo():
    return CorreoFalso()


def _entrar(aplicacion):
    aplicacion.config["TESTING"] = True
    cliente = aplicacion.test_client()
    cliente.get("/ingresar")
    cliente.post("/ingresar", data={"password": CONTRASENA, "csrf": _csrf(cliente)})
    return cliente


@pytest.fixture
def navegador(tmp_path, ruta_config, correo):
    return _entrar(crear_app(cargar_config(ruta_config), tmp_path / "turnos.db", clave_secreta="pruebas",
                             ruta_config=ruta_config, leer_colores=lambda: COLORES,
                             fabrica_correo=lambda: correo))


@pytest.fixture
def repo(tmp_path, navegador, ruta_config):
    r = Repositorio(conectar(tmp_path / "turnos.db"), TZ)
    r.sincronizar_empleadas(cargar_config(ruta_config).empleadas)
    r.commit()
    yield r
    r.conexion.close()


@pytest.fixture
def ana(repo):
    return guardar_clienta(repo.conexion, nombre="Ana", apellido="Pérez", telefono="11 2233-4455")


@pytest.fixture
def bea(repo):
    return guardar_clienta(repo.conexion, nombre="Bea", apellido="Gómez", telefono=None)


def _csrf(navegador) -> str:
    with navegador.session_transaction() as sesion:
        return sesion["csrf"]


def _texto(respuesta) -> str:
    return respuesta.get_data(as_text=True)


def _turno(repo, fecha: date, desde: str, hasta: str, clienta=None, empleada: int = 1, titulo: str = "Turno",
           **extra):  # noqa: ANN001, ANN003
    t = Turno(inicio=_a_las(fecha, desde), fin=_a_las(fecha, hasta), clienta_id=clienta.id if clienta else None,
              empleada_id=empleada, **extra)
    g = repo.insertar_turno(t, titulo, None, ORIGEN_CALENDAR)
    repo.commit()
    return g


def _fila(texto: str, clienta_id: int) -> str:
    """El HTML de la fila de una clienta en la lista."""
    m = re.search(rf'<li class="recordatorio[^"]*" id="recordatorio-{clienta_id}">(.*?)\n  </li>', texto, re.S)
    assert m, f"no está la fila de la clienta {clienta_id}"
    return m.group(0)


def _marcar(navegador, clienta, fecha: date, hora: str, **extra):  # noqa: ANN001, ANN003
    return navegador.post("/recordatorios/enviado", data={
        "csrf": _csrf(navegador), "clienta_id": clienta.id, "fecha": fecha.isoformat(), "hora": hora}, **extra)


# ---------------------------------------------------------------- lista
def test_muestra_mañana_un_mensaje_por_clienta_con_su_link_de_whatsapp(navegador, repo, ana, bea):
    manana = _manana()
    _turno(repo, manana, "16:30", "17:30", ana, empleada=2)
    _turno(repo, manana, "15:00", "16:00", ana, servicio="Kapping")
    _turno(repo, manana, "10:00", "11:00", bea, empleada=2)
    _turno(repo, manana + timedelta(days=1), "9:00", "10:00", ana)  # otro día

    texto = _texto(navegador.get("/recordatorios"))

    assert '<a href="/recordatorios" class="pestana activa"' in texto
    assert "Mañana, " in texto and "Volver a mañana" not in texto
    assert texto.index("recordatorio-%d" % bea.id) < texto.index("recordatorio-%d" % ana.id)  # por hora
    fila = _fila(texto, ana.id)
    assert '<span class="hora-recordatorio">15:00</span>' in fila and "Ana Pérez" in fila
    assert "+54 9 11 2233-4455" in fila
    assert "15:00–16:00 con Lara · Kapping" in fila and "16:30–17:30 con Nati" in fila
    dia = f"mañana {['lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo'][manana.weekday()]}"
    mensaje = f"¡Hola, Ana! Te recordamos tu turno para {dia} {manana.day}/{manana.month} a las 15:00. ¡Te esperamos!"
    assert f'href="whatsapp://send?phone={ana.telefono}&amp;text={quote(mensaje)}"' in fila
    assert 'target=' not in fila  # la app se abre sin dejar una pestaña vacía
    assert "Los botones abren la <b>app de WhatsApp</b>" in texto
    assert "Así le llega" not in texto  # el ejemplo del mensaje está en Avanzados: acá ocupaba mucho
    assert "<b class=\"cuantos\">0</b> de 2 enviados" in texto


def test_sin_telefono_avisa_y_lleva_a_cargarlo(navegador, repo, bea):
    manana = _manana()
    _turno(repo, manana, "10:00", "11:00", bea)

    fila = _fila(_texto(navegador.get("/recordatorios")), bea.id)

    assert "whatsapp.com" not in fila
    assert "No tiene teléfono cargado." in fila
    assert f'href="/clientas/{bea.id}/editar?volver=/recordatorios?fecha%3D{manana.isoformat()}">Cargarlo</a>' in fila
    assert "Ya se lo mandé" in fila  # si se le avisó por otro lado


def test_cargar_el_telefono_desde_recordatorios_vuelve_a_la_lista(navegador, repo, bea):
    manana = _manana()
    _turno(repo, manana, "10:00", "11:00", bea)
    volver = f"/recordatorios?fecha={manana.isoformat()}"

    form = _texto(navegador.get(f"/clientas/{bea.id}/editar", query_string={"volver": volver}))
    assert "‹ Volver a Recordatorios" in form and f'name="volver" value="{volver}"' in form
    assert re.search(r'id="telefono"[^>]*autofocus', form)

    respuesta = navegador.post(f"/clientas/{bea.id}/editar", data={
        "csrf": _csrf(navegador), "nombre": "Bea", "apellido": "Gómez", "telefono": "11 5555-6666", "pais": "AR",
        "volver": volver})
    assert respuesta.status_code == 302 and respuesta.headers["Location"] == volver
    assert "phone=5491155556666" in _fila(_texto(navegador.get(volver)), bea.id)


def test_volver_solo_a_una_pagina_del_sistema(navegador, repo, bea):
    form = _texto(navegador.get(f"/clientas/{bea.id}/editar", query_string={"volver": "https://otro.sitio/"}))
    assert 'name="volver" value="https://otro.sitio/"' not in form and "‹ Volver a Clientas" in form
    assert 'href="https://otro.sitio/"' not in form

    respuesta = navegador.post(f"/clientas/{bea.id}/editar", data={
        "csrf": _csrf(navegador), "nombre": "Bea", "apellido": "Gómez", "telefono": "", "pais": "AR",
        "volver": "//otro.sitio/"})
    assert respuesta.headers["Location"].startswith("/clientas")


def test_marcar_sin_javascript_vuelve_a_la_fila(navegador, repo, ana, bea):
    manana = _manana()
    _turno(repo, manana, "15:00", "16:00", ana)
    _turno(repo, manana, "17:00", "18:00", bea)

    respuesta = _marcar(navegador, ana, manana, "15:00")

    assert respuesta.status_code == 302
    assert respuesta.headers["Location"] == f"/recordatorios?fecha={manana.isoformat()}#recordatorio-{ana.id}"
    texto = _texto(navegador.get(respuesta.headers["Location"]))
    fila = _fila(texto, ana.id)
    assert 'class="recordatorio enviado"' in fila
    assert re.search(r'Enviado <span class="enviado-cuando">hoy a las \d{1,2}:\d\d</span>', fila)
    assert "<b class=\"cuantos\">1</b> de 2 enviados" in texto
    assert 'class="recordatorio"' in _fila(texto, bea.id)


def test_marcar_y_desmarcar_desde_la_pantalla_responde_los_datos(navegador, repo, ana):
    manana = _manana()
    _turno(repo, manana, "9:30", "10:30", ana)
    json_ = {"headers": {"Accept": "application/json"}}

    marcado = _marcar(navegador, ana, manana, "09:30", **json_)
    assert marcado.status_code == 200 and re.fullmatch(r"hoy a las \d{1,2}:\d\d", marcado.get_json()["enviado"])

    desmarcado = navegador.post("/recordatorios/pendiente", data={
        "csrf": _csrf(navegador), "clienta_id": ana.id, "fecha": manana.isoformat()}, **json_)
    assert desmarcado.get_json() == {"enviado": None}
    assert 'class="recordatorio"' in _fila(_texto(navegador.get("/recordatorios")), ana.id)


def test_marcar_con_datos_que_no_sirven(navegador, repo, ana):
    manana = _manana().isoformat()
    csrf = _csrf(navegador)
    assert navegador.post("/recordatorios/enviado", data={"csrf": csrf, "fecha": manana, "hora": "15:00"}).status_code == 400
    assert navegador.post("/recordatorios/enviado", data={
        "csrf": csrf, "clienta_id": ana.id, "fecha": "mañana", "hora": "15:00"}).status_code == 400
    assert navegador.post("/recordatorios/enviado", data={
        "csrf": csrf, "clienta_id": ana.id, "fecha": manana, "hora": "tres"}).status_code == 400
    assert navegador.post("/recordatorios/enviado", data={
        "csrf": csrf, "clienta_id": 999, "fecha": manana, "hora": "15:00"}).status_code == 404
    assert navegador.post("/recordatorios/enviado", data={
        "clienta_id": ana.id, "fecha": manana, "hora": "15:00"}).status_code == 400  # sin el token del formulario
    assert repo.conexion.execute("SELECT COUNT(*) FROM recordatorios").fetchone()[0] == 0


def test_reprogramado_vuelve_a_pendiente_y_avisa_el_horario_nuevo(navegador, repo, ana):
    manana = _manana()
    g = _turno(repo, manana, "15:00", "16:00", ana)
    _marcar(navegador, ana, manana, "15:00")

    repo.actualizar_turno(replace(g.turno, inicio=_a_las(manana, "17:30"), fin=_a_las(manana, "18:30")),
                          g.titulo, g.color, g.origen)
    repo.commit()

    fila = _fila(_texto(navegador.get("/recordatorios")), ana.id)
    assert 'class="recordatorio"' in fila
    assert "Se le avisó para las 15:00 y ahora es a las 17:30: mandale el horario nuevo." in fila
    assert quote("a las 17:30") in fila


def test_turnos_sin_clienta_y_cancelados(navegador, repo, ana):
    manana = _manana()
    _turno(repo, manana, "9:00", "10:00", ana, estado=EstadoTurno.CANCELADO)
    _turno(repo, manana, "13:00", "14:00", titulo="Ana p", empleada=2)

    texto = _texto(navegador.get("/recordatorios"))

    assert "recordatorio-%d" % ana.id not in texto
    assert "Un turno sin clienta" in texto and "13:00–14:00 «Ana p» con Nati" in texto
    assert f'href="/agenda?fecha={manana.isoformat()}">Ir a la Agenda de ese día' in texto
    assert "No hay turnos" not in texto


def test_dia_sin_turnos_ofrece_el_proximo(navegador, repo, ana):
    pasado = _manana() + timedelta(days=2)
    _turno(repo, pasado, "11:00", "12:00", ana)

    texto = _texto(navegador.get("/recordatorios"))

    assert "No hay turnos para mañana" in texto
    dias = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
    assert (f'href="/recordatorios?fecha={pasado.isoformat()}">Ver los del {dias[pasado.weekday()]} '
            f"{pasado.day}/{pasado.month}</a>") in texto


def test_dia_sin_turnos_dice_si_el_local_cierra(navegador, ruta_config):
    manana = _manana()
    datos = json.loads(ruta_config.read_text(encoding="utf-8"))
    datos["dias_cerrados"] = [{"desde": manana.isoformat(), "hasta": manana.isoformat(), "motivo": "Inventario",
                               "feriado": False}]
    ruta_config.write_text(json.dumps(datos), encoding="utf-8")

    texto = _texto(navegador.get("/recordatorios"))

    assert f"No hay turnos para mañana: el {manana.day}/{manana.month} el local está cerrado (Inventario)." in texto
    assert "Tampoco hay en las próximas dos semanas." in texto


def test_elegir_el_dia(navegador, repo):
    hoy = _hoy()
    texto = _texto(navegador.get("/recordatorios", query_string={"fecha": (hoy - timedelta(days=3)).isoformat()}))
    assert "Hoy, " in texto  # lo que ya pasó no: queda en hoy
    assert '<span class="flecha apagada" aria-hidden="true">◀</span>' in texto
    assert '<a class="ir-hoy" href="/recordatorios">Volver a mañana</a>' in texto

    texto = _texto(navegador.get("/recordatorios", query_string={"fecha": "cualquiera"}))
    assert "Mañana, " in texto
    assert f'href="/recordatorios?fecha={hoy.isoformat()}" aria-label="Día anterior"' in texto


# ---------------------------------------------------------------- mensaje en Avanzados
def test_avanzados_muestra_el_mensaje_y_como_queda(navegador):
    texto = _texto(navegador.get("/nosotras/avanzados"))
    assert 'id="mensaje-recordatorio"' in texto
    assert f">{MENSAJE_RECORDATORIO}</textarea>" in texto
    assert "¡Hola, Ana! Te recordamos tu turno para mañana " in texto
    assert "Volver al mensaje de siempre" not in texto


def test_cambiar_el_mensaje_lo_guarda_lo_usa_y_avisa_por_mail(navegador, repo, ana, ruta_config, correo):
    manana = _manana()
    _turno(repo, manana, "15:00", "16:00", ana)
    nuevo = "Hola {Nombre}! Te esperamos {día} a las {hora} en el local 💅"

    respuesta = navegador.post("/nosotras/mensaje-recordatorio", data={"csrf": _csrf(navegador), "mensaje": nuevo})

    assert respuesta.status_code == 302
    assert respuesta.headers["Location"] == "/nosotras/avanzados#mensaje-recordatorio"
    assert json.loads(ruta_config.read_text(encoding="utf-8"))["mensaje_recordatorio"] == nuevo
    (para, asunto, cuerpo), = correo.mandados
    assert para == "juli.turnos@gmail.com" and asunto == "Turnos: cambió el mensaje de los recordatorios"
    assert f"Antes:\n{MENSAJE_RECORDATORIO}\n\nAhora:\n{nuevo}" in cuerpo
    assert "Por ejemplo, a Ana le llega:\nHola Ana! Te esperamos mañana " in cuerpo

    avanzados = _texto(navegador.get("/nosotras/avanzados"))
    seccion = avanzados[avanzados.index('id="mensaje-recordatorio"'):]
    assert "Listo: se guardó el mensaje de los recordatorios. Te mandé un mail a juli.turnos@gmail.com" in seccion
    assert "Listo: se guardó" not in avanzados[:avanzados.index('id="mensaje-recordatorio"')]  # no arriba de todo
    assert "Volver al mensaje de siempre" in avanzados

    fila = _fila(_texto(navegador.get("/recordatorios")), ana.id)
    assert quote("Hola Ana! Te esperamos mañana") in fila


def test_un_mensaje_que_no_sirve_no_se_guarda(navegador, ruta_config, correo):
    respuesta = navegador.post("/nosotras/mensaje-recordatorio", data={
        "csrf": _csrf(navegador), "mensaje": "Hola {nombre}, te espera {empleada}"})

    assert respuesta.status_code == 422
    texto = _texto(respuesta)
    assert "No sé qué poner en {empleada}: se puede usar {nombre}, {dia} y {hora}." in texto
    assert ">Hola {nombre}, te espera {empleada}</textarea>" in texto
    assert "mensaje_recordatorio" not in json.loads(ruta_config.read_text(encoding="utf-8"))
    assert correo.mandados == []


def test_guardar_el_mismo_mensaje_no_manda_mail(navegador, correo):
    respuesta = navegador.post("/nosotras/mensaje-recordatorio", data={
        "csrf": _csrf(navegador), "mensaje": MENSAJE_RECORDATORIO + "  "})

    assert respuesta.status_code == 302 and correo.mandados == []
    assert "El mensaje ya estaba así: no cambió nada." in _texto(navegador.get("/nosotras/avanzados"))


def test_volver_al_mensaje_de_siempre(navegador, ruta_config, correo):
    navegador.post("/nosotras/mensaje-recordatorio", data={"csrf": _csrf(navegador), "mensaje": "Hola {nombre}"})

    navegador.post("/nosotras/mensaje-recordatorio", data={
        "csrf": _csrf(navegador), "mensaje": "lo que esté escrito", "accion": "original"})

    assert "mensaje_recordatorio" not in json.loads(ruta_config.read_text(encoding="utf-8"))
    assert len(correo.mandados) == 2 and f"Ahora:\n{MENSAJE_RECORDATORIO}" in correo.mandados[1][2]
    assert "Volvió a ser el de siempre." in _texto(navegador.get("/nosotras/avanzados"))


def test_sin_config_funciona_con_el_mensaje_de_siempre(tmp_path, ruta_config):
    navegador = _entrar(crear_app(cargar_config(ruta_config), tmp_path / "otra.db", clave_secreta="pruebas"))
    repo = Repositorio(conectar(tmp_path / "otra.db"), TZ)
    repo.sincronizar_empleadas(cargar_config(ruta_config).empleadas)
    ana = guardar_clienta(repo.conexion, nombre="Ana", apellido="Pérez", telefono="11 2233-4455")
    _turno(repo, _manana(), "15:00", "16:00", ana)

    texto = _texto(navegador.get("/recordatorios"))

    assert quote("¡Hola, Ana! Te recordamos") in texto
    assert "Cambiar el mensaje" not in texto
    repo.conexion.close()


def test_en_una_compu_sin_la_app_se_usa_whatsapp_web(navegador, repo, ana):
    manana = _manana()
    _turno(repo, manana, "15:00", "16:00", ana)
    token = _csrf(navegador)

    respuesta = navegador.post("/recordatorios/whatsapp", data={"en": "web", "volver": "/recordatorios", "csrf": token})
    assert respuesta.status_code == 302 and respuesta.headers["Location"].endswith("/recordatorios")
    assert "whatsapp=web" in respuesta.headers["Set-Cookie"] and "HttpOnly" in respuesta.headers["Set-Cookie"]
    texto = _texto(navegador.get("/recordatorios"))
    fila = _fila(texto, ana.id)
    assert f'href="https://web.whatsapp.com/send?phone={ana.telefono}&amp;text=' in fila
    assert 'target="whatsapp"' in fila  # en una pestaña aparte, siempre la misma
    assert "en esta compu los recordatorios se abren en WhatsApp Web" in texto
    assert "Usar la app de WhatsApp" in texto

    # Y se vuelve a la app (y un «volver» de afuera no se sigue)
    respuesta = navegador.post("/recordatorios/whatsapp", data={"en": "app", "volver": "//otro.sitio", "csrf": token})
    assert respuesta.headers["Location"].endswith("/recordatorios")
    assert 'href="whatsapp://send?' in _fila(_texto(navegador.get("/recordatorios")), ana.id)
