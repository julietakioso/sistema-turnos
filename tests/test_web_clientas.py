"""Pruebas de la pantalla web de Clientas con el cliente de pruebas de Flask."""

import re

import pytest

from turnos.config import cargar_config_desde_dict
from turnos.web import crear_app
from turnos.web.__main__ import main as main_web

CONTRASENA = "clave-del-local"


def _config(password: str = CONTRASENA):
    return cargar_config_desde_dict(
        {
            "zona_horaria": "America/Argentina/Buenos_Aires",
            "fecha_implementacion": "2026-12-01",
            "password_local": password,
            "empleadas": [
                {
                    "id": 1,
                    "nombre": "Elena",
                    "color_id": "1",
                    "bloque_habitual_min": 90,
                    "horarios_por_dia": {"martes": {"inicio": "15:00", "fin": "19:30"}},
                }
            ],
        }
    )


@pytest.fixture
def app(tmp_path):
    aplicacion = crear_app(_config(), tmp_path / "datos" / "turnos.db", clave_secreta="pruebas")
    aplicacion.config["TESTING"] = True
    return aplicacion


@pytest.fixture
def navegador(app):
    return app.test_client()


def _csrf(navegador) -> str:
    with navegador.session_transaction() as sesion:
        return sesion["csrf"]


def _ingresar(navegador) -> None:
    navegador.get("/ingresar")
    respuesta = navegador.post("/ingresar", data={"password": CONTRASENA, "csrf": _csrf(navegador)})
    assert respuesta.status_code == 302


def _agregar(navegador, **campos):
    datos = {"nombre": "", "apellido": "", "telefono": "", "pais": "AR", **campos, "csrf": _csrf(navegador)}
    return navegador.post("/clientas/nueva", data=datos)


@pytest.fixture
def ingresada(navegador):
    _ingresar(navegador)
    return navegador


# --- Ingreso -----------------------------------------------------------------------------


def test_sin_ingresar_lleva_a_la_contrasena(navegador) -> None:
    respuesta = navegador.get("/clientas")
    assert respuesta.status_code == 302
    assert respuesta.headers["Location"].endswith("/ingresar?siguiente=/clientas")


def test_contrasena_incorrecta(navegador) -> None:
    navegador.get("/ingresar")
    respuesta = navegador.post("/ingresar", data={"password": "otra", "csrf": _csrf(navegador)})
    assert respuesta.status_code == 401
    assert "Contraseña incorrecta" in respuesta.get_data(as_text=True)


def test_ingresar_vuelve_a_la_pagina_pedida_pero_no_a_otro_sitio(navegador) -> None:
    navegador.get("/ingresar")
    respuesta = navegador.post(
        "/ingresar?siguiente=//sitio-malo.com", data={"password": CONTRASENA, "csrf": _csrf(navegador)}
    )
    assert respuesta.headers["Location"] == "/agenda"  # a un sitio de afuera no: va a la Agenda
    navegador.post("/salir", data={"csrf": _csrf(navegador)})
    navegador.get("/ingresar")
    respuesta = navegador.post(
        "/ingresar?siguiente=/clientas/nueva", data={"password": CONTRASENA, "csrf": _csrf(navegador)}
    )
    assert respuesta.headers["Location"] == "/clientas/nueva"


def test_formulario_sin_token_se_rechaza(ingresada) -> None:
    respuesta = ingresada.post("/clientas/nueva", data={"nombre": "Ana", "apellido": "Ruiz"})
    assert respuesta.status_code == 400


def test_salir(ingresada) -> None:
    ingresada.post("/salir", data={"csrf": _csrf(ingresada)})
    assert ingresada.get("/clientas").status_code == 302


def test_sin_contrasena_configurada_no_arranca(tmp_path) -> None:
    with pytest.raises(ValueError, match="password_local"):
        crear_app(_config(password=" "), tmp_path / "turnos.db")


# --- Lista ---------------------------------------------------------------------------------


def test_lista_vacia(ingresada) -> None:
    html = ingresada.get("/clientas").get_data(as_text=True)
    assert "Todavía no hay clientas cargadas" in html
    assert 'aria-current="page">Clientas' in html


def test_agregar_clienta_y_verla_en_la_lista(ingresada) -> None:
    respuesta = _agregar(ingresada, nombre="maría", apellido="pérez", telefono="11 2233-4455")
    assert respuesta.status_code == 302
    assert respuesta.headers["Location"] == "/clientas?resaltar=1#clienta-1"

    html = ingresada.get("/clientas?resaltar=1").get_data(as_text=True)
    assert "Se agregó a María Pérez." in html
    assert "+54 9 11 2233-4455" in html
    assert 'class="fila resaltada"' in html
    assert 'data-busqueda="maria perez"' in html


