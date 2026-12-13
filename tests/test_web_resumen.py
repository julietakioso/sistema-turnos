"""Nosotras → Avanzados → Resumen: con su propia contraseña, el PDF y el mail."""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from werkzeug.security import generate_password_hash

from turnos.base_datos import conectar
from turnos.clientas import guardar_clienta
from turnos.config import cargar_config, guardar_config
from turnos.modelos import Turno
from turnos.repositorio import ORIGEN_CALENDAR, Repositorio
from turnos.resumen import MESES, mes_de, nombre_del_pdf, semana_de
from turnos.web import crear_app

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
CONTRASENA = "clave-del-local"
CLAVE = "rosa2026"
CONFIG = {
    "zona_horaria": "America/Argentina/Buenos_Aires", "fecha_implementacion": "2026-01-01",
    "modo_solo_lectura": False, "calendario_id": "juli.turnos@gmail.com", "password_local": CONTRASENA,
    "empleadas": [{"id": 1, "nombre": "Lara", "color_id": "4", "bloque_habitual_min": 60,
                   "horarios_por_dia": {"lunes": {"inicio": "09:00", "fin": "19:00"}}}],
}


class CorreoFalso:
    def __init__(self) -> None:
        self.mandados: list[tuple[str, str, str, tuple[str, bytes] | None]] = []

    def enviar(self, para: str, asunto: str, cuerpo: str, adjunto: tuple[str, bytes] | None = None) -> None:
        self.mandados.append((para, asunto, cuerpo, adjunto))

    def mi_mail(self) -> str:
        return "cuenta@gmail.com"


@pytest.fixture
def ruta_config(tmp_path):
    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps(CONFIG), encoding="utf-8")
    return ruta


@pytest.fixture
def correo():
    return CorreoFalso()


@pytest.fixture
def app(tmp_path, ruta_config, correo):
    aplicacion = crear_app(cargar_config(ruta_config), tmp_path / "turnos.db", clave_secreta="pruebas",
                           ruta_config=ruta_config, fabrica_correo=lambda: correo)
    aplicacion.config["TESTING"] = True
    return aplicacion


def _entrar(cliente):  # noqa: ANN001, ANN202
    cliente.get("/ingresar")
    assert cliente.post("/ingresar", data={"password": CONTRASENA, "csrf": _csrf(cliente)}).status_code == 302
    return cliente


@pytest.fixture
def navegador(app):
    return _entrar(app.test_client())


@pytest.fixture
def con_clave(ruta_config):
    guardar_config(_con(cargar_config(ruta_config), clave_resumen=generate_password_hash(CLAVE)), ruta_config)


def _con(config, **cambios):  # noqa: ANN001, ANN003, ANN202
    from dataclasses import replace

    return replace(config, **cambios)


def _csrf(cliente) -> str:  # noqa: ANN001
    with cliente.session_transaction() as sesion:
        return sesion["csrf"]


def _texto(respuesta) -> str:  # noqa: ANN001
    return respuesta.get_data(as_text=True)


def _abrir(navegador):  # noqa: ANN001, ANN202
    r = navegador.post("/nosotras/resumen/entrar", data={"clave": CLAVE, "csrf": _csrf(navegador)})
    assert r.status_code == 302 and r.headers["Location"].endswith("/nosotras/resumen")
    return navegador


# ---------------------------------------------------------------- la contraseña
def test_la_primera_vez_se_crea_la_contrasena_y_no_se_guarda_tal_cual(navegador, ruta_config):
    texto = _texto(navegador.get("/nosotras/resumen"))
    assert "Creá la contraseña del resumen" in texto and "Por empleada" not in texto

    def crear(clave: str, repetida: str):  # noqa: ANN202
        return navegador.post("/nosotras/resumen/crear", data={"clave": clave, "repetir": repetida,
                                                               "csrf": _csrf(navegador)})

    assert "Que tenga por lo menos 4 letras o números." in _texto(crear("abc", "abc"))
    r = crear(CONTRASENA, CONTRASENA)
    assert r.status_code == 422 and "distinta de la contraseña para entrar al sistema" in _texto(r)
    assert "No coinciden" in _texto(crear(CLAVE, "otra"))
    r = crear(CLAVE, CLAVE)
    assert r.status_code == 302 and r.headers["Location"].endswith("/nosotras/resumen")
    guardado = ruta_config.read_text(encoding="utf-8")
    assert '"clave_resumen": "pbkdf2:sha256:' in guardado and CLAVE not in guardado
    texto = _texto(navegador.get("/nosotras/resumen"))
    assert "Por empleada" in texto and "quedó guardada la contraseña del resumen" in texto
    # Ya tiene: no se puede pisar desde afuera
    assert crear("otra-clave", "otra-clave").status_code == 302
    assert cargar_config(ruta_config).clave_resumen == json.loads(guardado)["clave_resumen"]


