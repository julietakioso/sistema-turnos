"""Invitar a volver (Clientas): las que hace más de un mes que no vienen y no tienen turno agendado."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, time, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

import pytest

from turnos.base_datos import conectar
from turnos.clientas import guardar_clienta
from turnos.config import cargar_config, cargar_config_desde_dict, guardar_config
from turnos.modelos import DESCUENTO_VOLVER, MENSAJE_VOLVER, EstadoTurno, Turno
from turnos.repositorio import ORIGEN_CALENDAR, Repositorio
from turnos.volver import (
    DescuentoInvalidoError,
    MensajeInvalidoError,
    anotar,
    armar_mensaje,
    desmarcar,
    leer_descuento,
    leer_mensaje_volver,
    para_volver,
    pendientes,
    proximos_turnos,
    turnos_de_la_clienta,
)
from turnos.web import crear_app

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
AHORA = datetime(2026, 12, 10, 16, 0, tzinfo=TZ)
LARA = "4"
DATOS_CONFIG = {
    "zona_horaria": "America/Argentina/Buenos_Aires", "fecha_implementacion": "2026-01-01",
    "modo_solo_lectura": False, "calendario_id": "cal-prueba", "password_local": "clave",
    "empleadas": [{"id": 1, "nombre": "Lara", "color_id": LARA, "bloque_habitual_min": 60,
                   "horarios_por_dia": {"lunes": {"inicio": "09:00", "fin": "19:00"}}}],
}
CONFIG = cargar_config_desde_dict(DATOS_CONFIG)


@pytest.fixture
def repo(tmp_path):
    r = Repositorio(conectar(tmp_path / "turnos.db"), TZ)
    r.sincronizar_empleadas(CONFIG.empleadas)
    r.commit()
    yield r
    r.conexion.close()


def _turno(repo, clienta, dia: date, hora: str = "11:00", estado: EstadoTurno = EstadoTurno.ACTIVO):  # noqa: ANN001
    inicio = datetime.combine(dia, time.fromisoformat(hora), tzinfo=TZ)
    t = Turno(inicio=inicio, fin=inicio + timedelta(hours=1), clienta_id=clienta.id if clienta else None,
              empleada_id=1, estado=estado)
    g = repo.insertar_turno(t, "Turno", None, ORIGEN_CALENDAR)
    repo.commit()
    return g


def _clienta(repo, nombre: str, apellido: str = "", telefono: str | None = None):  # noqa: ANN001
    return guardar_clienta(repo.conexion, nombre=nombre, apellido=apellido, telefono=telefono)


def _nombres(lista) -> list[str]:  # noqa: ANN001
    return [r.clienta.nombre_completo for r in lista]


# ---------------------------------------------------------------- quiénes aparecen
def test_aparecen_las_que_hace_mas_de_un_mes_que_no_vienen_y_no_tienen_turno(repo):
    sofi = _clienta(repo, "Sofía", "Benítez")
    _turno(repo, sofi, date(2026, 9, 2))
    _turno(repo, sofi, date(2026, 11, 7))  # su último turno
    mica = _clienta(repo, "Mica")
    _turno(repo, mica, date(2026, 11, 10))  # justo un mes: aparece
    pau = _clienta(repo, "Paula", "Ríos")
    _turno(repo, pau, date(2026, 11, 11))  # todavía no pasó un mes
    vale = _clienta(repo, "Vale", "Ruiz")
    _turno(repo, vale, date(2026, 10, 1))
    _turno(repo, vale, date(2026, 12, 20))  # ya tiene turno agendado
    cami = _clienta(repo, "Cami", "Díaz")
    _turno(repo, cami, date(2026, 10, 1))
    _turno(repo, cami, date(2026, 12, 2), estado=EstadoTurno.CANCELADO)  # canceló: el último sigue siendo el 1/10
    _turno(repo, cami, date(2026, 12, 15), estado=EstadoTurno.IGNORADO)  # ignorado en Verificación: no cuenta
    _clienta(repo, "Nueva", "Sin Turnos")  # nunca vino: no se sabe
    _turno(repo, None, date(2026, 8, 1))  # turno sin clienta
    hoy = _clienta(repo, "Hoy", "Temprano")
    _turno(repo, hoy, date(2026, 10, 1))
    _turno(repo, hoy, date(2026, 12, 10), hora="10:00")  # hoy a la mañana: ya vino
    lista = para_volver(repo, AHORA)
    assert _nombres(lista) == ["Mica", "Sofía Benítez", "Cami Díaz"]  # primero las que vinieron hace menos
    assert [r.ultimo for r in lista] == [date(2026, 11, 10), date(2026, 11, 7), date(2026, 10, 1)]
    assert pendientes(lista) == 3 and lista[0].nombre == "Mica" and lista[1].nombre == "Sofía"


def test_mandada_o_ignorada_vale_hasta_que_vuelve_a_venir(repo):
    ana = _clienta(repo, "Ana", "Ruiz", "11 2233-4455")
    bea = _clienta(repo, "Bea", "Sosa")
    _turno(repo, ana, date(2026, 10, 20))
    _turno(repo, bea, date(2026, 10, 25))
    anotar(repo, clienta_id=ana.id, ultimo=date(2026, 10, 20), estado="enviada", ahora=AHORA)
    anotar(repo, clienta_id=bea.id, ultimo=date(2026, 10, 25), estado="ignorada", ahora=AHORA)
    lista = {r.clienta.nombre: r for r in para_volver(repo, AHORA)}
    assert lista["Ana"].enviada == AHORA and lista["Ana"].ignorada is None
    assert lista["Bea"].ignorada == AHORA and pendientes(list(lista.values())) == 0
    # Bea saca turno y lo cancela: no vino, sigue ignorada
    _turno(repo, bea, date(2026, 12, 18), estado=EstadoTurno.CANCELADO)
    assert {r.clienta.nombre: r for r in para_volver(repo, AHORA)}["Bea"].ignorada is not None
    # Las dos vuelven a venir el 15/12: no aparecen; un mes después, aparecen de nuevo sin marcar
    _turno(repo, ana, date(2026, 12, 15))
    _turno(repo, bea, date(2026, 12, 15))
    assert para_volver(repo, datetime(2026, 12, 20, 10, tzinfo=TZ)) == []
    despues = para_volver(repo, datetime(2027, 1, 15, 10, tzinfo=TZ))
    assert _nombres(despues) == ["Ana Ruiz", "Bea Sosa"] and pendientes(despues) == 2
    # Desmarcar: vuelve a pendiente
    anotar(repo, clienta_id=ana.id, ultimo=date(2026, 12, 15), estado="enviada", ahora=AHORA)
    desmarcar(repo, clienta_id=ana.id)
    assert pendientes(para_volver(repo, datetime(2027, 1, 15, 10, tzinfo=TZ))) == 2
    with pytest.raises(ValueError):
        anotar(repo, clienta_id=ana.id, ultimo=date(2026, 12, 15), estado="otra", ahora=AHORA)


def test_ultimo_y_proximo_turno_de_la_ficha(repo):
    ana = _clienta(repo, "Ana", "Ruiz")
    assert turnos_de_la_clienta(repo, ana.id, AHORA) == (None, None)
    _turno(repo, ana, date(2026, 11, 3))
    _turno(repo, ana, date(2026, 12, 18), hora="10:30")
    _turno(repo, ana, date(2027, 1, 5))
    ultimo, proximo = turnos_de_la_clienta(repo, ana.id, AHORA)
    assert ultimo == date(2026, 11, 3) and proximo == datetime(2026, 12, 18, 10, 30, tzinfo=TZ)


# ---------------------------------------------------------------- descuento y mensaje
def test_el_descuento_dice_si_es_en_porcentaje_o_en_pesos():
    assert leer_descuento(" 15 % ") == "15%" and leer_descuento("$5.000") == "$5.000"
    assert leer_descuento("2x1") == "2x1"
    for malo, error in (("", "Escribí el descuento"), ("15", "Poné si es en % o en $ (por ejemplo, 15% o $15)"),
                        ("5.000", "5.000%"), ("x" * 21, "muy largo")):
        with pytest.raises(DescuentoInvalidoError, match=re.escape(error)):
            leer_descuento(malo)


def test_el_mensaje_tiene_nombre_y_descuento():
    assert armar_mensaje(MENSAJE_VOLVER, nombre="Ana", descuento="15%") == (
        "¡Hola, Ana! Hace un tiempito que no te vemos. Te esperamos con 15% de descuento en tu próximo turno. "
        "¿Querés que te agende uno?")
    assert armar_mensaje("Hola {Nombre}: {DESCUENTO} off", nombre="Ana", descuento="$5.000") == "Hola Ana: $5.000 off"
    assert leer_mensaje_volver("  Hola {nombre}\r\n  ") == "Hola {nombre}"
    error = r"No sé qué poner en \{dia\}: se puede usar \{nombre\} y \{descuento\}"
    with pytest.raises(MensajeInvalidoError, match=error):
        leer_mensaje_volver("Hola {nombre}, te esperamos {dia}")


def test_el_descuento_y_el_mensaje_van_a_config_solo_si_cambiaron(tmp_path):
    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps(DATOS_CONFIG), encoding="utf-8")
    cfg = cargar_config(ruta)
    assert (cfg.descuento_volver, cfg.mensaje_volver) == (DESCUENTO_VOLVER, MENSAJE_VOLVER)
    guardar_config(cfg, ruta)
    assert "descuento_volver" not in json.loads(ruta.read_text(encoding="utf-8"))
    from dataclasses import replace
    guardar_config(replace(cfg, descuento_volver="$5.000", mensaje_volver="Hola {nombre}"), ruta)
    guardado = json.loads(ruta.read_text(encoding="utf-8"))
    assert (guardado["descuento_volver"], guardado["mensaje_volver"]) == ("$5.000", "Hola {nombre}")
    assert cargar_config(ruta).descuento_volver == "$5.000"


# ---------------------------------------------------------------- solo lo que anota el sistema
def test_lo_de_antes_no_cuenta_y_una_base_vieja_queda_limpia(tmp_path):
    """«Buscar en el Calendar» se sacó: si quedó su tabla en una base, se borra al abrirla."""
    vieja = conectar(tmp_path / "vieja.db")
    vieja.execute("CREATE TABLE visitas_del_calendar (clienta_id INTEGER PRIMARY KEY, fecha TEXT NOT NULL)")
    vieja.execute("INSERT INTO visitas_del_calendar VALUES (1, '2026-09-01')")
    vieja.execute("INSERT INTO estado_sync VALUES ('visitas_buscadas', 'x')")
    vieja.commit()
    vieja.close()
    conexion = conectar(tmp_path / "vieja.db")
    tablas = {f[0] for f in conexion.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "visitas_del_calendar" not in tablas and "invitaciones" in tablas
    assert conexion.execute("SELECT COUNT(*) FROM estado_sync WHERE clave = 'visitas_buscadas'").fetchone()[0] == 0
    conexion.close()


# ---------------------------------------------------------------- la pantalla
def _csrf(navegador) -> str:  # noqa: ANN001
    with navegador.session_transaction() as sesion:
        return sesion["csrf"]


@pytest.fixture
def web(tmp_path):
    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps(DATOS_CONFIG), encoding="utf-8")
    app = crear_app(cargar_config(ruta), tmp_path / "turnos.db", clave_secreta="pruebas", ruta_config=ruta)
    app.config["TESTING"] = True
    navegador = app.test_client()
    navegador.get("/ingresar")
    navegador.post("/ingresar", data={"password": "clave", "csrf": _csrf(navegador)})
    r = Repositorio(conectar(tmp_path / "turnos.db"), TZ)
    r.sincronizar_empleadas(CONFIG.empleadas)
    r.commit()
    yield navegador, r, ruta, None
    r.conexion.close()


def _hoy() -> date:
    return datetime.now(TZ).date()


def test_la_pantalla_para_invitar_a_volver(web):
    navegador, repo, ruta, _ = web
    sofi = _clienta(repo, "Sofía", "Benítez", "11 4000-1111")
    _turno(repo, sofi, _hoy() - timedelta(days=40))
    vale = _clienta(repo, "Valentina", "Ruiz Díaz")
    _turno(repo, vale, _hoy() - timedelta(days=95))
    pau = _clienta(repo, "Paula", "Ríos", "11 4000-4444")
    _turno(repo, pau, _hoy() - timedelta(days=5))
    # En Clientas, cuántas hay
    html = navegador.get("/clientas").get_data(as_text=True)
    assert "<b>2 clientas</b> no vienen hace más de un mes y no tienen próximo turno." in html
    assert 'href="/clientas/volver"' in html
    # La pantalla: WhatsApp con el mensaje y el descuento; sin teléfono, para cargarlo
    html = navegador.get("/clientas/volver").get_data(as_text=True)
    assert "<title>Invitar a volver · AgenditaMia</title>" in html and "Paula" not in html
    mensaje = armar_mensaje(MENSAJE_VOLVER, nombre="Sofía", descuento="10%")
    assert f'href="whatsapp://send?phone=5491140001111&amp;text={quote(mensaje, safe="")}"' in html
    assert "<b>1</b> mes" in html and "<b>3</b> meses" in html and "No tiene teléfono cargado." in html
    # «Ya se lo mandé» (como al tocar WhatsApp): responde para la pantalla y cuenta como invitada
    ultimo = (_hoy() - timedelta(days=40)).isoformat()
    r = navegador.post("/clientas/volver/enviada", data={"csrf": _csrf(navegador), "clienta_id": sofi.id,
                                                         "ultimo": ultimo}, headers={"Accept": "application/json"})
    assert r.status_code == 200 and r.get_json()["enviado"].startswith("hoy a las")
    html = navegador.get("/clientas").get_data(as_text=True)
    assert "<b>1 clienta</b> no viene hace más de un mes y no tiene próximo turno." in html
    html = navegador.get("/clientas/volver").get_data(as_text=True)
    assert re.search(rf'<li class="recordatorio enviado" id="volver-{sofi.id}">', html)
    # Ignorar: pasa a «ignoradas por esta vez», y se puede volver a mostrar
    r = navegador.post("/clientas/volver/ignorar", data={"csrf": _csrf(navegador), "clienta_id": vale.id,
                                                         "ultimo": (_hoy() - timedelta(days=95)).isoformat()})
    assert r.status_code == 302
    html = navegador.get("/clientas/volver").get_data(as_text=True)
    assert "Valentina Ruiz Díaz no aparece más por ahora" in html and "1 ignorada por esta vez" in html
    assert "Invitar a volver:</b> por ahora no hay" in navegador.get("/clientas").get_data(as_text=True)
    navegador.post("/clientas/volver/pendiente", data={"csrf": _csrf(navegador), "clienta_id": vale.id,
                                                       "de": "ignoradas"})
    html = navegador.get("/clientas/volver").get_data(as_text=True)
    assert "volvió a la lista" in html and "ignorada por esta vez" not in html
    # Pedidos que no sirven
    sin_ultimo = {"csrf": _csrf(navegador), "clienta_id": sofi.id}
    assert navegador.post("/clientas/volver/enviada", data=sin_ultimo).status_code == 400
    assert navegador.post("/clientas/volver/ignorar", data={"csrf": _csrf(navegador), "clienta_id": 999,
                                                            "ultimo": ultimo}).status_code == 404
    assert navegador.post("/clientas/volver/enviada", data={"clienta_id": sofi.id, "ultimo": ultimo}).status_code == 400


def test_cambiar_el_descuento_y_el_mensaje(web):
    navegador, repo, ruta, _ = web
    sofi = _clienta(repo, "Sofía", "Benítez", "11 4000-1111")
    _turno(repo, sofi, _hoy() - timedelta(days=40))
    r = navegador.post("/clientas/volver/mensaje", data={"csrf": _csrf(navegador), "descuento": "15",
                                                         "mensaje": "Hola {nombre}, te esperamos {dia}"})
    html = r.get_data(as_text=True)
    assert r.status_code == 422 and "Poné si es en % o en $" in html and "se puede usar {nombre} y {descuento}" in html
    assert "descuento_volver" not in json.loads(ruta.read_text(encoding="utf-8"))
    r = navegador.post("/clientas/volver/mensaje", data={"csrf": _csrf(navegador), "descuento": "$5.000",
                                                         "mensaje": "¡{nombre}! Volvé con {descuento} de descuento"})
    assert r.status_code == 302
    html = navegador.get("/clientas/volver").get_data(as_text=True)
    assert "Listo: se guardó. El descuento es $5.000." in html and "Descuento: <b>$5.000</b>" in html
    assert quote("¡Sofía! Volvé con $5.000 de descuento", safe="") in html
    # Volver al mensaje de siempre
    navegador.post("/clientas/volver/mensaje", data={"csrf": _csrf(navegador), "descuento": "$5.000", "mensaje": "x",
                                                     "accion": "original"})
    assert cargar_config(ruta).mensaje_volver == MENSAJE_VOLVER
    assert "volvió a ser el de siempre" in navegador.get("/clientas/volver").get_data(as_text=True)


def test_la_pantalla_no_busca_en_el_calendar(web):
    navegador, repo, ruta, _ = web
    html = navegador.get("/clientas/volver").get_data(as_text=True)
    assert "Por ahora no hay a quién invitar" in html and "desde que se usa el sistema" in html
    assert "Buscar en el Calendar" not in html
    assert navegador.post("/clientas/volver/buscar", data={"csrf": _csrf(navegador), "meses": 6}).status_code == 404


def test_la_ficha_muestra_el_ultimo_y_el_proximo_turno(web):
    navegador, repo, ruta, _ = web
    ana = _clienta(repo, "Ana", "Ruiz")
    html = navegador.get(f"/clientas/{ana.id}/editar").get_data(as_text=True)
    assert "Todavía no tiene turnos anotados" in html and "Sin turno agendado" in html
    _turno(repo, ana, _hoy() - timedelta(days=3))
    _turno(repo, ana, _hoy() + timedelta(days=1), hora="10:30")
    html = navegador.get(f"/clientas/{ana.id}/editar").get_data(as_text=True)
    assert "Último turno: <b>" in html and "Próximo: <b>mañana, " in html and "a las 10:30</b>" in html
    assert "Último turno" not in navegador.get("/clientas/nueva").get_data(as_text=True)


def test_proximos_turnos_toma_el_mas_cercano_de_los_activos(repo):
    ana = _clienta(repo, "Ana", "Ruiz")
    _turno(repo, ana, date(2026, 12, 20))
    _turno(repo, ana, date(2026, 12, 14), hora="10:30")
    _turno(repo, ana, date(2026, 12, 12), estado=EstadoTurno.CANCELADO)  # cancelado: no cuenta
    _turno(repo, ana, date(2026, 12, 1))  # ya pasó
    bea = _clienta(repo, "Bea")
    _turno(repo, bea, date(2026, 12, 1))
    assert proximos_turnos(repo, AHORA) == {ana.id: datetime(2026, 12, 14, 10, 30, tzinfo=TZ)}


def test_la_lista_de_clientas_muestra_sus_turnos_y_el_boton_para_agendar(web):
    navegador, repo, ruta, _ = web
    ana = _clienta(repo, "Ana", "Ruiz")
    _turno(repo, ana, _hoy() - timedelta(days=3))
    _turno(repo, ana, _hoy() + timedelta(days=1), hora="10:30")
    bea = _clienta(repo, "Bea", "Paz")
    html = navegador.get("/clientas").get_data(as_text=True)
    panel_ana = html[html.index(f'id="clienta-{ana.id}"'):html.index(f'id="clienta-{bea.id}"')]
    panel_bea = html[html.index(f'id="clienta-{bea.id}"'):]
    # Con turno: cuándo es y cuándo fue, y ver ese día
    assert "Con turno" in panel_ana and "a las 10:30" in panel_ana and "Ver ese día" in panel_ana
    assert "Todavía no tiene turnos anotados" not in panel_ana and "No tiene turno agendado" not in panel_ana
    assert f'href="/agenda?fecha={(_hoy() + timedelta(days=1)).isoformat()}"' in panel_ana
    # Sin turno: lo dice y ofrece agendar con la clienta ya elegida
    assert "Con turno" not in panel_bea and "No tiene turno agendado" in panel_bea
    assert "Todavía no tiene turnos anotados" in panel_bea
    assert f'href="/agenda?clienta_id={bea.id}&amp;clienta_nombre=Bea+Paz"' in panel_bea
    assert ">Agendar turno<" in panel_bea
    # Y el enlace lleva a la agenda con ella cargada
    agenda = navegador.get(f"/agenda?clienta_id={bea.id}&clienta_nombre=Bea+Paz").get_data(as_text=True)
    assert 'value="Bea Paz"' in agenda


def test_la_ficha_ofrece_agendar_solo_si_no_tiene_turno(web):
    navegador, repo, ruta, _ = web
    ana = _clienta(repo, "Ana", "Ruiz")
    assert f'href="/agenda?clienta_id={ana.id}&amp;clienta_nombre=Ana+Ruiz"' in navegador.get(
        f"/clientas/{ana.id}/editar").get_data(as_text=True)
    _turno(repo, ana, _hoy() + timedelta(days=2))
    assert ">Agendar turno<" not in navegador.get(f"/clientas/{ana.id}/editar").get_data(as_text=True)