def test_agregar_clienta_sin_apellido(ingresada) -> None:
    html = ingresada.get("/clientas/nueva").get_data(as_text=True)
    assert 'Apellido <span class="opcional">(opcional)</span>' in html
    assert not re.search(r'id="apellido"[^>]*required', html)
    respuesta = _agregar(ingresada, nombre="mica", apellido="")
    assert respuesta.status_code == 302
    html = ingresada.get("/clientas").get_data(as_text=True)
    assert "Se agregó a Mica." in html and 'data-busqueda="mica"' in html


def test_lista_en_orden_alfabetico_y_buscador(ingresada) -> None:
    for nombre, apellido in [("Óscar", "Ibáñez"), ("Ana", "Ruiz"), ("Beatriz", "Acosta")]:
        _agregar(ingresada, nombre=nombre, apellido=apellido)
    html = ingresada.get("/clientas").get_data(as_text=True)
    assert re.findall(r'<span class="nombre">([^<]+)</span>', html) == ["Ana Ruiz", "Beatriz Acosta", "Óscar Ibáñez"]
    assert "Sin teléfono" in html

    filtrada = ingresada.get("/clientas?q=ibanez").get_data(as_text=True)
    assert re.findall(r'<span class="nombre">([^<]+)</span>', filtrada) == ["Óscar Ibáñez"]
    sin_resultados = ingresada.get("/clientas?q=zzz").get_data(as_text=True)
    assert "No hay clientas que coincidan" in sin_resultados


# --- Alta y edición --------------------------------------------------------------------------


def test_formulario_nuevo_trae_argentina_con_prefijo(ingresada) -> None:
    html = ingresada.get("/clientas/nueva").get_data(as_text=True)
    assert '<option value="AR" data-prefijo="+54 9" selected>Argentina</option>' in html
    assert '<span class="prefijo" id="prefijo">+54 9</span>' in html


def test_errores_quedan_marcados_y_se_conserva_lo_escrito(ingresada) -> None:
    respuesta = _agregar(ingresada, nombre="", apellido="Ruiz", telefono="123")
    html = respuesta.get_data(as_text=True)
    assert respuesta.status_code == 422
    assert "Falta el nombre." in html
    assert "no es válido para el país elegido" in html
    assert 'value="Ruiz"' in html
    assert 'value="123"' in html


def test_telefono_repetido_muestra_de_quien_es(ingresada) -> None:
    _agregar(ingresada, nombre="Ana", apellido="Ruiz", telefono="11 2233 4455")
    respuesta = _agregar(ingresada, nombre="Lucía", apellido="Gómez", telefono="011 15 2233-4455")
    html = respuesta.get_data(as_text=True)
    assert respuesta.status_code == 422
    assert "Ese teléfono ya es de Ana Ruiz." in html
    assert '<a href="/clientas/1/editar">Ver a Ana Ruiz</a>' in html


def test_editar_trae_los_datos_y_guarda(ingresada) -> None:
    _agregar(ingresada, nombre="Sofía", apellido="Díaz", telefono="94 123 456", pais="UY")
    html = ingresada.get("/clientas/1/editar").get_data(as_text=True)
    assert 'value="Sofía"' in html
    assert 'value="94 123 456"' in html
    assert '<option value="UY" data-prefijo="+598" selected>Uruguay</option>' in html
    assert "Guardar cambios" in html

    respuesta = ingresada.post(
        "/clientas/1/editar",
        data={"nombre": "Sofía", "apellido": "Díaz Rey", "telefono": "11 5555 6666", "pais": "AR", "csrf": _csrf(ingresada)},
    )
    assert respuesta.status_code == 302
    lista = ingresada.get("/clientas").get_data(as_text=True)
    assert "Se guardaron los cambios de Sofía Díaz Rey." in lista
    assert "+54 9 11 5555-6666" in lista


def test_editar_clienta_inexistente(ingresada) -> None:
    assert ingresada.get("/clientas/99/editar").status_code == 404


def test_homonima_avisa_sin_frenar(ingresada) -> None:
    _agregar(ingresada, nombre="María", apellido="Pérez")
    respuesta = _agregar(ingresada, nombre="maria", apellido="perez", telefono="11 2233 4455")
    assert respuesta.status_code == 302
    html = ingresada.get("/clientas").get_data(as_text=True)
    assert "ya hay otra clienta que se llama Maria Perez" in html


