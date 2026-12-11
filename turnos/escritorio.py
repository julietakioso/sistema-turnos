"""El sistema de turnos como un programa de Windows (RNF4: arranca solo al prender la PC).

    py -m turnos.escritorio              abre el sistema en su propia ventana
    py -m turnos.escritorio instalar     accesos directos «AgenditaMia»: Escritorio, menú Inicio y al prender la PC
    py -m turnos.escritorio desinstalar  saca los accesos directos
    py -m turnos.escritorio apagar       cierra el sistema (espera a que la sincronización termine su pasada)

Al abrir: si el sistema no estaba andando, lo arranca escondido (sin la ventana negra) y espera a que responda;
si estaba andando con otro código (después de actualizar), lo reinicia solo. Después abre la ventana con Chrome o
Edge en modo aplicación, sin pestañas ni barra de direcciones, y la pone a pantalla completa (maximizada), con el
ícono y al prender la PC. En la barra de tareas va en el mismo botón que el ícono anclado. Cerrar la ventana no
lo apaga: sigue sincronizando con el Calendar, y el ícono vuelve a mostrar la ventana al instante.

Solo usa la biblioteca estándar de Python: los accesos directos se crean con PowerShell, que viene con Windows.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

CODIGO = Path(__file__).resolve().parent  # turnos/
CARPETA = CODIGO.parent  # la del proyecto: config.json, credenciales/ y datos/
PUERTO = 5000
NOMBRE_ACCESO = "AgenditaMia"
NOMBRES_VIEJOS = ("MiAgendita", "Turnos", "Anotada")  # los de antes: «instalar» los saca (si no, se abriría dos veces)
ICONO = CODIGO / "web" / "static" / "icono.ico"

ARCHIVO_SERVIDOR = "servidor.json"  # en datos/: lo deja el sistema al arrancar (token para apagarlo y versión)
ARCHIVO_LOG = "servidor.log"  # en datos/: lo que el sistema escondido escribiría en la ventana negra
ARCHIVO_CANDADO = "abriendo.lock"  # en datos/: para que dos doble clic no arranquen dos sistemas
MAX_LOG = 1_000_000  # bytes: al pasarse, el log viejo queda como servidor.log.1
CANDADO_VENCIDO = 120.0  # segundos: un candado más viejo quedó de una vez que se cortó

ESPERA_ARRANQUE = 60.0  # segundos para que el sistema responda (recién prendida la PC puede tardar)
ESPERA_APAGADO = 45.0  # la sincronización puede tardar hasta 20 s en terminar su pasada
CADA = 0.3

EXTENSIONES_CODIGO = (".py", ".html", ".css", ".js", ".json", ".webmanifest")

# Dónde crear los accesos directos (nombres de [Environment]::GetFolderPath) y cómo se le dice a cada lugar.
LUGARES = {"Desktop": "el Escritorio", "Programs": "el menú Inicio", "Startup": "al prender la PC"}

# Para que no aparezca la ventana negra (solo existen en Windows).
_SIN_CONSOLA = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

Consultar = Callable[[int], "dict | None"]


class ErrorDeInstalacion(Exception):
    """No se pudieron crear (o sacar) los accesos directos."""


# ==================================================================== la versión del código
def huella_del_codigo(carpeta: Path = CODIGO) -> str:
    """Una huella del código del sistema: cambia al actualizarlo (``git pull``), así el programa sabe que tiene
    que reiniciar el sistema que quedó andando con el código de antes."""
    huella = hashlib.sha256()
    for archivo in sorted(carpeta.rglob("*")):
        if archivo.suffix in EXTENSIONES_CODIGO and "__pycache__" not in archivo.parts and archivo.is_file():
            huella.update(archivo.relative_to(carpeta).as_posix().encode("utf-8") + b"\0")
            huella.update(archivo.read_bytes() + b"\0")
    return huella.hexdigest()[:16]


# ==================================================================== lo que deja el sistema al arrancar
@dataclass(frozen=True)
class InfoServidor:
    puerto: int
    token: str  # para pedirle que se apague: solo lo puede leer quien usa esta PC
    version: str
    pid: int


def guardar_info(ruta: Path, info: InfoServidor) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_suffix(".tmp")
    temporal.write_text(json.dumps(asdict(info)), encoding="utf-8")
    os.replace(temporal, ruta)


def leer_info(ruta: Path) -> InfoServidor | None:
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        return InfoServidor(puerto=int(datos["puerto"]), token=str(datos["token"]), version=str(datos["version"]),
                            pid=int(datos["pid"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def borrar_info(ruta: Path, token: str) -> None:
    """Lo saca al cerrar, si sigue siendo el suyo (no el de otro sistema que arrancó después)."""
    info = leer_info(ruta)
    if info is not None and info.token == token:
        ruta.unlink(missing_ok=True)


# ==================================================================== hablar con el sistema
_SIN_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 127.0.0.1 nunca va por un proxy


def consultar(puerto: int, espera: float = 3.0) -> dict | None:
    """Lo que responde el sistema en ``/sistema/estado``. ``None`` si no hay nada escuchando en ese puerto; ``{}``
    si responde otra cosa (otro programa, o un sistema de antes de este cambio)."""
    try:
        respuesta = _SIN_PROXY.open(f"http://127.0.0.1:{puerto}/sistema/estado", timeout=espera)
    except urllib.error.HTTPError:
        return {}
    except OSError:  # no hay nada escuchando (o no contesta todavía)
        return None
    with respuesta:
        try:
            datos = json.loads(respuesta.read().decode("utf-8"))
        except (ValueError, UnicodeDecodeError, OSError):
            return {}
    return datos if isinstance(datos, dict) and datos.get("sistema") == "turnos" else {}


def pedir_apagado(puerto: int, token: str) -> bool:
    datos = urllib.parse.urlencode({"token": token}).encode("ascii")
    pedido = urllib.request.Request(f"http://127.0.0.1:{puerto}/sistema/apagar", data=datos, method="POST")
    try:
        with _SIN_PROXY.open(pedido, timeout=5) as respuesta:
            return respuesta.status == 200
    except OSError:
        return False


def puerto_ocupado(puerto: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as prueba:
        prueba.settimeout(0.5)
        return prueba.connect_ex(("127.0.0.1", puerto)) == 0


def esperar_que_responda(puerto: int, proceso: subprocess.Popen | None = None, *, espera: float = ESPERA_ARRANQUE,
                         consultar: Consultar = consultar, dormir: Callable[[float], None] = time.sleep,
                         reloj: Callable[[], float] = time.monotonic) -> dict | None:
    """Espera a que el sistema conteste. ``None`` si no contestó a tiempo o si el proceso se cerró (ver el log)."""
    limite = reloj() + espera
    while True:
        estado = consultar(puerto)
        if estado:
            return estado
        if proceso is not None and proceso.poll() is not None:
            return None
        if reloj() >= limite:
            return None
        dormir(CADA)


def esperar_que_se_apague(puerto: int, *, espera: float = ESPERA_APAGADO,
                          ocupado: Callable[[int], bool] = puerto_ocupado, dormir: Callable[[float], None] = time.sleep,
                          reloj: Callable[[], float] = time.monotonic) -> bool:
    limite = reloj() + espera
    while ocupado(puerto):
        if reloj() >= limite:
            return False
        dormir(CADA)
    return True


# ==================================================================== arrancar el sistema escondido
def programa_python(ejecutable: str = sys.executable, sistema: str = os.name) -> str:
    """En Windows, ``pythonw.exe`` (el mismo Python, sin la ventana negra) si está; si no, el de siempre."""
    actual = Path(ejecutable)
    if sistema == "nt":
        sin_consola = actual.with_name("pythonw.exe")
        if sin_consola.is_file():
            return str(sin_consola)
    return str(actual)


def _recortar_log(log: Path) -> None:
    try:
        if log.stat().st_size > MAX_LOG:
            os.replace(log, log.with_name(log.name + ".1"))
    except OSError:
        pass


def ultimas_lineas(log: Path, cuantas: int = 8) -> str:
    try:
        lineas = log.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(linea for linea in lineas[-cuantas:] if linea.strip())


def arrancar_servidor(carpeta: Path, puerto: int) -> subprocess.Popen:
    """``python -m turnos.web`` escondido, con lo que escribe en ``datos/servidor.log``."""
    datos = carpeta / "datos"
    datos.mkdir(parents=True, exist_ok=True)
    log = datos / ARCHIVO_LOG
    _recortar_log(log)
    entorno = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    opciones: dict = {"creationflags": _SIN_CONSOLA} if os.name == "nt" else {"start_new_session": True}
    with open(log, "ab") as salida:
        salida.write(f"\n=== {datetime.now():%d/%m/%Y %H:%M:%S} · se abre el sistema ===\n".encode("utf-8"))
        salida.flush()
        return subprocess.Popen(
            [programa_python(), "-m", "turnos.web", "--puerto", str(puerto), "--segundo-plano"],
            cwd=carpeta, stdin=subprocess.DEVNULL, stdout=salida, stderr=subprocess.STDOUT, env=entorno, **opciones,
        )


# ==================================================================== la ventana
def buscar_navegador(entorno: Mapping[str, str] = os.environ,
                     existe: Callable[[Path], bool] = Path.is_file) -> Path | None:
    """Chrome (el que más se usa) o, si no está, Edge, que viene con Windows."""
    bases = [entorno.get(variable) for variable in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
    for relativa in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"):
        for base in bases:
            if base and existe(Path(base) / relativa):
                return Path(base) / relativa
    return None


def comando_ventana(navegador: Path, url: str) -> list[str]:
    """Modo aplicación: una ventana propia, sin pestañas ni barra de direcciones (los links que abren otra
    pestaña, como el de Google, van a una ventana común del navegador)."""
    return [str(navegador), f"--app={url}"]


# ==================================================================== a pantalla completa (Windows)
TITULO_VENTANA = "AgenditaMia"  # está en el título de todas las páginas («Agenda · AgenditaMia»): así se la reconoce
CLASE_NAVEGADOR = "Chrome_WidgetWin_"  # así empieza la clase de las ventanas de Chrome y de Edge
ESPERA_VENTANA = 90.0  # segundos para que aparezca (recién prendida la PC, el navegador tarda en abrir)
_MAXIMIZADA = 3  # SW_MAXIMIZE: ocupa toda la pantalla y queda adelante


@dataclass(frozen=True)
class Ventana:
    id: int  # cómo la conoce Windows (HWND)
    titulo: str
    maximizada: bool


def ventanas_del_navegador() -> list[Ventana]:
    """Las ventanas visibles de Chrome y de Edge. Solo en Windows."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    al_recorrer = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [al_recorrer, wintypes.LPARAM]
    for funcion in (user32.IsWindowVisible, user32.IsZoomed, user32.GetWindowTextLengthW):
        funcion.argtypes = [wintypes.HWND]
    for funcion in (user32.GetClassNameW, user32.GetWindowTextW):
        funcion.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    ventanas: list[Ventana] = []

    def anotar(hwnd, _):
        if hwnd and user32.IsWindowVisible(hwnd):
            clase = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, clase, len(clase))
            if clase.value.startswith(CLASE_NAVEGADOR):
                titulo = ctypes.create_unicode_buffer(user32.GetWindowTextLengthW(hwnd) + 1)
                user32.GetWindowTextW(hwnd, titulo, len(titulo))
                ventanas.append(Ventana(int(hwnd), titulo.value, bool(user32.IsZoomed(hwnd))))
        return True

    user32.EnumWindows(al_recorrer(anotar), 0)
    return ventanas