@pytest.mark.usefixtures("con_clave")
def test_pide_la_contrasena_y_se_puede_cerrar(navegador):
    texto = _texto(navegador.get("/nosotras/resumen"))
    assert "Para verlo, escribí la contraseña del resumen." in texto and "Por empleada" not in texto
    r = navegador.post("/nosotras/resumen/entrar", data={"clave": "mal", "csrf": _csrf(navegador)})
    assert r.status_code == 401 and "Contraseña incorrecta." in _texto(r)
    _abrir(navegador)
    assert "Por empleada" in _texto(navegador.get("/nosotras/resumen"))
    r = navegador.post("/nosotras/resumen/cerrar", data={"csrf": _csrf(navegador)})
    assert r.headers["Location"].endswith("/nosotras/avanzados")
    assert "Para verlo, escribí la contraseña" in _texto(navegador.get("/nosotras/resumen"))


def test_una_clave_rota_a_mano_no_rompe_la_pantalla(navegador, ruta_config):
    guardar_config(_con(cargar_config(ruta_config), clave_resumen="metodo-raro$sal$hash"), ruta_config)
    r = navegador.post("/nosotras/resumen/entrar", data={"clave": "lo-que-sea", "csrf": _csrf(navegador)})
    assert r.status_code == 401 and "Contraseña incorrecta." in _texto(r)


@pytest.mark.usefixtures("con_clave")
def test_a_los_20_minutos_se_vuelve_a_pedir(navegador):
    _abrir(navegador)
    with navegador.session_transaction() as sesion:
        sesion["resumen_hasta"] = datetime.now(TZ).timestamp() - 1
    assert "Para verlo, escribí la contraseña" in _texto(navegador.get("/nosotras/resumen"))


@pytest.mark.usefixtures("con_clave")
def test_cambiar_la_contrasena_cierra_lo_abierto_en_otras_compus(app, navegador, ruta_config):
    otra = _abrir(_entrar(app.test_client()))
    _abrir(navegador)
    datos = {"actual": "mal", "clave": "nueva-clave", "repetir": "nueva-clave", "csrf": _csrf(navegador)}
    r = navegador.post("/nosotras/resumen/clave", data=datos)
    assert r.status_code == 422 and "No es la contraseña de ahora." in _texto(r)
    r = navegador.post("/nosotras/resumen/clave", data=dict(datos, actual=CLAVE))
    assert r.status_code == 302
    assert "Por empleada" in _texto(navegador.get("/nosotras/resumen"))  # quien la cambió sigue adentro
    assert "Para verlo, escribí la contraseña" in _texto(otra.get("/nosotras/resumen"))
    vieja = navegador.post("/nosotras/resumen/entrar", data={"clave": CLAVE, "csrf": _csrf(navegador)})
    assert vieja.status_code == 401  # la de antes ya no sirve


# ---------------------------------------------------------------- lo que muestra
@pytest.mark.usefixtures("con_clave")
def test_muestra_la_semana_y_el_mes_y_se_navega(navegador, tmp_path, ruta_config):
    hoy = datetime.now(TZ).date()
    repo = Repositorio(conectar(tmp_path / "turnos.db"), TZ)
    repo.sincronizar_empleadas(cargar_config(ruta_config).empleadas)
    ana = guardar_clienta(repo.conexion, nombre="Ana", apellido="Pérez", telefono=None)
    # Nueva de esta semana aunque la prueba corra un domingo (el domingo no cuenta: sería de ninguna).
    repo.conexion.execute("UPDATE clientas SET fecha_alta = ? WHERE id = ?", (semana_de(hoy).desde.isoformat(), ana.id))
    inicio = datetime.combine(semana_de(hoy).desde, time(10), tzinfo=TZ)
    repo.insertar_turno(Turno(inicio=inicio, fin=inicio + timedelta(hours=1), empleada_id=1, clienta_id=ana.id),
                        "Turno", None, ORIGEN_CALENDAR)
    mes_anterior = mes_de(semana_de(hoy).hasta).anterior()  # para el promedio semanal de Lara
    for dia in range(1, 6):
        inicio = datetime.combine(mes_anterior.desde + timedelta(days=dia), time(10), tzinfo=TZ)
        repo.insertar_turno(Turno(inicio=inicio, fin=inicio + timedelta(hours=1), empleada_id=1), "Turno", None,
                            ORIGEN_CALENDAR)
    repo.commit()
    repo.conexion.close()
    _abrir(navegador)
    texto = _texto(navegador.get("/nosotras/resumen"))
    assert semana_de(hoy).titulo in texto and "Ana Pérez" in texto and "Lara" in texto
    assert f"vs. promedio semanal de {MESES[mes_anterior.desde.month - 1]}" in texto and "promedio " in texto
    assert "background: #e67c73" in texto  # el color de agenda de Lara (el 4 de Google)
    assert "Horas de turnos" not in texto and "Turnos cancelados" not in texto and "de lunes a sábado" in texto
    assert 'aria-label="Semana anterior"' in texto and 'aria-label="Semana siguiente"' not in texto  # no hay futuro
    pasada = _texto(navegador.get(f"/nosotras/resumen?ver=semana&fecha={hoy - timedelta(days=14)}"))
    assert 'aria-label="Semana siguiente"' in pasada and "Ir a esta semana" in pasada
    mes = _texto(navegador.get("/nosotras/resumen?ver=mes&fecha=2026-11-15"))
    assert "Noviembre de 2026" in mes
    # Antes de que se usara el sistema no se puede ir más atrás
    primera = _texto(navegador.get("/nosotras/resumen?ver=semana&fecha=2026-01-01"))
    assert 'aria-label="Semana anterior"' not in primera


