"""Pruebas del sistema como programa de Windows (RNF4: arranca solo al prender la PC)."""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from werkzeug.serving import make_server

from turnos import escritorio
from turnos.config import cargar_config_desde_dict
from turnos.escritorio import (
    ARCHIVO_CANDADO,
    ARCHIVO_LOG,
    ARCHIVO_SERVIDOR,
    Candado,
    ErrorDeInstalacion,
    Herramientas,
    InfoServidor,
    Pantalla,
    Ventana,
    abrir,
    abrir_ventana,
    acomodar_ventana,
    apagar,
    borrar_info,
    buscar_navegador,
    comando_para_relanzar,
    comando_ventana,
    consultar,
    desinstalar,
    esperar_que_responda,
    guardar_info,
    huella_del_codigo,
    instalar,
    leer_info,
    pedir_apagado,
    programa_python,
)
from turnos.web import crear_app

URL = "http://127.0.0.1:5000/"


def _config():
    return cargar_config_desde_dict({
        "zona_horaria": "America/Argentina/Buenos_Aires", "fecha_implementacion": "2026-12-01",
        "password_local": "clave", "empleadas": [
            {"id": 1, "nombre": "Elena", "color_id": "1", "bloque_habitual_min": 60,
             "horarios_por_dia": {"martes": {"inicio": "15:00", "fin": "19:30"}}}],
    })


# ---------------------------------------------------------------- huella del código
def test_la_huella_cambia_solo_si_cambia_el_codigo(tmp_path) -> None:
    (tmp_path / "web").mkdir()
    (tmp_path / "a.py").write_text("print('hola')", encoding="utf-8")
    (tmp_path / "web" / "b.html").write_text("<p>hola</p>", encoding="utf-8")
    antes = huella_del_codigo(tmp_path)
    assert len(antes) == 16 and huella_del_codigo(tmp_path) == antes

    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "a.cpython-313.pyc").write_bytes(b"\0basura")
    (tmp_path / "web" / "foto.png").write_bytes(b"\x89PNG")
    assert huella_del_codigo(tmp_path) == antes  # ni los compilados ni las imágenes

    (tmp_path / "web" / "b.html").write_text("<p>chau</p>", encoding="utf-8")
    assert huella_del_codigo(tmp_path) != antes


def test_la_huella_del_sistema_real_es_estable() -> None:
    assert huella_del_codigo() == huella_del_codigo()


# ---------------------------------------------------------------- lo que deja el sistema al arrancar
def test_info_del_servidor(tmp_path) -> None:
    ruta = tmp_path / "datos" / ARCHIVO_SERVIDOR
    assert leer_info(ruta) is None
    info = InfoServidor(puerto=5000, token="secreto", version="abc", pid=123)
    guardar_info(ruta, info)
    assert leer_info(ruta) == info
    borrar_info(ruta, "otro-token")  # el de otro sistema no se toca
    assert ruta.exists()
    borrar_info(ruta, "secreto")
    assert not ruta.exists()
    ruta.write_text("{roto", encoding="utf-8")
    assert leer_info(ruta) is None


# ---------------------------------------------------------------- Python sin ventana negra y navegador
def test_en_windows_usa_pythonw_si_esta(tmp_path) -> None:
    python = tmp_path / "python.exe"
    python.write_bytes(b"")
    assert programa_python(str(python), "nt") == str(python)
    (tmp_path / "pythonw.exe").write_bytes(b"")
    assert programa_python(str(python), "nt") == str(tmp_path / "pythonw.exe")
    assert programa_python(str(python), "posix") == str(python)


def test_busca_chrome_y_si_no_edge() -> None:
    entorno = {"PROGRAMFILES": r"C:\Program Files", "PROGRAMFILES(X86)": r"C:\Program Files (x86)",
               "LOCALAPPDATA": r"C:\Users\Nico\AppData\Local"}
    chrome = Path(entorno["LOCALAPPDATA"]) / "Google/Chrome/Application/chrome.exe"
    edge = Path(entorno["PROGRAMFILES(X86)"]) / "Microsoft/Edge/Application/msedge.exe"
    assert buscar_navegador(entorno, lambda ruta: ruta in (chrome, edge)) == chrome
    assert buscar_navegador(entorno, lambda ruta: ruta == edge) == edge
    assert buscar_navegador(entorno, lambda ruta: False) is None
    assert buscar_navegador({}, lambda ruta: True) is None
    assert comando_ventana(chrome, URL) == [str(chrome), "--app=" + URL]  # su propia ventana, sin pestañas