def maximizar_ventana(id_ventana: int) -> None:
    """Como el botón de maximizar: toda la pantalla, con la barra de Windows y los botones de la ventana a la vista."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow(id_ventana, _MAXIMIZADA)


# ==================================================================== un solo botón en la barra de tareas (Windows)
# Windows junta en un botón las ventanas y los íconos anclados que tienen el mismo «AppUserModelID». La ventana es
# del navegador (tiene el suyo), así que el programa le pone el del sistema, el mismo de los accesos directos.
APP_ID = "MiAgendita.Turnos"  # interno: no cambia con la marca, así el ícono ya anclado sigue en el mismo botón
_FMTID_APPUSERMODEL = "9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"  # las propiedades System.AppUserModel.*
_PID_ID, _PID_RELANZAR, _PID_ICONO, _PID_NOMBRE = 5, 2, 3, 4  # ID, RelaunchCommand, ...IconResource, ...DisplayName
_IID_IPROPERTYSTORE = "886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"
_IID_IPERSISTFILE = "0000010B-0000-0000-C000-000000000046"
_CLSID_SHELLLINK = "00021401-0000-0000-C000-000000000046"


def comando_para_relanzar(programa: str | None = None) -> str:
    """Lo que abre el ícono si se ancla desde la ventana: el programa, como los accesos directos. Va con la ruta
    de este archivo porque ahí no se puede elegir la carpeta de trabajo (que ``-m turnos.escritorio`` necesita)."""
    return subprocess.list2cmdline([programa or programa_python(), str(CODIGO / "escritorio.py")])


def _tipos_com():  # noqa: ANN202
    """GUID, PROPERTYKEY y PROPVARIANT (este, solo para un texto) con la forma que tienen en Windows. Los tamaños
    no dependen de la compu, así se pueden probar en cualquiera."""
    import ctypes
    import uuid
    from types import SimpleNamespace

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16),
                    ("Data4", ctypes.c_ubyte * 8)]

    def guid(texto: str) -> GUID:
        u = uuid.UUID(texto)
        return GUID(u.fields[0], u.fields[1], u.fields[2], (ctypes.c_ubyte * 8)(*u.bytes[8:]))

    class PROPERTYKEY(ctypes.Structure):
        _fields_ = [("fmtid", GUID), ("pid", ctypes.c_uint32)]

    class PROPVARIANT(ctypes.Structure):
        _fields_ = [("vt", ctypes.c_uint16), ("reservado1", ctypes.c_uint16), ("reservado2", ctypes.c_uint16),
                    ("reservado3", ctypes.c_uint16), ("texto", ctypes.c_wchar_p), ("relleno", ctypes.c_void_p)]

    return SimpleNamespace(GUID=GUID, guid=guid, PROPERTYKEY=PROPERTYKEY, PROPVARIANT=PROPVARIANT)


def _com():  # noqa: ANN202
    """Lo justo de COM, con ctypes, para escribir propiedades «AppUserModel». Solo en Windows."""
    import ctypes
    from ctypes import wintypes
    from types import SimpleNamespace

    t = _tipos_com()
    GUID, guid, PROPERTYKEY, PROPVARIANT = t.GUID, t.guid, t.PROPERTYKEY, t.PROPVARIANT  # noqa: N806

    def metodo(objeto, indice: int, *argumentos, resultado=ctypes.HRESULT):  # noqa: ANN001, ANN202
        """El método número ``indice`` de la tabla de una interfaz COM (un error de Windows sale como OSError)."""
        tabla = ctypes.cast(objeto, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        return ctypes.WINFUNCTYPE(resultado, ctypes.c_void_p, *argumentos)(tabla[indice])

    def soltar(objeto) -> None:  # noqa: ANN001
        if objeto:
            metodo(objeto, 2, resultado=ctypes.c_ulong)(objeto)  # IUnknown::Release

    def poner_textos(almacen, textos: Mapping[int, str]) -> None:  # noqa: ANN001
        """IPropertyStore::SetValue y Commit, como hace Chrome con sus ventanas."""
        poner = metodo(almacen, 6, ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT))
        guardar = metodo(almacen, 7)
        for pid, texto in textos.items():
            clave = PROPERTYKEY(guid(_FMTID_APPUSERMODEL), pid)
            valor = PROPVARIANT(vt=31, texto=texto)  # VT_LPWSTR
            poner(almacen, ctypes.byref(clave), ctypes.byref(valor))
            guardar(almacen)

    ole32 = ctypes.OleDLL("ole32")
    ole32.CoInitialize.argtypes = [ctypes.c_void_p]
    try:
        ole32.CoInitialize(None)
    except OSError:  # ya estaba iniciado de otra forma: sirve igual
        pass
    return SimpleNamespace(ctypes=ctypes, wintypes=wintypes, ole32=ole32, GUID=GUID, guid=guid, metodo=metodo,
                           soltar=soltar, poner_textos=poner_textos)


def agrupar_ventana(id_ventana: int) -> None:
    """Le pone a la ventana el AppUserModelID del sistema: la barra de tareas la muestra en el botón del ícono
    anclado, no en otro aparte. Y si se ancla desde la ventana, el ícono abre el programa (no el navegador solo)."""
    com = _com()
    ctypes = com.ctypes
    shell32 = ctypes.OleDLL("shell32")
    shell32.SHGetPropertyStoreForWindow.argtypes = [com.wintypes.HWND, ctypes.POINTER(com.GUID),
                                                     ctypes.POINTER(ctypes.c_void_p)]
    almacen = ctypes.c_void_p()
    shell32.SHGetPropertyStoreForWindow(id_ventana, ctypes.byref(com.guid(_IID_IPROPERTYSTORE)), ctypes.byref(almacen))
    try:
        com.poner_textos(almacen, {_PID_ID: APP_ID, _PID_ICONO: f"{ICONO},0", _PID_RELANZAR: comando_para_relanzar(),
                                   _PID_NOMBRE: NOMBRE_ACCESO})
    finally:
        com.soltar(almacen)


def preparar_acceso(ruta: str) -> None:
    """Le pone al acceso directo (.lnk) el AppUserModelID del sistema, el mismo que se le pone a la ventana: así,
    anclado y abierto son un solo botón en la barra de tareas."""
    com = _com()
    ctypes, wintypes = com.ctypes, com.wintypes
    com.ole32.CoCreateInstance.argtypes = [ctypes.POINTER(com.GUID), ctypes.c_void_p, wintypes.DWORD,
                                           ctypes.POINTER(com.GUID), ctypes.POINTER(ctypes.c_void_p)]
    archivo, almacen = ctypes.c_void_p(), ctypes.c_void_p()
    com.ole32.CoCreateInstance(ctypes.byref(com.guid(_CLSID_SHELLLINK)), None, 1,  # CLSCTX_INPROC_SERVER
                               ctypes.byref(com.guid(_IID_IPERSISTFILE)), ctypes.byref(archivo))
    try:
        com.metodo(archivo, 5, ctypes.c_wchar_p, wintypes.DWORD)(archivo, ruta, 2)  # Load, STGM_READWRITE
        com.metodo(archivo, 0, ctypes.POINTER(com.GUID), ctypes.POINTER(ctypes.c_void_p))(  # QueryInterface
            archivo, ctypes.byref(com.guid(_IID_IPROPERTYSTORE)), ctypes.byref(almacen))
        com.poner_textos(almacen, {_PID_ID: APP_ID})
        com.metodo(archivo, 6, ctypes.c_wchar_p, wintypes.BOOL)(archivo, None, True)  # Save en el mismo archivo
    finally:
        com.soltar(almacen)
        com.soltar(archivo)


@dataclass(frozen=True)
class Pantalla:
    """Las ventanas de Windows: cuáles hay, cómo maximizar una y cómo juntarla con el ícono anclado (en las
    pruebas se cambia por una falsa)."""

    ventanas: Callable[[], list[Ventana]] = ventanas_del_navegador
    maximizar: Callable[[int], None] = maximizar_ventana
    agrupar: Callable[[int], None] = agrupar_ventana


def _contar(texto: str) -> None:
    if sys.stderr is not None:  # con pythonw (el ícono) no hay consola
        print(texto, file=sys.stderr)


def acomodar_ventana(pantalla: Pantalla, antes: set[int], *, espera: float = ESPERA_VENTANA,
                     dormir: Callable[[float], None] = time.sleep,
                     reloj: Callable[[], float] = time.monotonic) -> bool:
    """Espera a que aparezca la ventana nueva del sistema (una que no estaba en ``antes`` y que ya cargó, con
    «AgenditaMia» en el título), la junta con el ícono anclado de la barra de tareas y la maximiza: el navegador la
    abre del tamaño que recuerda, que puede ser chica. Las ventanas que ya estaban, del sistema o no, no se
    tocan. ``False`` si no apareció a tiempo."""
    limite = reloj() + espera
    while True:
        nuevas = [v for v in pantalla.ventanas() if v.id not in antes and TITULO_VENTANA in v.titulo]
        if nuevas:
            for ventana in nuevas:
                try:
                    pantalla.agrupar(ventana.id)
                except Exception as exc:  # queda en otro botón de la barra de tareas, pero se usa igual
                    _contar(f"No se pudo juntar la ventana con el ícono de la barra de tareas: {exc}")
                if not ventana.maximizada:
                    pantalla.maximizar(ventana.id)
            return True
        if reloj() >= limite:
            return False
        dormir(CADA)


def abrir_ventana(url: str, *, navegador: Path | None = None, lanzar: Callable[..., object] = subprocess.Popen,
                  web: Callable[[str], object] = webbrowser.open, pantalla: Pantalla | None = None) -> None:
    """Abre la ventana del sistema y, en Windows, la pone a pantalla completa en el botón del ícono anclado."""
    if navegador is None and os.name == "nt":
        navegador = buscar_navegador()
    if navegador is None:
        web(url)
        return
    if pantalla is None and os.name == "nt":
        pantalla = Pantalla()
    antes: set[int] | None = None
    if pantalla is not None:
        try:
            antes = {ventana.id for ventana in pantalla.ventanas()}
        except Exception as exc:  # sin poder ver las ventanas se abre igual, del tamaño que elija el navegador
            _contar(f"No se pueden ver las ventanas para ponerla a pantalla completa: {exc}")
    opciones: dict = {"creationflags": _SIN_CONSOLA} if os.name == "nt" else {"start_new_session": True}
    lanzar(comando_ventana(navegador, url), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
           stderr=subprocess.DEVNULL, **opciones)
    if pantalla is None or antes is None:
        return
    try:
        if not acomodar_ventana(pantalla, antes):
            _contar("No apareció la ventana del sistema para ponerla a pantalla completa.")
    except Exception as exc:  # que no se pueda agrandar no impide usar el sistema
        _contar(f"No se pudo poner la ventana a pantalla completa: {exc}")


def mostrar_aviso(texto: str) -> None:
    """Sin la ventana negra no hay dónde escribir: en Windows sale un cartel."""
    if sys.stderr is not None:
        print(texto, file=sys.stderr)
    if os.name == "nt":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, texto, NOMBRE_ACCESO, 0x10 | 0x40000)  # ícono de error, adelante


# ==================================================================== candado
class Candado:
    """Para que dos «abrir» a la vez (doble clic dos veces, o el ícono justo al prender la PC) no arranquen dos
    sistemas: el segundo espera al primero."""

    def __init__(self, ruta: Path, vencido: float = CANDADO_VENCIDO) -> None:
        self.ruta = ruta
        self.vencido = vencido

    def tomar(self) -> bool:
        for _ in range(2):
            try:
                descriptor = os.open(self.ruta, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                try:
                    viejo = time.time() - self.ruta.stat().st_mtime > self.vencido
                except FileNotFoundError:
                    continue  # justo lo soltaron
                if not viejo:
                    return False
                self.ruta.unlink(missing_ok=True)  # quedó de una vez que se cortó
                continue
            os.write(descriptor, str(os.getpid()).encode("ascii"))
            os.close(descriptor)
            return True
        return False

    def soltar(self) -> None:
        self.ruta.unlink(missing_ok=True)


# ==================================================================== abrir
@dataclass
class Herramientas:
    """Lo que usa ``abrir`` para hablar con el sistema y con Windows (en las pruebas se cambia por falsos)."""

    consultar: Consultar = consultar
    pedir_apagado: Callable[[int, str], bool] = pedir_apagado
    puerto_ocupado: Callable[[int], bool] = puerto_ocupado
    arrancar: Callable[[Path, int], subprocess.Popen] = arrancar_servidor
    esperar: Callable[..., dict | None] = esperar_que_responda
    esperar_apagado: Callable[[int], bool] = esperar_que_se_apague
    ventana: Callable[[str], None] = abrir_ventana
    avisar: Callable[[str], None] = mostrar_aviso
    huella: Callable[[], str] = huella_del_codigo


def abrir(carpeta: Path = CARPETA, puerto: int = PUERTO, h: Herramientas | None = None) -> int:
    """Deja el sistema andando con el código de ahora y muestra su ventana."""
    h = h or Herramientas()
    datos = carpeta / "datos"
    datos.mkdir(parents=True, exist_ok=True)
    url = f"http://127.0.0.1:{puerto}/"
    candado = Candado(datos / ARCHIVO_CANDADO)
    if not candado.tomar():  # otro lo está abriendo: esperar a que conteste y mostrar la ventana
        if h.esperar(puerto, consultar=h.consultar) is None:
            h.avisar("El sistema de turnos tarda en abrir. Esperá un momento y tocá el ícono de nuevo.")
            return 1
        h.ventana(url)
        return 0
    try:
        estado = h.consultar(puerto)
        if estado == {}:
            h.avisar(f"Hay otro programa usando el puerto {puerto}, o un sistema de turnos abierto desde la consola "
                     "(la ventana negra) con una versión anterior.\n\nCerralo (en la ventana negra, Ctrl+C) y volvé "
                     f"a tocar el ícono {NOMBRE_ACCESO}.")
            return 1
        if estado and estado.get("version") != h.huella():
            # Quedó andando con el código de antes (se actualizó): se cierra y se abre con el nuevo.
            info = leer_info(datos / ARCHIVO_SERVIDOR)
            if info is None or not h.pedir_apagado(puerto, info.token) or not h.esperar_apagado(puerto):
                h.avisar("El sistema de turnos se actualizó pero no se pudo reiniciar solo.\n\nReiniciá la PC, o en "
                         "la carpeta del sistema corré: py -m turnos.escritorio apagar")
                return 1
            estado = None
        if not estado and h.puerto_ocupado(puerto):  # está arrancando: contesta en un momento
            estado = h.esperar(puerto, consultar=h.consultar)
        if not estado:
            proceso = h.arrancar(carpeta, puerto)
            if h.esperar(puerto, proceso, consultar=h.consultar) is None:
                log = datos / ARCHIVO_LOG
                detalle = ultimas_lineas(log)
                h.avisar("No se pudo abrir el sistema de turnos." + (f"\n\n{detalle}" if detalle else "")
                         + f"\n\nEl detalle completo está en {log}.")
                return 1
    finally:
        candado.soltar()
    h.ventana(url)
    return 0


def apagar(carpeta: Path = CARPETA, puerto: int = PUERTO, h: Herramientas | None = None) -> int:
    h = h or Herramientas()
    if not h.consultar(puerto):
        print("El sistema de turnos no estaba abierto.")
        return 0
    info = leer_info(carpeta / "datos" / ARCHIVO_SERVIDOR)
    if info is None or not h.pedir_apagado(puerto, info.token):
        print("No se pudo pedirle al sistema que se cierre. Si se abrió desde la consola, cerralo ahí con Ctrl+C.",
              file=sys.stderr)
        return 1
    print("Cerrando: la sincronización termina su pasada…")
    if not h.esperar_apagado(puerto):
        print("Se le pidió cerrar pero sigue abierto. Probá de nuevo en un minuto.", file=sys.stderr)
        return 1
    print("Listo: el sistema de turnos se cerró.")
    return 0


# ==================================================================== accesos directos (Windows)
_SCRIPT_INSTALAR = r"""
$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
foreach ($lugar in $env:TURNOS_TODOS.Split(',')) {
  foreach ($viejo in "$env:TURNOS_VIEJOS".Split(',')) {
    if (-not $viejo) { continue }
    $ruta = Join-Path ([Environment]::GetFolderPath($lugar)) ($viejo + '.lnk')
    if (Test-Path -LiteralPath $ruta) {
      Remove-Item -LiteralPath $ruta
      Write-Output ('-' + $lugar + '|' + [uri]::EscapeDataString($ruta))
    }
  }
}
foreach ($lugar in $env:TURNOS_LUGARES.Split(',')) {
  $ruta = Join-Path ([Environment]::GetFolderPath($lugar)) ($env:TURNOS_NOMBRE + '.lnk')
  $acceso = $shell.CreateShortcut($ruta)
  $acceso.TargetPath = $env:TURNOS_PROGRAMA
  $acceso.Arguments = $env:TURNOS_ARGUMENTOS
  $acceso.WorkingDirectory = $env:TURNOS_CARPETA
  $acceso.IconLocation = $env:TURNOS_ICONO + ',0'
  $acceso.Description = 'AgenditaMia: turnos y recordatorios'
  $acceso.Save()
  Write-Output ($lugar + '|' + [uri]::EscapeDataString($ruta))
}
"""

_SCRIPT_DESINSTALAR = r"""
$ErrorActionPreference = 'Stop'
foreach ($lugar in $env:TURNOS_LUGARES.Split(',')) {
  foreach ($nombre in $env:TURNOS_NOMBRES.Split(',')) {
    $ruta = Join-Path ([Environment]::GetFolderPath($lugar)) ($nombre + '.lnk')
    if (Test-Path -LiteralPath $ruta) {
      Remove-Item -LiteralPath $ruta
      Write-Output ($lugar + '|' + [uri]::EscapeDataString($ruta))
    }
  }
}
"""


def _powershell(script: str, variables: Mapping[str, str],
                correr: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> list[tuple[str, str]]:
    """Corre el script con los datos en variables de entorno (así las rutas con espacios, tildes o comillas no se
    rompen). Devuelve (lugar, ruta) de cada acceso directo que tocó: las rutas vuelven escapadas (%C3%A1 por «á»),
    para no depender de la codificación de la consola."""
    codificado = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    resultado = correr(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-EncodedCommand", codificado],
        env=dict(os.environ, **variables), capture_output=True, encoding="utf-8", errors="replace",
    )
    if resultado.returncode != 0:
        motivo = (resultado.stderr or resultado.stdout or "").strip().splitlines()
        raise ErrorDeInstalacion(motivo[0] if motivo else "PowerShell no pudo hacerlo.")
    hechos = []
    for linea in resultado.stdout.splitlines():
        lugar, _, ruta = linea.strip().partition("|")
        if ruta:
            hechos.append((lugar, urllib.parse.unquote(ruta)))
    return hechos


@dataclass
class Instalacion:
    creados: list[tuple[str, str]]  # (lugar, ruta) de cada acceso directo «AgenditaMia»
    sacados: list[tuple[str, str]]  # los de antes («Turnos», «Anotada»)
    sin_preparar: list[tuple[str, str]]  # (ruta, motivo): sin el AppUserModelID, anclado y abierto van separados


def instalar(carpeta: Path = CARPETA, *, inicio: bool = True, programa: str | None = None,
             correr: Callable[..., subprocess.CompletedProcess] = subprocess.run,
             preparar: Callable[[str], None] | None = None) -> Instalacion:
    """Accesos directos «AgenditaMia» con el ícono de la florcita: en el Escritorio, en el menú Inicio y (si
    ``inicio``) en la carpeta de Inicio de Windows, para que se abra solo al prender la PC. Saca los de antes
    («Turnos», «Anotada») y a cada uno le pone el AppUserModelID de la ventana (``preparar``; en Windows, de verdad)."""
    lugares = [lugar for lugar in LUGARES if inicio or lugar != "Startup"]
    tocados = _powershell(_SCRIPT_INSTALAR, {
        "TURNOS_LUGARES": ",".join(lugares), "TURNOS_TODOS": ",".join(LUGARES), "TURNOS_NOMBRE": NOMBRE_ACCESO,
        "TURNOS_VIEJOS": ",".join(NOMBRES_VIEJOS),
        "TURNOS_PROGRAMA": programa or programa_python(), "TURNOS_ARGUMENTOS": "-m turnos.escritorio",
        "TURNOS_CARPETA": str(carpeta), "TURNOS_ICONO": str(carpeta / ICONO.relative_to(CARPETA)),
    }, correr)
    hecho = Instalacion(creados=[(lugar, ruta) for lugar, ruta in tocados if not lugar.startswith("-")],
                        sacados=[(lugar[1:], ruta) for lugar, ruta in tocados if lugar.startswith("-")],
                        sin_preparar=[])
    if preparar is None and os.name == "nt":
        preparar = preparar_acceso
    for _, ruta in hecho.creados if preparar is not None else ():
        try:
            preparar(ruta)
        except Exception as exc:  # el acceso directo anda igual
            hecho.sin_preparar.append((ruta, str(exc)))
    return hecho


def desinstalar(*, correr: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> list[tuple[str, str]]:
    """Saca los accesos directos, también los de antes («Turnos», «Anotada»)."""
    return _powershell(_SCRIPT_DESINSTALAR, {"TURNOS_LUGARES": ",".join(LUGARES),
                                             "TURNOS_NOMBRES": ",".join((NOMBRE_ACCESO, *NOMBRES_VIEJOS))}, correr)


# ==================================================================== consola
def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="py -m turnos.escritorio",
        description="El sistema de turnos como un programa de Windows: en su propia ventana y al prender la PC.",
    )
    parser.add_argument("accion", nargs="?", default="abrir", choices=("abrir", "instalar", "desinstalar", "apagar"),
                        help="abrir (lo de siempre), instalar o desinstalar los accesos directos, o apagar el sistema")
    parser.add_argument("--sin-inicio", action="store_true",
                        help="con «instalar»: no abrirlo solo al prender la PC (solo Escritorio y menú Inicio)")
    parser.add_argument("--puerto", type=int, default=PUERTO, help=f"puerto local (por defecto {PUERTO})")
    args = parser.parse_args(argv)

    if args.accion == "abrir":
        return abrir(CARPETA, args.puerto)
    if args.accion == "apagar":
        return apagar(CARPETA, args.puerto)
    if os.name != "nt":
        print("Los accesos directos son para Windows. En esta compu, abrilo con: python -m turnos.escritorio",
              file=sys.stderr)
        return 1
    try:
        if args.accion == "instalar":
            hecho = instalar(CARPETA, inicio=not args.sin_inicio)
            print("Listo: el sistema de turnos quedó como un programa.")
            for lugar, ruta in hecho.creados:
                print(f"  · Ícono «{NOMBRE_ACCESO}» en {LUGARES.get(lugar, lugar)}: {ruta}")
            for _, ruta in hecho.sacados:
                print(f"  · Se sacó el ícono viejo: {ruta}")
            for ruta, motivo in hecho.sin_preparar:
                print(f"  ! {ruta}: anclado a la barra de tareas puede quedar aparte de la ventana ({motivo}).")
            print("Tocá el ícono para abrirlo." + ("" if args.sin_inicio else " Y desde ahora se abre solo al "
                                                    "prender la PC (al iniciar sesión en Windows)."))
            print(f"Para tenerlo en la barra de tareas: en Inicio, buscá «{NOMBRE_ACCESO}», clic derecho → Anclar a "
                  "la barra de tareas.")
            if hecho.sacados:
                viejos = " o ".join(f"«{nombre}»" for nombre in NOMBRES_VIEJOS)
                print(f"Si tenías anclado el ícono viejo ({viejos}), desanclalo (clic derecho → Desanclar de la "
                      "barra de tareas).")
            print("Si movés la carpeta del sistema o cambiás de Python, volvé a correr este comando.")
        else:
            hechos = desinstalar()
            if not hechos:
                print("No había accesos directos para sacar.")
            for lugar, ruta in hechos:
                print(f"  · Se sacó el ícono de {LUGARES.get(lugar, lugar)}: {ruta}")
    except (ErrorDeInstalacion, OSError) as exc:
        print(f"ERROR: no se pudieron {'crear' if args.accion == 'instalar' else 'sacar'} los accesos directos: "
              f"{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