def test_avanzados_tiene_la_entrada_al_resumen(navegador):
    texto = _texto(navegador.get("/nosotras/avanzados"))
    assert 'href="/nosotras/resumen"' in texto and "Resumen de la semana" in texto


# ---------------------------------------------------------------- PDF, mail y opciones
@pytest.mark.usefixtures("con_clave")
def test_sin_la_contrasena_no_hay_pdf_ni_mail(navegador, correo):
    r = navegador.get("/nosotras/resumen/pdf?ver=semana&fecha=2026-12-10")
    assert r.status_code == 302 and r.headers["Location"].endswith("/nosotras/resumen")
    r = navegador.post("/nosotras/resumen/mandar", data={"ver": "semana", "fecha": "2026-12-10",
                                                         "csrf": _csrf(navegador)})
    assert r.status_code == 302 and not correo.mandados


@pytest.mark.usefixtures("con_clave")
def test_abrir_el_pdf_y_mandarlo_por_mail(navegador, correo):
    _abrir(navegador)
    r = navegador.get("/nosotras/resumen/pdf?ver=semana&fecha=2026-12-10")
    assert r.status_code == 200 and r.mimetype == "application/pdf" and r.data.startswith(b"%PDF-1.4")
    nombre = nombre_del_pdf(semana_de(date(2026, 12, 10)))
    assert r.headers["Content-Disposition"].startswith("inline") and nombre in r.headers["Content-Disposition"]
    r = navegador.post("/nosotras/resumen/mandar",
                       data={"ver": "mes", "fecha": "2026-11-15", "csrf": _csrf(navegador)})
    assert r.status_code == 302
    [(para, asunto, cuerpo, adjunto)] = correo.mandados
    assert (para, asunto) == ("juli.turnos@gmail.com", "Resumen del mes (noviembre 2026)")
    assert adjunto[0] == "Resumen noviembre 2026.pdf" and adjunto[1].startswith(b"%PDF")
    assert "Así fue noviembre de 2026:" in cuerpo and "Lo mandaron a mano" in cuerpo
    assert "Listo: te mandé el resumen a juli.turnos@gmail.com" in _texto(navegador.get(r.headers["Location"]))


@pytest.mark.usefixtures("con_clave")
def test_opciones_del_mail(navegador, ruta_config):
    _abrir(navegador)
    r = navegador.post("/nosotras/resumen/opciones", data={"por_mail": "1", "mail": "no-es-un-mail",
                                                           "csrf": _csrf(navegador)})
    assert r.status_code == 422 and "Revisá el mail" in _texto(r)
    r = navegador.post("/nosotras/resumen/opciones", data={"mail": "duenia@gmail.com", "csrf": _csrf(navegador)})
    assert r.status_code == 302
    config = cargar_config(ruta_config)
    assert (config.resumen_por_mail, config.mail_resumen) == (False, "duenia@gmail.com")
    texto = _texto(navegador.get("/nosotras/resumen"))
    assert "el resumen ya no llega por mail" in texto and "no llega por mail: está apagado" in texto
    navegador.post("/nosotras/resumen/opciones", data={"por_mail": "1", "mail": "", "csrf": _csrf(navegador)})
    config = cargar_config(ruta_config)
    assert (config.resumen_por_mail, config.mail_resumen) == (True, "")
    assert "resumen_por_mail" not in ruta_config.read_text(encoding="utf-8")  # lo de siempre no se escribe
    assert "Cada sábado, 45 minutos después del último turno, el de la semana llega solo a" in _texto(
        navegador.get("/nosotras/resumen"))


def test_invitar_a_volver_anota_con_que_descuento(navegador, tmp_path):
    repo = Repositorio(conectar(tmp_path / "turnos.db"), TZ)
    sofi = guardar_clienta(repo.conexion, nombre="Sofía", apellido="", telefono=None)
    r = navegador.post("/clientas/volver/enviada", data={"clienta_id": sofi.id, "ultimo": "2026-10-01",
                                                         "csrf": _csrf(navegador)},
                       headers={"Accept": "application/json"})
    assert r.status_code == 200
    fila = repo.conexion.execute("SELECT descuento FROM historial_invitaciones WHERE clienta_id = ?",
                                 (sofi.id,)).fetchone()
    assert fila["descuento"] == "10%"
    repo.conexion.close()