# ---------------------------------------------------------------- a pantalla completa
GMAIL = Ventana(1, "Recibidos - Gmail - Google Chrome", False)


class PantallaFalsa:
    """Las ventanas que «hay» cada vez que se miran (la última se repite) y las que se maximizaron."""

    def __init__(self, *momentos, no_deja_verlas=False, no_deja_maximizar=False, no_deja_agrupar=False) -> None:
        self.momentos = [list(momento) for momento in momentos]
        self.maximizadas: list[int] = []
        self.agrupadas: list[int] = []
        self.no_deja_verlas = no_deja_verlas
        self.no_deja_maximizar = no_deja_maximizar
        self.no_deja_agrupar = no_deja_agrupar

    def pantalla(self) -> Pantalla:
        def ventanas():
            if self.no_deja_verlas:
                raise OSError("Acceso denegado")
            return self.momentos.pop(0) if len(self.momentos) > 1 else self.momentos[0]

        def maximizar(id_ventana):
            if self.no_deja_maximizar:
                raise OSError("Acceso denegado")
            self.maximizadas.append(id_ventana)

        def agrupar(id_ventana):
            if self.no_deja_agrupar:
                raise OSError("Acceso denegado")
            self.agrupadas.append(id_ventana)

        return Pantalla(ventanas=ventanas, maximizar=maximizar, agrupar=agrupar)


def _lanzar(lanzados):
    return lambda comando, **opciones: lanzados.append(comando)


def test_la_ventana_abre_a_pantalla_completa() -> None:
    f = PantallaFalsa([GMAIL], [GMAIL, Ventana(2, "Entrar · AgenditaMia", False)])
    lanzados = []
    abrir_ventana(URL, navegador=Path("chrome.exe"), lanzar=_lanzar(lanzados), pantalla=f.pantalla())
    assert lanzados == [["chrome.exe", "--app=" + URL]]
    assert f.maximizadas == [2]  # la del sistema; la de Gmail queda como estaba
    assert f.agrupadas == [2]  # va en el botón del ícono anclado de la barra de tareas
    # El ícono y el Inicio de Windows (al prender la PC corre lo mismo que el ícono) abren la ventana con esto
    assert Herramientas().ventana is abrir_ventana


def test_espera_a_que_cargue_y_no_toca_las_que_ya_estaban() -> None:
    vieja = Ventana(1, "Agenda · AgenditaMia", False)  # otra ventana del sistema que ya estaba abierta
    f = PantallaFalsa([vieja], [vieja, Ventana(2, "127.0.0.1:5000/", False)],  # todavía cargando
                      [vieja, Ventana(2, "Agenda · AgenditaMia", False)])
    esperas = []
    assert acomodar_ventana(f.pantalla(), {1}, dormir=esperas.append) is True
    assert f.maximizadas == f.agrupadas == [2] and len(esperas) == 2


def test_si_ya_abre_maximizada_no_la_toca() -> None:
    f = PantallaFalsa([Ventana(7, "Agenda · AgenditaMia", True)])  # el navegador ya la recordaba así
    assert acomodar_ventana(f.pantalla(), set(), dormir=lambda segundos: None) is True
    assert f.maximizadas == [] and f.agrupadas == [7]


def test_si_no_aparece_deja_de_esperar() -> None:
    ahora = [0.0]

    def dormir(segundos):
        ahora[0] += segundos

    f = PantallaFalsa([GMAIL])  # una ventana nueva, pero no es la del sistema
    assert acomodar_ventana(f.pantalla(), set(), espera=5, dormir=dormir, reloj=lambda: ahora[0]) is False
    assert f.maximizadas == f.agrupadas == [] and ahora[0] >= 5


def test_si_windows_no_deja_igual_abre_la_ventana(capsys) -> None:
    lanzados = []
    abrir_ventana(URL, navegador=Path("chrome.exe"), lanzar=_lanzar(lanzados),
                  pantalla=PantallaFalsa([], no_deja_verlas=True).pantalla())
    f = PantallaFalsa([], [Ventana(2, "Agenda · AgenditaMia", False)], no_deja_maximizar=True)
    abrir_ventana(URL, navegador=Path("chrome.exe"), lanzar=_lanzar(lanzados), pantalla=f.pantalla())
    assert len(lanzados) == 2 and f.maximizadas == []
    assert capsys.readouterr().err.count("pantalla completa") == 2
    # Si no la deja juntar con el ícono anclado, igual la maximiza
    f = PantallaFalsa([], [Ventana(3, "Agenda · AgenditaMia", False)], no_deja_agrupar=True)
    abrir_ventana(URL, navegador=Path("chrome.exe"), lanzar=_lanzar(lanzados), pantalla=f.pantalla())
    assert f.maximizadas == [3] and "barra de tareas" in capsys.readouterr().err