def test_pais_desconocido_se_toma_como_argentina(ingresada) -> None:
    respuesta = _agregar(ingresada, nombre="Ana", apellido="Ruiz", telefono="11 2233 4455", pais="ZZ")
    assert respuesta.status_code == 302
    assert "+54 9 11 2233-4455" in ingresada.get("/clientas").get_data(as_text=True)


# --- Arranque ------------------------------------------------------------------------------


def test_arranque_sin_config_explica_que_hacer(tmp_path, capsys) -> None:
    assert main_web(["--config", str(tmp_path / "config.json")]) == 1
    assert "config.example.json" in capsys.readouterr().err


def test_arranque_con_config_levanta_en_localhost(tmp_path, monkeypatch, capsys) -> None:
    import json

    ruta = tmp_path / "config.json"
    ruta.write_text(
        json.dumps(
            {
                "zona_horaria": "America/Argentina/Buenos_Aires",
                "fecha_implementacion": "2026-12-01",
                "password_local": CONTRASENA,
                "empleadas": [
                    {
                        "id": 1,
                        "nombre": "Elena",
                        "color_id": "1",
                        "bloque_habitual_min": 90,
                        "horarios_por_dia": {"martes": {"inicio": "15:00", "fin": "19:30"}},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    llamadas = []
    hilos = []

    esperas = []

    class HiloFalso:
        def __init__(self, target, name, daemon):
            hilos.append((target.__self__, name, daemon))

        def start(self):
            pass

        def join(self, timeout=None):
            esperas.append(timeout)

    class ServidorFalso:
        def __init__(self, host, puerto, app, threaded):
            llamadas.append({"host": host, "port": puerto, "threaded": threaded})
            self.app = app

        def serve_forever(self):
            # Mientras anda, deja en datos/ cómo reconocerlo (para el programa de escritorio)
            info = json.loads((tmp_path / "datos" / "servidor.json").read_text(encoding="utf-8"))
            assert info["puerto"] == 5050 and len(info["token"]) > 20 and info["version"]
            estado = self.app.test_client().get("/sistema/estado").get_json()
            assert estado == {"sistema": "turnos", "version": info["version"]}

    monkeypatch.setattr("turnos.web.__main__.make_server", ServidorFalso)
    monkeypatch.setattr("turnos.web.__main__.threading.Thread", HiloFalso)
    assert main_web(["--config", str(ruta), "--puerto", "5050"]) == 0
    assert llamadas == [{"host": "127.0.0.1", "port": 5050, "threaded": True}]
    assert not (tmp_path / "datos" / "servidor.json").exists()  # al cerrar se saca
    assert (tmp_path / "datos" / "turnos.db").exists()
    assert (tmp_path / "datos" / ".clave_sesion").exists()
    salida = capsys.readouterr().out
    assert "http://127.0.0.1:5050" in salida and "Sincronizando con Google Calendar cada 15 s" in salida
    # La sincronización corre en segundo plano y se le pide parar al cerrar la pantalla (RNF4)
    [(proceso, nombre, daemon)] = hilos
    assert nombre == "sincronizacion" and daemon and proceso.detener.is_set()
    assert esperas == [20]  # espera a que suelte el turno: así se puede migrar apenas se cierra

    hilos.clear()
    assert main_web(["--config", str(ruta), "--puerto", "5050", "--sin-sincronizar"]) == 0
    assert hilos == []


def test_la_barra_muestra_el_estado_de_la_sincronizacion(ingresada) -> None:
    html = ingresada.get("/clientas").get_data(as_text=True)
    assert 'class="estado-sync apagada"' in html and "Calendar sin sincronizar" in html


def test_el_foco_va_al_primer_campo_con_error(ingresada) -> None:
    html = _agregar(ingresada, nombre="Ana", apellido="", telefono="123").get_data(as_text=True)
    assert re.search(r'id="telefono"[^>]*autofocus', html)
    assert not re.search(r'id="nombre"[^>]*autofocus', html)
    assert re.search(r'id="nombre"[^>]*autofocus', ingresada.get("/clientas/nueva").get_data(as_text=True))


def test_no_arranca_si_ya_hay_otro_sistema_abierto(tmp_path, capsys) -> None:
    import json
    import socket

    from turnos.config import config_a_dict

    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps(config_a_dict(_config())), encoding="utf-8")
    with socket.socket() as ocupado:
        ocupado.bind(("127.0.0.1", 0))
        ocupado.listen()
        puerto = ocupado.getsockname()[1]
        assert main_web(["--config", str(ruta), "--puerto", str(puerto), "--sin-sincronizar"]) == 1
    assert "ya hay un sistema abierto" in capsys.readouterr().err
