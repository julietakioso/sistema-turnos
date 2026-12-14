"""Pestaña Agenda: ver el día, pedir horarios, agendar (con avisos) y alta rápida de clienta."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from turnos.base_datos import conectar
from turnos.calendario_google import ClienteCalendar
from turnos.clientas import guardar_clienta
from turnos.config import cargar_config
from turnos.repositorio import ORIGEN_SISTEMA, Repositorio
from turnos.web import crear_app

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
CONTRASENA = "clave-del-local"
TODOS_LOS_DIAS = {d: {"inicio": "09:00", "fin": "19:00"}
                  for d in ("lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo")}
CONFIG = {
    "zona_horaria": "America/Argentina/Buenos_Aires",
    "fecha_implementacion": "2026-01-01",
    "modo_solo_lectura": False,
    "calendario_id": "cal-prueba",
    "password_local": CONTRASENA,
    "empleadas": [
        {"id": 1, "nombre": "Lara", "color_id": "4", "bloque_habitual_min": 60, "horarios_por_dia": TODOS_LOS_DIAS},
        {"id": 2, "nombre": "Nati", "color_id": "2", "bloque_habitual_min": 90,
         "horarios_por_dia": {"lunes": {"inicio": "14:00", "fin": "19:00"}}},
    ],
}
FECHA = (datetime.now(TZ) + timedelta(days=3)).date()


@pytest.fixture
def entorno(tmp_path, servicio_falso):
    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps(CONFIG), encoding="utf-8")
    app = crear_app(cargar_config(ruta), tmp_path / "turnos.db", clave_secreta="pruebas", ruta_config=ruta,
                    fabrica_cliente=lambda: ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False))
    app.config["TESTING"] = True
    navegador = app.test_client()
    navegador.get("/ingresar")
    assert navegador.post("/ingresar", data={"password": CONTRASENA, "csrf": _csrf(navegador)}).headers["Location"] == "/agenda"
    conexion = conectar(tmp_path / "turnos.db")
    ana = guardar_clienta(conexion, nombre="Ana", apellido="Ruiz", telefono="1122334455")
    yield {"navegador": navegador, "servicio": servicio_falso, "repo": Repositorio(conexion, TZ), "ana": ana, "ruta": ruta}
    conexion.close()


def _csrf(navegador) -> str:
    with navegador.session_transaction() as sesion:
        return sesion["csrf"]


def _texto(respuesta) -> str:
    return respuesta.get_data(as_text=True)


def _agendar(e, **campos):
    datos = {"fecha": FECHA.isoformat(), "clienta_id": str(e["ana"].id), "clienta_nombre": "Ana Ruiz",
             "empleada": "1", "dur": "60", "inicio": "10:00", **campos, "csrf": _csrf(e["navegador"])}
    return e["navegador"].post("/agenda/turno", data=datos)


def test_la_agenda_es_la_pantalla_principal(entorno):
    texto = _texto(entorno["navegador"].get("/"  , follow_redirects=True))
    assert '<a href="/agenda" class="pestana activa"' in texto
    assert "Hoy, " in texto and "Elegí empleada y duración" in texto
    assert '"nombre": "Ana Ruiz"' in texto  # para las sugerencias de clienta


def test_vista_del_dia_muestra_libre_y_el_horario_de_cada_una(entorno):
    texto = _texto(entorno["navegador"].get(f"/agenda?fecha={FECHA.isoformat()}"))
    assert "evento libre" in texto and "9:00–10:00" in texto
    assert "9:00–19:00" in texto  # horario de Lara ese día, al lado de su nombre
    nati_atiende = FECHA.weekday() == 0
    assert ("14:00–19:00" in texto) == nati_atiende and ("No atiende" in texto) != nati_atiende


def test_pedir_horarios(entorno):
    r = entorno["navegador"].get(f"/agenda/horarios?empleada=1&fecha={FECHA.isoformat()}&dur=60").get_json()
    assert r["sugeridos"][0] == {"inicio": "09:00", "fin": "10:00", "hueco": False}
    assert r["otros"][0]["inicio"] == "09:15"
    assert entorno["navegador"].get(f"/agenda/horarios?empleada=9&fecha={FECHA.isoformat()}&dur=60").status_code == 400


def test_agendar_un_turno(entorno):
    respuesta = _agendar(entorno)
    assert respuesta.status_code == 302 and f"fecha={FECHA.isoformat()}" in respuesta.headers["Location"]
    [evento] = entorno["servicio"].eventos_activos()
    assert evento["summary"] == "Ana Ruiz - Lara"
    [g] = entorno["repo"].turnos_con_evento().values()
    assert (g.turno.clienta_id, g.origen) == (entorno["ana"].id, ORIGEN_SISTEMA)
    texto = _texto(entorno["navegador"].get(respuesta.headers["Location"]))
    assert "Turno agendado: Ana Ruiz con Lara" in texto and "de 10:00 a 11:00." in texto
    assert "evento turno" in texto and "nuevo" in texto


def test_avisos_y_agendar_igual(entorno):
    _agendar(entorno)
    bea = str(guardar_clienta(entorno["repo"].conexion, nombre="Bea", apellido="Sosa", telefono=None).id)
    respuesta = _agendar(entorno, inicio="10:30", manual="1", clienta_id=bea)
    texto = _texto(respuesta)
    assert respuesta.status_code == 409
    assert "Antes de agendar" in texto and "se pisan 30 min, de 10:30 a 11:00" in texto and "Agendar igual" in texto
    assert len(entorno["servicio"].eventos_activos()) == 1
    assert _agendar(entorno, inicio="10:30", manual="1", confirmar="1", clienta_id=bea).status_code == 302
    assert len(entorno["servicio"].eventos_activos()) == 2


def test_errores_se_explican_sin_agendar(entorno):
    texto = _texto(_agendar(entorno, clienta_id="", clienta_nombre=""))
    assert "Escribí el nombre de la clienta o elegila de la lista." in texto
    assert "sin guiones" in _texto(_agendar(entorno, clienta_id="", clienta_nombre="Ana - Juli"))
    assert "Escribí solo el nombre" in _texto(_agendar(entorno, clienta_id="", clienta_nombre="Mica 1122334455"))
    assert _agendar(entorno, inicio="").status_code == 422
    assert entorno["servicio"].eventos_activos() == []


def test_agendar_con_el_nombre_sin_cargar_a_la_clienta(entorno):
    respuesta = _agendar(entorno, clienta_id="", clienta_nombre="mica")
    assert respuesta.status_code == 302
    [evento] = entorno["servicio"].eventos_activos()
    assert evento["summary"] == "Mica - Lara"
    [g] = entorno["repo"].turnos_con_evento().values()
    assert g.turno.clienta_id is None and len(entorno["repo"].clientas()) == 1  # no se cargó ninguna clienta
    [v] = entorno["repo"].verificaciones()
    assert v.turno_ids == (g.turno.id,)
    texto = _texto(entorno["navegador"].get(respuesta.headers["Location"]))
    assert "Turno agendado: Mica con Lara" in texto and "Mica no está en Clientas: quedó en Verificación" in texto
    assert "clienta que no está en la lista" in texto and 'name="nombre" value="Mica"' in texto


def test_con_el_nombre_justo_de_una_clienta_es_ella(entorno):
    assert _agendar(entorno, clienta_id="", clienta_nombre="ana ruiz").status_code == 302
    [g] = entorno["repo"].turnos_con_evento().values()
    assert g.turno.clienta_id == entorno["ana"].id and entorno["repo"].verificaciones() == []
    guardar_clienta(entorno["repo"].conexion, nombre="Ana", apellido="Ruiz", telefono=None)  # otra Ana Ruiz
    texto = _texto(_agendar(entorno, clienta_id="", clienta_nombre="Ana Ruiz", inicio="12:00"))
    assert "Hay 2 clientas que se llaman Ana Ruiz: elegí la que es de la lista" in texto


def test_en_solo_lectura_se_ve_pero_no_se_agenda(entorno):
    datos = {**CONFIG, "modo_solo_lectura": True}
    entorno["ruta"].write_text(json.dumps(datos), encoding="utf-8")
    assert "modo solo lectura" in _texto(entorno["navegador"].get("/agenda"))


def test_alta_rapida_de_clienta(entorno):
    navegador = entorno["navegador"]
    r = navegador.post("/clientas/rapida", data={"nombre": "carla", "apellido": "gómez", "telefono": "11 5566 7788",
                                                  "csrf": _csrf(navegador)})
    assert r.status_code == 200 and r.get_json()["nombre"] == "Carla Gómez"
    r = navegador.post("/clientas/rapida", data={"nombre": "Otra", "apellido": "Persona", "telefono": "1122334455",
                                                  "csrf": _csrf(navegador)})
    assert r.status_code == 422 and r.get_json()["duplicada"]["nombre"] == "Ana Ruiz"
    assert navegador.post("/clientas/rapida", data={"nombre": "Sin", "apellido": "Token"}).status_code == 400
    r = navegador.post("/clientas/rapida", data={"nombre": "mica", "apellido": "", "csrf": _csrf(navegador)})
    assert r.status_code == 200 and r.get_json()["nombre"] == "Mica"  # sin apellido también
    assert 'Apellido <span class="opcional">(opcional)</span>' in _texto(navegador.get("/agenda"))


def test_el_panel_muestra_lo_que_hay_para_revisar(entorno):
    from turnos.modelos import MotivoVerificacion, Turno
    repo = entorno["repo"]
    repo.sincronizar_empleadas(cargar_config(entorno["ruta"]).empleadas)
    inicio = datetime.combine(FECHA, datetime.min.time(), tzinfo=TZ).replace(hour=12)
    g = repo.insertar_turno(Turno(inicio, inicio + timedelta(hours=1), empleada_id=1, evento_google_id="x1"),
                            "Pepa Pig", "4", "calendar")
    repo.crear_verificacion(MotivoVerificacion.NOMBRE_DESCONOCIDO, inicio, turno_ids=[g.turno.id], titulo_original="Pepa Pig")
    repo.commit()
    texto = _texto(entorno["navegador"].get("/agenda"))
    assert "clienta que no está en la lista" in texto and "Pepa Pig" in texto and "Ver en el día" in texto



def test_servicio_opcional_va_en_el_titulo(entorno):
    assert _agendar(entorno, servicio="  Uñas  ").status_code == 302
    [evento] = entorno["servicio"].eventos_activos()
    assert evento["summary"] == "Ana Ruiz - Uñas - Lara"
    assert "sin guiones" in _texto(_agendar(entorno, inicio="12:00", servicio="Uñas - pies"))


def test_turnos_con_dos_empleadas_desde_la_pantalla(entorno):
    lunes = FECHA + timedelta(days=(7 - FECHA.weekday()) % 7)  # Nati atiende los lunes de 14 a 19
    navegador = entorno["navegador"]
    r = navegador.get(f"/agenda/seguidos?a=1&da=60&b=2&db=90&fecha={lunes.isoformat()}").get_json()
    assert r["sugeridos"][0] == {"inicio_a": "13:00", "fin_a": "14:00", "inicio_b": "14:00", "fin_b": "15:30", "aviso": False}
    respuesta = navegador.post("/agenda/turno", data={
        "modo": "dos", "fecha": lunes.isoformat(), "clienta_id": str(entorno["ana"].id), "clienta_nombre": "Ana Ruiz",
        "a": "1", "da": "60", "b": "2", "db": "90", "inicio_a": "13:00", "csrf": _csrf(navegador)})
    assert respuesta.status_code == 302 and "resaltar=" in respuesta.headers["Location"]
    eventos = sorted(entorno["servicio"].eventos_activos(), key=lambda e: e["start"]["dateTime"])
    assert [e["summary"] for e in eventos] == ["Ana Ruiz - Lara", "Ana Ruiz - Nati"]
    texto = _texto(navegador.get(respuesta.headers["Location"]))
    assert "Turnos seguidos agendados: Ana Ruiz con Lara (13:00–14:00) y Nati (14:00–15:30)" in texto
    # Al tocar uno de los dos, el detalle dice con quién sigue (o con quién empezó).
    assert r'"grupo": "Nati 14:00\u201315:30"' in texto and r'"grupo": "Lara 13:00\u201314:00"' in texto


def test_cancelar_desde_la_vista_del_dia(entorno):
    navegador = entorno["navegador"]
    _agendar(entorno)
    [g] = entorno["repo"].turnos_con_evento().values()
    texto = _texto(navegador.get(f"/agenda?fecha={FECHA.isoformat()}"))
    assert f'data-turno="{g.turno.id}"' in texto and '"cancelable": true' in texto
    respuesta = navegador.post(f"/agenda/turno/{g.turno.id}/cancelar", data={"fecha": FECHA.isoformat(), "csrf": _csrf(navegador)})
    assert respuesta.status_code == 302
    assert entorno["servicio"].eventos_activos() == []
    assert "Se canceló el turno Ana Ruiz - Lara (Lara 10:00–11:00)." in _texto(navegador.get(respuesta.headers["Location"]))
    respuesta = navegador.post(f"/agenda/turno/{g.turno.id}/cancelar", data={"fecha": FECHA.isoformat(), "csrf": _csrf(navegador)})
    assert "ya estaba cancelado" in _texto(navegador.get(respuesta.headers["Location"]))
    assert navegador.post(f"/agenda/turno/{g.turno.id}/cancelar", data={}).status_code == 400  # sin token


def test_calendario_del_mes_y_detalle_de_turnos(entorno):
    texto = _texto(entorno["navegador"].get("/agenda"))
    assert 'id="mini-cal"' in texto and 'id="abrir-cal"' in texto and 'id="detalle-turno"' in texto
    assert 'data-modo="dos"' in texto


def test_simple_y_dos_juntos_y_zoom_con_botones(entorno):
    texto = _texto(entorno["navegador"].get("/agenda"))
    assert ">Simple</button>" in texto and ">Dos juntos</button>" in texto and "2 empleadas" not in texto
    assert 'id="dia-scroll"' in texto and 'id="zoom-mas"' in texto and "Compacto" not in texto
    assert '"ultimo_turno": "18:30"' in texto


def test_al_cambiar_de_dia_se_conserva_lo_elegido(entorno):
    url = (f"/agenda?fecha={FECHA.isoformat()}&clienta_id={entorno['ana'].id}&servicio=U%C3%B1as&empleada=1&dur=60"
           "&inicio=15:00&manual=1&otra=nada")
    texto = _texto(entorno["navegador"].get(url))
    datos = json.loads(texto.split('<script id="datos-agenda" type="application/json">')[1].split("</script>")[0])
    assert datos["seleccion"] == {"clienta_id": str(entorno["ana"].id), "servicio": "Uñas", "empleada": "1",
                                  "dur": "60", "inicio": "15:00", "manual": "1"}
    assert 'value="Uñas"' in texto
    texto = _texto(entorno["navegador"].get(f"/agenda?fecha={FECHA.isoformat()}&modo=dos&a=1&da=60&b=2&db=90&inicio_a=13:00"))
    assert '"modo": "dos"' in texto and '"inicio_a": "13:00"' in texto


# --- Panel de Verificación: agregar la clienta, elegir otra o ignorar (RF16) ----------------


def _pendiente(entorno, titulo: str = "Bea Sosa - Lara", dia: date = FECHA, motivo=None):
    from turnos.modelos import MotivoVerificacion, Turno
    repo = entorno["repo"]
    repo.sincronizar_empleadas(cargar_config(entorno["ruta"]).empleadas)
    inicio = datetime.combine(dia, datetime.min.time(), tzinfo=TZ).replace(hour=12)
    fin = inicio + timedelta(hours=1)
    evento = entorno["servicio"].agregar_evento(summary=titulo, colorId="4", start={"dateTime": inicio.isoformat()},
                                                end={"dateTime": fin.isoformat()})
    g = repo.insertar_turno(Turno(inicio, fin, empleada_id=1, evento_google_id=evento["id"]), titulo, "4", "calendar")
    v = repo.crear_verificacion(motivo or MotivoVerificacion.NOMBRE_DESCONOCIDO, inicio, turno_ids=[g.turno.id],
                                titulo_original=titulo)
    repo.commit()
    return v, evento["id"]


def _volver() -> str:
    return f"/agenda?fecha={FECHA.isoformat()}&empleada=1&dur=60&inicio=10:00#vista-dia"


def test_el_panel_ofrece_agregar_elegir_o_ignorar(entorno):
    v, _ = _pendiente(entorno)
    texto = _texto(entorno["navegador"].get("/agenda"))
    assert "Agregar clienta" in texto and "Es otra clienta" in texto and "Ignorar" in texto
    assert f'action="/verificacion/{v.id}/clienta-nueva"' in texto
    assert 'name="nombre" value="Bea"' in texto and 'name="apellido" value="Sosa"' in texto


def test_agregar_la_clienta_desde_el_panel(entorno):
    v, evento = _pendiente(entorno)
    navegador = entorno["navegador"]
    respuesta = navegador.post(f"/verificacion/{v.id}/clienta-nueva", data={
        "nombre": "beatriz", "apellido": "sosa", "telefono": "11 5566 7788", "pais": "AR", "volver": _volver(),
        "csrf": _csrf(navegador)})
    assert respuesta.status_code == 302 and respuesta.headers["Location"] == _volver()
    assert entorno["servicio"].eventos[evento]["summary"] == "Beatriz Sosa - Lara"
    texto = _texto(navegador.get(respuesta.headers["Location"]))
    assert "Se agregó a Beatriz Sosa y el turno del" in texto and "Nada para revisar." in texto
    assert '"inicio": "10:00"' in texto  # volvió con lo que estaba elegido arriba


def test_en_solo_lectura_se_puede_agregar_la_clienta_desde_el_panel(entorno):
    """En solo lectura, Verificación deja cargar la clienta (y elegir otra, dejar así o ignorar) sin tocar el
    Calendar; «Es un bloqueo» no, porque cambia el Calendar."""
    v, evento = _pendiente(entorno, titulo="Bea S - Lara")
    otro, _ = _pendiente(entorno, titulo="Señora Calle - Lara", dia=FECHA + timedelta(days=1))
    entorno["ruta"].write_text(json.dumps({**CONFIG, "modo_solo_lectura": True}), encoding="utf-8")
    navegador = entorno["navegador"]
    texto = _texto(navegador.get("/agenda"))
    assert "Agregar clienta" in texto and "Es otra clienta" in texto and "Dejar así" in texto and "Ignorar" in texto
    assert "se recuerda para el Pase al local" in texto and "Es un bloqueo" not in texto
    assert "(opcional, va en el título)" not in texto and f'action="/verificacion/{v.id}/ignorar"' in texto

    respuesta = navegador.post(f"/verificacion/{v.id}/clienta-nueva", data={
        "nombre": "Beatriz", "apellido": "Sosa", "telefono": "11 5566 7788", "pais": "AR", "observacion": "manos",
        "volver": _volver(), "csrf": _csrf(navegador)})
    assert respuesta.status_code == 302
    assert entorno["servicio"].eventos[evento]["summary"] == "Bea S - Lara"  # el Calendar no se tocó
    texto = _texto(navegador.get(respuesta.headers["Location"]))
    assert "Se agregó a Beatriz Sosa y el turno del" in texto and "el sistema lo recuerda para el Pase" in texto
    respuesta = navegador.post(f"/verificacion/{otro.id}/dejar", data={"volver": _volver(), "csrf": _csrf(navegador)})
    assert "El sistema lo recuerda para el Pase al local." in _texto(navegador.get(respuesta.headers["Location"]))
    assert set(entorno["repo"].decisiones_solo_lectura(datetime.now(TZ))) == {
        evento, *[g.turno.evento_google_id for g in entorno["repo"].turnos_entre(
            datetime.combine(FECHA + timedelta(days=1), time(0), tzinfo=TZ),
            datetime.combine(FECHA + timedelta(days=2), time(0), tzinfo=TZ))]}


def test_con_errores_vuelve_con_lo_escrito(entorno):
    v, _ = _pendiente(entorno)
    navegador = entorno["navegador"]
    respuesta = navegador.post(f"/verificacion/{v.id}/clienta-nueva", data={
        "nombre": "", "apellido": "Sosa", "telefono": "1122334455", "volver": _volver(), "csrf": _csrf(navegador)})
    texto = _texto(respuesta)
    assert respuesta.status_code == 422
    assert "Falta el nombre." in texto and "Ese teléfono ya es de Ana Ruiz." in texto
    assert 'value="1122334455"' in texto and "Es Ana Ruiz: vincular el turno a ella" in texto
    assert '"empleada": "1"' in texto  # lo elegido en la Agenda sigue
    assert len(entorno["repo"].clientas()) == 1


def test_elegir_otra_clienta_e_ignorar_desde_el_panel(entorno):
    v, evento = _pendiente(entorno, "Anita R - Lara")
    navegador = entorno["navegador"]
    respuesta = navegador.post(f"/verificacion/{v.id}/clienta", data={
        "clienta_id": str(entorno["ana"].id), "volver": "https://otra-pagina.com/", "csrf": _csrf(navegador)})
    assert respuesta.headers["Location"] == "/agenda#panel-verif"  # solo vuelve a la Agenda
    assert entorno["servicio"].eventos[evento]["summary"] == "Ana Ruiz - Lara"
    assert "quedó a nombre de Ana Ruiz" in _texto(navegador.get("/agenda"))

    otro, _ = _pendiente(entorno, "Comprar algodón - Lara")
    navegador.post(f"/verificacion/{otro.id}/ignorar", data={"volver": _volver(), "csrf": _csrf(navegador)})
    texto = _texto(navegador.get(_volver()))
    assert "quedó ignorado" in texto and "Nada para revisar." in texto
    respuesta = navegador.post(f"/verificacion/{otro.id}/ignorar", data={"volver": _volver(), "csrf": _csrf(navegador)})
    assert "ya se resolvió" in _texto(navegador.get(respuesta.headers["Location"]))


def test_lo_que_ya_paso_no_ofrece_pasar_a_bloqueo(entorno):
    # Pasar a bloqueo borra el evento original: con algo que ya pasó no se ofrece (y si llega, no se hace).
    navegador = entorno["navegador"]
    ayer = datetime.now(TZ).date() - timedelta(days=1)
    v, evento = _pendiente(entorno, "tengo médico - Lara", dia=ayer)
    texto = _texto(navegador.get("/agenda"))
    assert "Dejar así" in texto and "Ignorar" in texto and "Es un bloqueo" not in texto
    datos = {"empleada": "1", "todo_el_dia": "", "fecha": FECHA.isoformat(), "desde": "12:00", "hasta": "13:00",
             "fecha_hasta": "", "motivo": "Tengo médico", "volver": _volver(), "csrf": _csrf(navegador)}
    respuesta = navegador.post(f"/verificacion/{v.id}/bloqueo", data=datos)
    assert "lo que ya pasó no se borra del Calendar" in _texto(navegador.get(respuesta.headers["Location"]))
    assert entorno["servicio"].eventos[evento]["status"] == "confirmed"


def test_libre_fuera_de_horario_desde_el_panel(entorno):
    from turnos.modelos import BloqueLibre, MotivoVerificacion
    navegador, repo = entorno["navegador"], entorno["repo"]
    repo.sincronizar_empleadas(cargar_config(entorno["ruta"]).empleadas)
    ids = []
    for hora in (19, 20):  # después de su horario (hasta las 19): avisaron que se quedan
        inicio = datetime.combine(FECHA, datetime.min.time(), tzinfo=TZ).replace(hour=hora)
        evento = entorno["servicio"].agregar_evento(summary="Turno libre", colorId="4",
                                                    start={"dateTime": inicio.isoformat()},
                                                    end={"dateTime": (inicio + timedelta(hours=1)).isoformat()})
        repo.insertar_libre(BloqueLibre(1, inicio, inicio + timedelta(hours=1), evento_google_id=evento["id"]),
                            "Turno libre", "4")
        ids.append(repo.crear_verificacion(MotivoVerificacion.LIBRE_FUERA_DE_HORARIO, inicio, titulo_original="Turno libre",
                                           firma=f"libre_extra|{evento['id']}").id)
        ids.append(evento["id"])
    repo.commit()
    v_si, ev_si, v_borrar, ev_borrar = ids
    texto = _texto(navegador.get(_volver()))
    assert "LIBRE fuera de su horario" in texto and "normalmente no trabaja a esa hora" in texto
    assert texto.count("Sí, está libre") == 2 and 'class="verif-rapido"' in texto
    respuesta = navegador.post(f"/verificacion/{v_si}/libre-si", data={"volver": _volver(), "csrf": _csrf(navegador)})
    assert "el LIBRE" in _texto(navegador.get(respuesta.headers["Location"])) and \
        entorno["servicio"].eventos[ev_si]["status"] == "confirmed"
    respuesta = navegador.post(f"/verificacion/{v_borrar}/libre-borrar", data={"volver": _volver(), "csrf": _csrf(navegador)})
    assert "se borró el LIBRE" in _texto(navegador.get(respuesta.headers["Location"]))
    assert entorno["servicio"].eventos[ev_borrar]["status"] == "cancelled"
    assert "Nada para revisar." in _texto(navegador.get(_volver()))


def test_en_3_semanas_solo_desde_hoy(entorno):
    hoy = datetime.now(TZ).date()
    texto = _texto(entorno["navegador"].get("/agenda"))
    en_3 = (hoy + timedelta(weeks=3)).isoformat()
    assert f'data-fecha="{en_3}"' in texto and ">En 3 semanas</a>" in texto and "Volver a hoy" not in texto
    texto = _texto(entorno["navegador"].get(f"/agenda?fecha={en_3}"))
    assert "Volver a hoy" in texto and "En 3 semanas" not in texto


def test_mas_al_lado_de_la_clienta_y_dar_turno_desde_clientas(entorno):
    texto = _texto(entorno["navegador"].get("/agenda"))
    assert 'id="mas-clienta"' in texto and 'aria-label="Agregar una clienta nueva"' in texto
    ana = entorno["ana"]
    texto = _texto(entorno["navegador"].get(f"/clientas?resaltar={ana.id}"))
    assert f'href="/agenda?clienta_id={ana.id}"' in texto and "Darle un turno" in texto
    assert '"clienta_id": "%d"' % ana.id in _texto(entorno["navegador"].get(f"/agenda?clienta_id={ana.id}"))


def test_dejar_asi_y_pasar_a_bloqueo_desde_el_panel(entorno):
    navegador = entorno["navegador"]
    v, _ = _pendiente(entorno, "Señora de la calle - Lara")
    texto = _texto(navegador.get("/agenda"))
    assert "Dejar así" in texto and "Es un bloqueo" in texto and 'name="motivo" value="Señora de la calle"' in texto
    respuesta = navegador.post(f"/verificacion/{v.id}/dejar", data={"volver": _volver(), "csrf": _csrf(navegador)})
    assert "queda como turno, sin cargar a la clienta" in _texto(navegador.get(respuesta.headers["Location"]))

    otro, evento = _pendiente(entorno, "tengo médico - Lara")
    datos = {"empleada": "1", "todo_el_dia": "", "fecha": FECHA.isoformat(), "desde": "13:00", "hasta": "12:00",
             "fecha_hasta": "", "motivo": "Tengo médico", "volver": _volver(), "csrf": _csrf(navegador)}
    respuesta = navegador.post(f"/verificacion/{otro.id}/bloqueo", data=datos)
    texto = _texto(respuesta)
    assert respuesta.status_code == 422 and "La hora de fin tiene que ser después de la de inicio." in texto
    assert 'value="13:00"' in texto and '"empleada": "1"' in texto  # vuelve con lo escrito y lo elegido arriba
    respuesta = navegador.post(f"/verificacion/{otro.id}/bloqueo", data={**datos, "hasta": "15:00"})
    assert respuesta.status_code == 302
    assert entorno["servicio"].eventos[evento]["status"] == "cancelled"
    [bloqueo] = [x for x in entorno["servicio"].eventos_activos() if x["summary"].startswith("NO DISPONIBLE")]
    assert bloqueo["summary"] == "NO DISPONIBLE - Tengo médico - Lara"
    texto = _texto(navegador.get(respuesta.headers["Location"]))
    assert "quedó el bloqueo «NO DISPONIBLE - Tengo médico - Lara»" in texto and "Nada para revisar." in texto


# --- Cambiar un turno: tocarlo en la vista del día y «Editar» --------------------------------


def _datos_de_la_pagina(texto: str) -> dict:
    inicio = texto.index('<script id="datos-agenda" type="application/json">') + len('<script id="datos-agenda" type="application/json">')
    return json.loads(texto[inicio:texto.index("</script>", inicio)])


def _agendado(entorno, **campos):
    assert _agendar(entorno, **campos).status_code == 302
    return next(iter(entorno["repo"].turnos_con_evento().values()))


def test_tocar_un_turno_lleva_a_cambiarlo_con_lo_que_tiene(entorno):
    g = _agendado(entorno, servicio="manos")
    datos = _datos_de_la_pagina(_texto(entorno["navegador"].get(f"/agenda?fecha={FECHA.isoformat()}")))
    url = datos["turnos"][str(g.turno.id)]["editar"]
    assert url == f"/agenda?fecha={FECHA.isoformat()}&editar={g.turno.id}"

    texto = _texto(entorno["navegador"].get(url))
    assert "Cambiando el turno «Ana Ruiz - manos - Lara»" in texto and "Salir sin cambiar" in texto
    assert f'action="/agenda/turno/{g.turno.id}/editar"' in texto and "Guardar cambios" in texto
    assert "evento turno" in texto and " editado" in texto  # el lugar de antes se ve marcado
    datos = _datos_de_la_pagina(texto)
    assert datos["editando"] == g.turno.id
    assert datos["seleccion"] == {"clienta_id": str(entorno["ana"].id), "clienta_nombre": "Ana Ruiz", "servicio": "manos",
                                  "texto_previo": "", "empleada": "1", "dur": "60", "inicio": "10:00",
                                  "manual": "", "modo": "uno"}


def test_guardar_los_cambios_del_turno(entorno):
    g = _agendado(entorno)
    datos = {"fecha": FECHA.isoformat(), "clienta_id": str(entorno["ana"].id), "clienta_nombre": "Ana Ruiz",
             "empleada": "1", "dur": "90", "inicio": "11:00", "servicio": "manos", "csrf": _csrf(entorno["navegador"])}
    respuesta = entorno["navegador"].post(f"/agenda/turno/{g.turno.id}/editar", data=datos)
    assert respuesta.status_code == 302 and f"resaltar={g.turno.id}" in respuesta.headers["Location"]
    [evento] = entorno["servicio"].eventos_activos()
    assert evento["summary"] == "Ana Ruiz - manos - Lara" and evento["start"]["dateTime"][11:16] == "11:00"
    assert evento["end"]["dateTime"][11:16] == "12:30"
    texto = _texto(entorno["navegador"].get(respuesta.headers["Location"]))
    assert "Turno cambiado: Ana Ruiz con Lara" in texto and "de 11:00 a 12:30" in texto
    assert "En el Calendar dice «Ana Ruiz - manos - Lara»" in texto


def test_cambiar_con_avisos_pide_guardar_igual(entorno):
    g = _agendado(entorno)
    _agendar(entorno, inicio="12:00")
    datos = {"fecha": FECHA.isoformat(), "clienta_id": str(entorno["ana"].id), "empleada": "1", "dur": "60",
             "inicio": "11:30", "manual": "1", "csrf": _csrf(entorno["navegador"])}
    respuesta = entorno["navegador"].post(f"/agenda/turno/{g.turno.id}/editar", data=datos)
    texto = _texto(respuesta)
    assert respuesta.status_code == 409 and "Antes de guardar, revisá esto:" in texto and "Guardar igual" in texto
    assert "se pisan 30 min, de 12:00 a 12:30" in texto and "Cambiando el turno" in texto
    assert entorno["repo"].obtener_turno(g.turno.id).turno.inicio.hour == 10
    datos["confirmar"] = "1"
    assert entorno["navegador"].post(f"/agenda/turno/{g.turno.id}/editar", data=datos).status_code == 302
    assert entorno["repo"].obtener_turno(g.turno.id).turno.inicio.strftime("%H:%M") == "11:30"


def test_los_horarios_no_cuentan_el_turno_que_se_cambia(entorno):
    g = _agendado(entorno)
    url = f"/agenda/horarios?empleada=1&fecha={FECHA.isoformat()}&dur=60"
    sin = entorno["navegador"].get(url).get_json()
    con = entorno["navegador"].get(f"{url}&excluir={g.turno.id}").get_json()
    assert "10:00" not in {o["inicio"] for o in sin["sugeridos"] + sin["otros"]}
    assert "10:00" in {o["inicio"] for o in con["sugeridos"] + con["otros"]}


def test_un_turno_que_ya_paso_no_se_cambia(entorno):
    from turnos.modelos import Turno
    ayer = datetime.now(TZ).replace(microsecond=0) - timedelta(days=1)
    entorno["repo"].sincronizar_empleadas(cargar_config(entorno["ruta"]).empleadas)
    g = entorno["repo"].insertar_turno(Turno(ayer, ayer + timedelta(hours=1), clienta_id=entorno["ana"].id, empleada_id=1,
                                             evento_google_id="viejo"), "Ana Ruiz - Lara", "4", "sistema")
    entorno["repo"].commit()
    texto = _texto(entorno["navegador"].get(f"/agenda?editar={g.turno.id}"))
    assert "Ese turno ya pasó: no se cambia desde el sistema." in texto and "Cambiando el turno" not in texto
    respuesta = entorno["navegador"].post(f"/agenda/turno/{g.turno.id}/editar", data={
        "fecha": FECHA.isoformat(), "clienta_id": str(entorno["ana"].id), "empleada": "1", "dur": "60", "inicio": "10:00",
        "csrf": _csrf(entorno["navegador"])})
    assert respuesta.status_code == 302 and entorno["repo"].obtener_turno(g.turno.id).turno.inicio == ayer


def test_el_panel_ofrece_la_observacion_del_turno(entorno):
    v, evento = _pendiente(entorno, titulo="Jorgelina Lopez manos")
    texto = _texto(entorno["navegador"].get("/agenda"))
    assert 'name="nombre" value="Jorgelina"' in texto and 'name="apellido" value="Lopez"' in texto
    assert texto.count('name="observacion"') == 2 and 'value="manos"' in texto  # al agregarla y al elegir otra
    respuesta = entorno["navegador"].post(f"/verificacion/{v.id}/clienta-nueva", data={
        "nombre": "Jorgelina", "apellido": "Lopez", "telefono": "", "pais": "AR", "observacion": "manos",
        "volver": _volver(), "csrf": _csrf(entorno["navegador"])})
    assert respuesta.status_code == 302
    assert entorno["servicio"].eventos[evento]["summary"] == "Jorgelina Lopez - manos - Lara"


def test_una_observacion_invalida_en_el_panel_se_marca_en_el_formulario(entorno):
    v, _ = _pendiente(entorno)
    respuesta = entorno["navegador"].post(f"/verificacion/{v.id}/clienta-nueva", data={
        "nombre": "Bea", "apellido": "Sosa", "telefono": "", "pais": "AR", "observacion": "manos - pies",
        "volver": _volver(), "csrf": _csrf(entorno["navegador"])})
    texto = _texto(respuesta)
    assert respuesta.status_code == 422 and "La observación va sin guiones" in texto
    assert 'value="manos - pies"' in texto and 'aria-invalid="true"' in texto
    assert len(entorno["repo"].clientas()) == 1  # no se creó


def test_es_ella_guarda_el_telefono_que_trae_el_turno(entorno):
    from turnos.modelos import MotivoVerificacion
    julieta = guardar_clienta(entorno["repo"].conexion, nombre="Julieta", apellido="Martínez", telefono=None)
    v, evento = _pendiente(entorno, titulo="Julieta Martinez 1144455676", motivo=MotivoVerificacion.TELEFONO_NUEVO)
    texto = _texto(entorno["navegador"].get("/agenda"))
    assert "teléfono que no está en su ficha" in texto
    assert "<b>Julieta Martínez</b> ya está en la lista sin teléfono, y el turno trae el +54 9 11 4445-5676." in texto
    assert "Es ella: guardar el teléfono" in texto
    respuesta = entorno["navegador"].post(f"/verificacion/{v.id}/clienta", data={
        "clienta_id": str(julieta.id), "reemplazar_telefono": "1", "observacion": "", "volver": _volver(),
        "csrf": _csrf(entorno["navegador"])})
    assert respuesta.status_code == 302
    assert entorno["servicio"].eventos[evento]["summary"] == "Julieta Martínez - Lara"
    texto = _texto(entorno["navegador"].get(respuesta.headers["Location"]))
    assert "Se guardó el teléfono del turno en su ficha." in texto
    from turnos.clientas import obtener_clienta
    assert obtener_clienta(entorno["repo"].conexion, julieta.id).telefono == "5491144455676"


# --- Verificación: pendientes de turnos (empleada, encimados) --------------------------------


def _sync(entorno):
    from turnos.sincronizacion import Sincronizador
    cliente = ClienteCalendar(entorno["servicio"], "cal-prueba", TZ, solo_lectura=False)
    return Sincronizador(entorno["repo"], cliente, cargar_config(entorno["ruta"])).sincronizar()


def _a_mano(entorno, titulo: str, desde: str, hasta: str, color: str | None = "4") -> str:
    def instante(hhmm: str) -> str:
        return datetime.combine(FECHA, datetime.strptime(hhmm, "%H:%M").time(), tzinfo=TZ).isoformat()
    campos = {"summary": titulo, "start": {"dateTime": instante(desde)}, "end": {"dateTime": instante(hasta)}}
    if color:
        campos["colorId"] = color
    return entorno["servicio"].agregar_evento(**campos)["id"]


def test_de_quien_es_desde_el_panel(entorno):
    evento = _a_mano(entorno, "Ana Ruiz - Nati", "12:00", "13:00", color="4")  # color de Lara, título de Nati
    _sync(entorno)
    [v] = entorno["repo"].verificaciones()
    texto = _texto(entorno["navegador"].get(f"/agenda?fecha={FECHA.isoformat()}"))
    assert "No queda claro si es de Lara o de Nati." in texto and "¿De quién es?" in texto
    assert texto.count(f'action="/verificacion/{v.id}/empleada"') == 2 and "Otra: cambiar turno" in texto

    navegador = entorno["navegador"]
    if FECHA.weekday() != 0:  # Nati trabaja solo los lunes: elegirla pide confirmar cambiando el turno
        respuesta = navegador.post(f"/verificacion/{v.id}/empleada", data={"empleada_id": "2", "volver": _volver(),
                                                                         "csrf": _csrf(navegador)})
        texto = _texto(respuesta)
        assert respuesta.status_code == 409 and "Cambiando el turno «Ana Ruiz - Nati»" in texto
        assert "Nati no trabaja los" in texto and "Guardar igual" in texto
    respuesta = navegador.post(f"/verificacion/{v.id}/empleada", data={"empleada_id": "1", "volver": _volver(),
                                                                     "csrf": _csrf(navegador)})
    assert respuesta.status_code == 302 and entorno["servicio"].eventos[evento]["summary"] == "Ana Ruiz - Lara"
    assert "quedó con Lara" in _texto(navegador.get(respuesta.headers["Location"]))
    assert entorno["repo"].verificaciones() == []


def test_turnos_encimados_en_el_panel(entorno):
    _a_mano(entorno, "Ana Ruiz - Lara", "12:00", "13:00")
    _a_mano(entorno, "Bea Sosa - Lara", "12:30", "13:30")
    _sync(entorno)
    from turnos.modelos import MotivoVerificacion
    [v] = entorno["repo"].verificaciones(motivo=MotivoVerificacion.TURNOS_SUPERPUESTOS)
    texto = _texto(entorno["navegador"].get(f"/agenda?fecha={FECHA.isoformat()}"))
    assert "Se pisan 30 min, de 12:30 a 13:00." in texto and texto.count("&amp;editar=") >= 2
    assert f'action="/verificacion/{v.id}/cancelar"' in texto and f'action="/verificacion/{v.id}/dejar-turnos"' in texto
    respuesta = entorno["navegador"].post(f"/verificacion/{v.id}/dejar-turnos", data={
        "volver": _volver(), "csrf": _csrf(entorno["navegador"])})
    assert respuesta.status_code == 302
    assert entorno["repo"].verificaciones(motivo=MotivoVerificacion.TURNOS_SUPERPUESTOS) == []
    assert "los turnos quedan como están" in _texto(entorno["navegador"].get(respuesta.headers["Location"]))


# --- Importar clientas del Calendar y LIBRE para adelante ------------------------------------


def test_importar_clientas_del_calendar(entorno):
    import io
    from turnos.proceso_sync import CLAVE_PEDIDO
    navegador = entorno["navegador"]
    assert 'href="/clientas/importar"' in _texto(navegador.get("/clientas"))
    texto = _texto(navegador.get("/clientas/importar"))
    assert "Importar clientas del Calendar" in texto and "Buscar clientas" in texto
    assert '<option value="1" selected>1 mes</option>' in texto and '<option value="6">6 meses</option>' in texto
    hace_una_semana = datetime.now(TZ).date() - timedelta(days=7)
    inicio = datetime.combine(hace_una_semana, datetime.min.time(), tzinfo=TZ).replace(hour=12)
    for titulo, desde in (("Bea Sosa - Lara", inicio), ("Cami Díaz - Lara", inicio + timedelta(days=9))):
        entorno["servicio"].agregar_evento(summary=titulo, colorId="4", start={"dateTime": desde.isoformat()},
                                           end={"dateTime": (desde + timedelta(hours=1)).isoformat()})
    vcf = b"BEGIN:VCARD\nVERSION:3.0\nFN:Bea Sosa\nTEL:11 5566 7788\nEND:VCARD\n"
    respuesta = navegador.post("/clientas/importar", data={
        "meses": "1", "futuras": "1", "contactos": (io.BytesIO(vcf), "contactos.vcf"), "csrf": _csrf(navegador)},
        content_type="multipart/form-data")
    texto = _texto(respuesta)
    assert respuesta.status_code == 200 and "2 clientas que no están en la lista" in texto
    assert 'name="f0-nombre" value="Bea"' in texto and 'value="+54 9 11 5566-7788"' in texto
    assert "teléfono de la lista de contactos" in texto and "Agregar las elegidas" in texto

    filas = {"total": "2", "f0-elegida": "1", "f0-nombre": "Bea", "f0-apellido": "Sosa", "f0-telefono": "+54 9 11 5566-7788",
             "f1-elegida": "1", "f1-nombre": "Cami", "f1-apellido": "Díaz", "f1-telefono": "15 4445",
             "csrf": _csrf(navegador)}
    respuesta = navegador.post("/clientas/importar/guardar", data=filas)
    assert respuesta.status_code == 422 and "característica" in _texto(respuesta)
    assert len(entorno["repo"].clientas()) == 1  # no se agregó ninguna
    filas["f1-telefono"] = ""
    respuesta = navegador.post("/clientas/importar/guardar", data=filas)
    assert respuesta.status_code == 302 and respuesta.headers["Location"] == "/clientas"
    assert {c.nombre_completo for c in entorno["repo"].clientas()} == {"Ana Ruiz", "Bea Sosa", "Cami Díaz"}
    assert entorno["repo"].leer_estado(CLAVE_PEDIDO)  # la sincronización vincula sus turnos enseguida
    assert "se agregaron 2 clientas" in _texto(navegador.get("/clientas"))


def test_importar_contactos_sin_turnos(entorno):
    """Los contactos de la lista que no están en los turnos van aparte, sin tildar, y se agregan los elegidos."""
    import io
    navegador = entorno["navegador"]
    desde = datetime.combine(datetime.now(TZ).date() - timedelta(days=3), time(12), tzinfo=TZ)
    entorno["servicio"].agregar_evento(summary="Bea Sosa - Lara", colorId="4", start={"dateTime": desde.isoformat()},
                                       end={"dateTime": (desde + timedelta(hours=1)).isoformat()})
    vcf = ("BEGIN:VCARD\nVERSION:3.0\nFN:Zoe Paz 💅\nitem1.TEL;type=pref:11 6666 5555\nEND:VCARD\n"
           "BEGIN:VCARD\nVERSION:3.0\nFN:Ana Ruiz\nTEL:11 2233 4455\nEND:VCARD\n")  # Ana ya está en la lista
    texto = _texto(navegador.post("/clientas/importar", data={
        "meses": "1", "futuras": "1", "csrf": _csrf(navegador),
        "contactos": (io.BytesIO(vcf.encode("utf-8")), "iCloud vCards.vcf")}, content_type="multipart/form-data"))
    assert 'name="f0-nombre" value="Bea"' in texto and 'name="f0-elegida" value="1" checked' in texto
    assert "De la lista de contactos" in texto and "(1)" in texto and "van abajo, sin tildar" in texto
    assert 'name="f1-contacto" value="1"' in texto and 'name="f1-nombre" value="Zoe"' in texto
    assert 'name="f1-elegida" value="1" checked' not in texto and "En contactos: «Zoe Paz 💅»" in texto
    assert 'id="buscar-contactos"' in texto and 'name="total" value="2"' in texto
    assert "Ana Ruiz" not in texto.split("De la lista de contactos")[1]

    filas = {"total": "2", "resumen": "Leí 1 turno", "csrf": _csrf(navegador),
             "f0-nombre": "Bea", "f0-apellido": "Sosa", "f0-telefono": "",
             "f1-contacto": "1", "f1-elegida": "1", "f1-nombre": "Zoe", "f1-apellido": "Paz", "f1-telefono": "15 4445",
             "f1-info": "En contactos: «Zoe Paz 💅»"}
    respuesta = navegador.post("/clientas/importar/guardar", data=filas)
    texto = _texto(respuesta)
    assert respuesta.status_code == 422 and "característica" in texto
    # Al volver con el error, cada fila sigue en su grupo y con lo que se había elegido.
    contactos = texto.split("De la lista de contactos")[1]
    assert 'name="f1-nombre" value="Zoe"' in contactos and 'name="f1-elegida" value="1" checked' in contactos
    assert 'name="f0-nombre" value="Bea"' in texto.split("De la lista de contactos")[0]
    filas["f1-telefono"] = "+54 9 11 6666-5555"
    respuesta = navegador.post("/clientas/importar/guardar", data=filas)
    assert respuesta.status_code == 302
    assert {c.nombre_completo: c.telefono for c in entorno["repo"].clientas()} == {"Ana Ruiz": "5491122334455",
                                                                                   "Zoe Paz": "5491166665555"}


def test_la_revision_acepta_listas_largas(entorno):
    """Con miles de contactos el formulario de la revisión pasa los 500 KB: tiene que llegar entero (Werkzeug corta
    los campos de los formularios con archivos, no los comunes como este)."""
    navegador = entorno["navegador"]
    filas = {"total": "4000", "resumen": "", "csrf": _csrf(navegador)}
    for i in range(4000):
        filas.update({f"f{i}-contacto": "1", f"f{i}-nombre": f"Contacto {i}", f"f{i}-apellido": "De la Lista Larga",
                      f"f{i}-telefono": "+54 9 11 6666-5555", f"f{i}-clienta_id": "", f"f{i}-ejemplo": "",
                      f"f{i}-nota": "Revisá qué va en nombre y qué en apellido.",
                      f"f{i}-info": "En contactos: «…»"})
    respuesta = navegador.post("/clientas/importar/guardar", data=filas)
    assert respuesta.request.content_length > 500_000
    assert respuesta.status_code == 422 and "No elegiste ninguna clienta." in _texto(respuesta)


def test_un_archivo_de_contactos_que_no_sirve_se_explica(entorno):
    import io
    respuesta = entorno["navegador"].post("/clientas/importar", data={
        "meses": "1", "contactos": (io.BytesIO(b"PK"), "lista.xlsx"), "csrf": _csrf(entorno["navegador"])},
        content_type="multipart/form-data")
    assert respuesta.status_code == 422 and "guardala como CSV" in _texto(respuesta)


def test_los_libre_van_siempre_hasta_dentro_de_dos_meses(entorno):
    # Ya no se elige en la pantalla: son 9 semanas. La clave de antes en config.json (6) se ignora y se saca.
    datos = json.loads(entorno["ruta"].read_text(encoding="utf-8"))
    datos.pop("semanas_de_libre", None)
    datos["semanas_libre_adelante"] = 6
    entorno["ruta"].write_text(json.dumps(datos), encoding="utf-8")
    assert cargar_config(entorno["ruta"]).semanas_libre_adelante == 9
    navegador = entorno["navegador"]
    texto = _texto(navegador.get("/nosotras/avanzados"))
    assert "LIBRE en el Calendar" not in texto and "hasta dentro de 2 meses" in texto
    assert navegador.post("/nosotras/libres-adelante", data={"semanas": "4", "csrf": _csrf(navegador)}).status_code == 404
    assert "hasta dentro de 2 meses" in _texto(navegador.get("/clientas/importar"))
    navegador.post("/nosotras/horario", data={"csrf": _csrf(navegador), **{f"no_abre_{i}": "1" for i in range(6)},
                                              "abre_6": "9", "cierra_6": "13", "ultimo_6": "12"})
    guardado = json.loads(entorno["ruta"].read_text(encoding="utf-8"))
    assert "semanas_libre_adelante" not in guardado and "semanas_de_libre" not in guardado


def test_agendar_un_turno_que_pidio_otra_persona(entorno):
    texto = _texto(entorno["navegador"].get(f"/agenda?fecha={FECHA.isoformat()}"))
    assert 'name="texto_previo"' in texto and "Lo pidió otra persona" in texto
    respuesta = _agendar(entorno, texto_previo="viole")
    assert respuesta.status_code == 302
    [evento] = entorno["servicio"].eventos_activos()
    assert evento["summary"] == "viole Ana Ruiz - Lara"
    [g] = entorno["repo"].turnos_con_evento().values()
    assert g.turno.clienta_id == entorno["ana"].id
    assert "Turno agendado: viole Ana Ruiz con Lara" in _texto(entorno["navegador"].get(respuesta.headers["Location"]))
    # Al tocar «Editar» se precarga el texto, y se puede sacar
    texto = _texto(entorno["navegador"].get(f"/agenda?fecha={FECHA.isoformat()}&editar={g.turno.id}"))
    assert 'value="viole"' in texto and "<details class=\"otra-persona\" open>" in texto


def test_para_otra_persona_sin_clienta_de_la_lista_no_agenda(entorno):
    respuesta = _agendar(entorno, texto_previo="viole", clienta_id="", clienta_nombre="Vero Rossi")
    assert respuesta.status_code == 422
    assert "elegí de la lista a quien lo pidió" in _texto(respuesta)
    assert entorno["servicio"].eventos_activos() == []


def test_se_cancela_a_mano_un_turno_que_ya_paso_solo_confirmando(entorno):
    from turnos.modelos import Turno
    ayer = datetime.now(TZ).replace(microsecond=0) - timedelta(days=1)
    entorno["repo"].sincronizar_empleadas(cargar_config(entorno["ruta"]).empleadas)
    entorno["servicio"].agregar_evento(id="viejo", summary="Ana Ruiz - Lara", colorId="4",
                                       start={"dateTime": ayer.isoformat()},
                                       end={"dateTime": (ayer + timedelta(hours=1)).isoformat()})
    turno = Turno(ayer, ayer + timedelta(hours=1), clienta_id=entorno["ana"].id, empleada_id=1,
                  evento_google_id="viejo")
    g = entorno["repo"].insertar_turno(turno, "Ana Ruiz - Lara", "4", "sistema")
    entorno["repo"].commit()
    navegador, fecha = entorno["navegador"], ayer.date().isoformat()
    texto = _texto(navegador.get(f"/agenda?fecha={fecha}"))
    assert '"cancelable": true' in texto and '"terminado": true' in texto and '"pasado": true' in texto
    # Sin confirmar no pasa nada
    r = navegador.post(f"/agenda/turno/{g.turno.id}/cancelar", data={"fecha": fecha, "csrf": _csrf(navegador)})
    assert r.status_code == 302 and entorno["repo"].obtener_turno(g.turno.id).turno.estado.value == "activo"
    assert "Ese turno ya empezó: confirmá que querés cancelarlo." in _texto(navegador.get(r.headers["Location"]))
    # Confirmando, se borra del Calendar
    datos = {"fecha": fecha, "pasado": "1", "csrf": _csrf(navegador)}
    r = navegador.post(f"/agenda/turno/{g.turno.id}/cancelar", data=datos)
    assert r.status_code == 302 and entorno["repo"].obtener_turno(g.turno.id).turno.estado.value == "cancelado"
    assert entorno["servicio"].eventos["viejo"]["status"] == "cancelled"


def test_un_turno_que_ya_empezo_se_edita_desde_la_pantalla(entorno):
    """La clienta se queda más: con la misma hora de inicio se le alarga el turno."""
    from turnos.modelos import Turno
    inicio = datetime.now(TZ).replace(second=0, microsecond=0) - timedelta(minutes=10)
    entorno["repo"].sincronizar_empleadas(cargar_config(entorno["ruta"]).empleadas)
    entorno["servicio"].agregar_evento(id="encurso", summary="Ana Ruiz - Lara", colorId="4",
                                       start={"dateTime": inicio.isoformat()},
                                       end={"dateTime": (inicio + timedelta(hours=1)).isoformat()})
    turno = Turno(inicio, inicio + timedelta(hours=1), clienta_id=entorno["ana"].id, empleada_id=1,
                  evento_google_id="encurso")
    g = entorno["repo"].insertar_turno(turno, "Ana Ruiz - Lara", "4", "sistema")
    entorno["repo"].commit()
    navegador = entorno["navegador"]
    assert "Cambiando el turno «Ana Ruiz - Lara»" in _texto(navegador.get(f"/agenda?editar={g.turno.id}"))
    r = navegador.post(f"/agenda/turno/{g.turno.id}/editar", data={
        "fecha": inicio.date().isoformat(), "clienta_id": str(entorno["ana"].id), "empleada": "1", "dur": "90",
        "inicio": f"{inicio:%H:%M}", "manual": "1", "confirmar": "1", "csrf": _csrf(navegador)})
    assert r.status_code == 302
    assert entorno["repo"].obtener_turno(g.turno.id).turno.fin == inicio + timedelta(minutes=90)


def test_el_filtro_por_empleada_tambien_oculta_los_turnos_cortos():
    """Un turno de menos de 45 min lleva .corto (display: flex), que le ganaba a .oculto: con el filtro de una
    empleada se seguían viendo los turnos cortos y los huecos de las demás."""
    css = (Path(__file__).resolve().parents[1] / "turnos" / "web" / "static" / "estilos.css").read_text("utf-8")
    assert re.search(r"\.evento\.oculto\s*\{\s*display:\s*none\s*!important", css)