def test_los_tipos_de_windows_tienen_la_forma_de_windows() -> None:
    import ctypes
    import uuid

    t = escritorio._tipos_com()
    clave = "886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"  # IID_IPropertyStore
    assert bytes(t.guid(clave)) == uuid.UUID(clave).bytes_le  # como está en la memoria de Windows
    assert ctypes.sizeof(t.PROPERTYKEY) == 20
    assert ctypes.sizeof(t.PROPVARIANT) == 8 + 2 * ctypes.sizeof(ctypes.c_void_p)  # 24 en Windows de 64 bits
    valor = t.PROPVARIANT(vt=31, texto=escritorio.APP_ID)
    assert (valor.vt, valor.texto) == (31, "MiAgendita.Turnos")


def test_anclada_desde_la_ventana_abre_el_programa(tmp_path) -> None:
    """El ícono anclado desde la ventana corre el archivo del programa: anda desde cualquier carpeta."""
    comando = comando_para_relanzar(r"C:\Program Files\Python313\pythonw.exe")
    assert comando == f'"C:\\Program Files\\Python313\\pythonw.exe" {escritorio.CODIGO / "escritorio.py"}'
    resultado = subprocess.run([sys.executable, str(escritorio.CODIGO / "escritorio.py"), "--help"], cwd=tmp_path,
                               capture_output=True, text=True, check=False)
    assert resultado.returncode == 0 and "instalar" in resultado.stdout


def test_todas_las_paginas_dicen_agenditamia_en_el_titulo() -> None:
    """Es como se reconoce la ventana del sistema para ponerla a pantalla completa."""
    titulos = []
    for plantilla in sorted((escritorio.CODIGO / "web" / "templates").glob("*.html")):
        titulos += re.findall(r"{% block titulo %}(.*?){% endblock %}", plantilla.read_text(encoding="utf-8"), re.S)
    assert len(titulos) >= 14
    assert all(escritorio.TITULO_VENTANA in titulo for titulo in titulos), titulos


# ---------------------------------------------------------------- candado
def test_el_candado_no_deja_abrir_dos_veces(tmp_path) -> None:
    ruta = tmp_path / ARCHIVO_CANDADO
    primero, segundo = Candado(ruta), Candado(ruta)
    assert primero.tomar() and not segundo.tomar()
    primero.soltar()
    assert segundo.tomar()
    segundo.soltar()
    # Uno que quedó de una vez que se cortó (la PC se apagó justo) no traba para siempre
    ruta.write_text("1", encoding="utf-8")
    viejo = time.time() - 600
    os.utime(ruta, (viejo, viejo))
    assert Candado(ruta).tomar()


# ---------------------------------------------------------------- abrir
class ProcesoFalso:
    def __init__(self) -> None:
        self.terminado = None

    def poll(self):
        return self.terminado


class Falsos:
    """Herramientas falsas: anota lo que se hizo."""

    def __init__(self, consultas, *, huella="v2", responde=True, ocupado=False, apaga=True) -> None:
        self.consultas = list(consultas)
        self.hechos: list[tuple] = []
        self.huella = huella
        self.responde = responde
        self.ocupado = ocupado
        self.apaga = apaga

    def herramientas(self) -> Herramientas:
        def consultar_(puerto):
            return self.consultas.pop(0) if self.consultas else None

        def esperar(puerto, proceso=None, consultar=None):
            self.hechos.append(("esperar", proceso is not None))
            return {"sistema": "turnos", "version": self.huella} if self.responde else None

        def arrancar(carpeta, puerto):
            self.hechos.append(("arrancar", puerto))
            return ProcesoFalso()

        def pedir(puerto, token):
            self.hechos.append(("apagar", token))
            return True

        return Herramientas(
            consultar=consultar_, pedir_apagado=pedir, puerto_ocupado=lambda puerto: self.ocupado,
            arrancar=arrancar, esperar=esperar, esperar_apagado=lambda puerto: self.apaga,
            ventana=lambda url: self.hechos.append(("ventana", url)),
            avisar=lambda texto: self.hechos.append(("aviso", texto)), huella=lambda: self.huella,
        )


def test_si_no_estaba_andando_lo_arranca_y_muestra_la_ventana(tmp_path) -> None:
    f = Falsos([None])
    assert abrir(tmp_path, 5000, f.herramientas()) == 0
    assert f.hechos == [("arrancar", 5000), ("esperar", True), ("ventana", URL)]
    assert not (tmp_path / "datos" / ARCHIVO_CANDADO).exists()  # suelta el candado


def test_si_ya_estaba_andando_solo_muestra_la_ventana(tmp_path) -> None:
    f = Falsos([{"sistema": "turnos", "version": "v2"}])
    assert abrir(tmp_path, 5000, f.herramientas()) == 0
    assert f.hechos == [("ventana", URL)]


def test_despues_de_actualizar_lo_reinicia_con_el_codigo_nuevo(tmp_path) -> None:
    guardar_info(tmp_path / "datos" / ARCHIVO_SERVIDOR, InfoServidor(5000, "token-viejo", "v1", 99))
    f = Falsos([{"sistema": "turnos", "version": "v1"}], huella="v2")
    assert abrir(tmp_path, 5000, f.herramientas()) == 0
    assert f.hechos == [("apagar", "token-viejo"), ("arrancar", 5000), ("esperar", True), ("ventana", URL)]


def test_si_no_lo_puede_reiniciar_avisa(tmp_path) -> None:
    f = Falsos([{"sistema": "turnos", "version": "v1"}], huella="v2")  # sin datos/servidor.json
    assert abrir(tmp_path, 5000, f.herramientas()) == 1
    [(que, texto)] = f.hechos
    assert que == "aviso" and "no se pudo reiniciar solo" in texto and "turnos.escritorio apagar" in texto


def test_si_hay_otro_programa_en_el_puerto_avisa_y_no_abre(tmp_path) -> None:
    f = Falsos([{}])
    assert abrir(tmp_path, 5000, f.herramientas()) == 1
    [(que, texto)] = f.hechos
    assert que == "aviso" and "otro programa usando el puerto 5000" in texto


def test_si_esta_arrancando_lo_espera_sin_arrancar_otro(tmp_path) -> None:
    f = Falsos([None], ocupado=True)
    assert abrir(tmp_path, 5000, f.herramientas()) == 0
    assert f.hechos == [("esperar", False), ("ventana", URL)]


def test_si_no_arranca_muestra_el_error_del_log(tmp_path) -> None:
    (tmp_path / "datos").mkdir()
    (tmp_path / "datos" / ARCHIVO_LOG).write_text("arrancando\nERROR: no se encontró config.json\n",
                                                  encoding="utf-8")
    f = Falsos([None], responde=False)
    assert abrir(tmp_path, 5000, f.herramientas()) == 1
    texto = f.hechos[-1][1]
    assert "No se pudo abrir el sistema" in texto and "no se encontró config.json" in texto
    assert ARCHIVO_LOG in texto
    assert ("ventana", URL) not in f.hechos


def test_doble_clic_el_segundo_espera_al_primero(tmp_path) -> None:
    (tmp_path / "datos").mkdir()
    (tmp_path / "datos" / ARCHIVO_CANDADO).write_text("1", encoding="utf-8")  # otro lo está abriendo
    f = Falsos([None])
    assert abrir(tmp_path, 5000, f.herramientas()) == 0
    assert f.hechos == [("esperar", False), ("ventana", URL)]  # no arranca otro


def test_apagar(tmp_path, capsys) -> None:
    f = Falsos([None])
    assert apagar(tmp_path, 5000, f.herramientas()) == 0
    assert "no estaba abierto" in capsys.readouterr().out
    guardar_info(tmp_path / "datos" / ARCHIVO_SERVIDOR, InfoServidor(5000, "tok", "v2", 1))
    f = Falsos([{"sistema": "turnos", "version": "v2"}])
    assert apagar(tmp_path, 5000, f.herramientas()) == 0
    assert f.hechos == [("apagar", "tok")] and "se cerró" in capsys.readouterr().out


def test_esperar_se_corta_si_el_proceso_se_cerro() -> None:
    proceso = ProcesoFalso()
    proceso.terminado = 1
    assert esperar_que_responda(5000, proceso, consultar=lambda puerto: None, dormir=lambda s: None) is None
    vueltas = iter([None, None, {"sistema": "turnos"}])
    assert esperar_que_responda(5000, ProcesoFalso(), consultar=lambda puerto: next(vueltas),
                                dormir=lambda s: None) == {"sistema": "turnos"}


# ---------------------------------------------------------------- con el sistema de verdad
@pytest.fixture
def sistema_andando(tmp_path):
    apagado = threading.Event()
    app = crear_app(_config(), tmp_path / "datos" / "turnos.db", clave_secreta="x", version="v-test",
                    apagar=apagado.set, token_apagado="el-token")
    servidor = make_server("127.0.0.1", 0, app, threaded=True)
    hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
    hilo.start()
    yield servidor.server_port, apagado
    servidor.shutdown()
    hilo.join(timeout=5)


def test_reconoce_al_sistema_y_lo_apaga_con_el_token(sistema_andando) -> None:
    puerto, apagado = sistema_andando
    assert consultar(puerto) == {"sistema": "turnos", "version": "v-test"}
    assert not pedir_apagado(puerto, "otro-token") and not apagado.is_set()
    assert pedir_apagado(puerto, "el-token")
    assert apagado.wait(timeout=3)


def test_sin_nada_en_el_puerto_consultar_da_none() -> None:
    with __import__("socket").socket() as libre:
        libre.bind(("127.0.0.1", 0))
        puerto = libre.getsockname()[1]
    assert consultar(puerto, espera=0.5) is None


def test_el_estado_no_pide_contrasena_y_el_apagado_pide_token(tmp_path) -> None:
    apagado = threading.Event()
    app = crear_app(_config(), tmp_path / "t.db", clave_secreta="x", version="abc", apagar=apagado.set,
                    token_apagado="tok")
    navegador = app.test_client()
    assert navegador.get("/sistema/estado").get_json() == {"sistema": "turnos", "version": "abc"}
    assert navegador.post("/sistema/apagar", data={"token": "mal"}).status_code == 403  # sin CSRF ni sesión
    assert navegador.post("/sistema/apagar", data={"token": "tok"}).status_code == 200
    assert apagado.wait(timeout=3)
    sin_apagado = crear_app(_config(), tmp_path / "t2.db", clave_secreta="x").test_client()
    assert sin_apagado.post("/sistema/apagar", data={"token": ""}).status_code == 404


def test_la_ventana_tiene_nombre_e_icono_de_programa(tmp_path) -> None:
    navegador = crear_app(_config(), tmp_path / "t.db", clave_secreta="x").test_client()
    respuesta = navegador.get("/static/manifest.webmanifest")
    assert respuesta.status_code == 200 and respuesta.mimetype == "application/manifest+json"
    manifiesto = json.loads(respuesta.get_data(as_text=True))
    assert manifiesto["name"] == "AgenditaMia" and manifiesto["display"] == "standalone"
    for icono in manifiesto["icons"]:
        assert navegador.get(f"/static/{icono['src']}").status_code == 200
    assert navegador.get("/static/icono.ico").status_code == 200
    html = navegador.get("/ingresar").get_data(as_text=True)
    assert 'rel="manifest"' in html and 'rel="apple-touch-icon"' in html


def test_la_marca_es_agenditamia(tmp_path) -> None:
    app = crear_app(_config(), tmp_path / "t.db", clave_secreta="x")
    app.config["TESTING"] = True
    navegador = app.test_client()
    html = navegador.get("/ingresar").get_data(as_text=True)
    assert '<h1 class="logo-grande">AgenditaMia</h1>' in html and "<title>Entrar · AgenditaMia</title>" in html
    assert "Sistema de turnos" not in html
    with navegador.session_transaction() as sesion:
        sesion["ingresada"], sesion["csrf"] = True, "x"
    html = navegador.get("/clientas").get_data(as_text=True)
    assert 'class="logo-app"' in html and "</svg>AgenditaMia</span>" in html
    assert "<title>Clientas · AgenditaMia</title>" in html


# ---------------------------------------------------------------- accesos directos
def _correr_falso(llamadas, *, codigo=0, salida="", error=""):
    def correr(comando, **opciones):
        llamadas.append((comando, opciones))
        return subprocess.CompletedProcess(comando, codigo, stdout=salida, stderr=error)
    return correr


def _script(comando) -> str:
    return base64.b64decode(comando[comando.index("-EncodedCommand") + 1]).decode("utf-16-le")


def test_instalar_crea_los_accesos_directos(tmp_path) -> None:
    llamadas = []
    # PowerShell devuelve las rutas escapadas (así las tildes no dependen de la consola)
    salida = ("-Desktop|C%3A%5CUsers%5CJulieta%5CDesktop%5CTurnos.lnk\n"  # el de antes
              "Desktop|C%3A%5CUsers%5CJulieta%5COneDrive%20-%20Est%C3%A9tica%5CEscritorio%5CAgenditaMia.lnk\n"
              "Programs|C%3A%5CUsers%5CJulieta%5CStart%20Menu%5CPrograms%5CAgenditaMia.lnk\n"
              "Startup|C%3A%5CUsers%5CJulieta%5CStart%20Menu%5CPrograms%5CStartup%5CAgenditaMia.lnk\n")
    preparados = []
    hecho = instalar(tmp_path, programa=r"C:\Python313\pythonw.exe", correr=_correr_falso(llamadas, salida=salida),
                     preparar=preparados.append)
    assert [lugar for lugar, _ in hecho.creados] == ["Desktop", "Programs", "Startup"]
    assert hecho.creados[0][1] == "C:\\Users\\Julieta\\OneDrive - Estética\\Escritorio\\AgenditaMia.lnk"
    assert hecho.creados[2][1].endswith("Start Menu\\Programs\\Startup\\AgenditaMia.lnk")
    assert hecho.sacados == [("Desktop", "C:\\Users\\Julieta\\Desktop\\Turnos.lnk")]
    # A los nuevos se les pone el AppUserModelID de la ventana: anclado y abierto, un solo botón
    assert preparados == [ruta for _, ruta in hecho.creados] and hecho.sin_preparar == []
    [(comando, opciones)] = llamadas
    script = _script(comando)
    assert comando[0] == "powershell.exe" and "CreateShortcut" in script and "EscapeDataString" in script
    assert "Remove-Item" in script
    entorno = opciones["env"]
    assert entorno["TURNOS_LUGARES"] == "Desktop,Programs,Startup" and entorno["TURNOS_NOMBRE"] == "AgenditaMia"
    assert entorno["TURNOS_VIEJOS"] == "MiAgendita,Turnos,Anotada"
    assert entorno["TURNOS_TODOS"] == "Desktop,Programs,Startup"
    assert entorno["TURNOS_PROGRAMA"] == r"C:\Python313\pythonw.exe"
    assert entorno["TURNOS_ARGUMENTOS"] == "-m turnos.escritorio" and entorno["TURNOS_CARPETA"] == str(tmp_path)
    assert entorno["TURNOS_ICONO"] == str(tmp_path / "turnos" / "web" / "static" / "icono.ico")

    llamadas.clear()
    instalar(tmp_path, inicio=False, programa="pythonw.exe", correr=_correr_falso(llamadas), preparar=preparados.append)
    assert llamadas[0][1]["env"]["TURNOS_LUGARES"] == "Desktop,Programs"  # sin abrirse al prender la PC
    assert llamadas[0][1]["env"]["TURNOS_TODOS"] == "Desktop,Programs,Startup"  # el viejo se saca de todos lados

    def no_deja(ruta):
        raise OSError("Acceso denegado")

    hecho = instalar(tmp_path, programa="pythonw.exe", correr=_correr_falso([], salida=salida), preparar=no_deja)
    assert len(hecho.creados) == 3 and [motivo for _, motivo in hecho.sin_preparar] == ["Acceso denegado"] * 3


def test_el_icono_existe() -> None:
    assert escritorio.ICONO.is_file() and escritorio.ICONO.read_bytes()[:4] == b"\0\0\1\0"


def test_si_powershell_falla_explica_por_que(tmp_path) -> None:
    correr = _correr_falso([], codigo=1, error="Acceso denegado.\nmás detalle")
    with pytest.raises(ErrorDeInstalacion, match="Acceso denegado"):
        instalar(tmp_path, programa="pythonw.exe", correr=correr)


def test_desinstalar_saca_los_tres(tmp_path) -> None:
    llamadas = []
    desinstalar(correr=_correr_falso(llamadas, salida="Startup|C:\\x\\AgenditaMia.lnk\n"))
    [(comando, opciones)] = llamadas
    assert "Remove-Item" in _script(comando) and opciones["env"]["TURNOS_LUGARES"] == "Desktop,Programs,Startup"
    assert opciones["env"]["TURNOS_NOMBRES"] == "AgenditaMia,MiAgendita,Turnos,Anotada"  # también los de antes


@pytest.mark.skipif(os.name == "nt", reason="en Windows los crea de verdad")
def test_fuera_de_windows_no_instala(capsys) -> None:
    assert escritorio.main(["instalar"]) == 1
    assert "para Windows" in capsys.readouterr().err
