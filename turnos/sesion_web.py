"""Iniciar sesión con Google desde la pantalla, sin la consola (RNF3).

Mientras la app de Google esté en modo Prueba, la sesión vence a los 7 días: la pantalla avisa antes y la
renueva con un botón. El inicio de sesión corre en un hilo aparte: la pantalla abre la dirección de Google en
otra pestaña, y cuando Google vuelve (a la PC, por un puerto local) se guarda el token y se avisa a la
sincronización para que lo use enseguida.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from turnos.sesion_google import (
    DURACION_EN_PRUEBA,
    ErrorGoogle,
    RutasCredenciales,
    iniciar_sesion,
    inicio_de_sesion,
    permisos_que_faltan,
    vencimiento_de_sesion,
)

ESPERA_DIRECCION = 15.0  # lo que la pantalla espera a tener la dirección de Google
TIEMPO_MAXIMO = 600.0  # después de 10 minutos sin terminar, se corta
AVISAR_ANTES = timedelta(days=2)
MARGEN_SIN_VENCER = timedelta(hours=2)  # si pasado esto la sincronización sigue andando, la sesión no vence


@dataclass(frozen=True)
class EstadoLogin:
    estado: str  # "nada", "esperando", "listo" o "error"
    mensaje: str = ""


class LoginGoogle:
    """Un inicio de sesión con Google por vez, en un hilo aparte."""

    def __init__(self, rutas: RutasCredenciales, iniciar: Callable[..., object] = iniciar_sesion,
                 espera_direccion: float = ESPERA_DIRECCION, tiempo_maximo: float = TIEMPO_MAXIMO) -> None:
        self.rutas = rutas
        self._iniciar = iniciar
        self.espera_direccion = espera_direccion
        self.tiempo_maximo = tiempo_maximo
        self.al_terminar: Callable[[], None] | None = None  # la pantalla avisa a la sincronización
        self._lock = threading.Lock()
        self._hilo: threading.Thread | None = None
        self._direccion: str | None = None
        self._lista = threading.Event()
        self._estado = EstadoLogin("nada")

    def empezar(self) -> str | None:
        """Arranca el inicio de sesión (o sigue con el que está esperando) y devuelve la dirección de Google.

        None si no se pudo (el motivo queda en ``estado()``)."""
        with self._lock:
            if self._hilo is None or not self._hilo.is_alive():
                self._direccion = None
                self._lista = threading.Event()
                self._estado = EstadoLogin("esperando")
                self._hilo = threading.Thread(target=self._correr, args=(self._lista,), daemon=True,
                                              name="login-google")
                self._hilo.start()
            lista = self._lista
        lista.wait(self.espera_direccion)
        return self._direccion

    def _correr(self, lista: threading.Event) -> None:
        def anotar(direccion: str) -> None:
            self._direccion = direccion
            lista.set()

        try:
            self._iniciar(self.rutas, al_tener_url=anotar, espera_maxima=self.tiempo_maximo)
        except ErrorGoogle as exc:
            self._estado = EstadoLogin("error", str(exc))
        except Exception as exc:  # noqa: BLE001 - lo que sea, se muestra en la pantalla en vez de perderse
            self._estado = EstadoLogin("error", f"No se pudo iniciar sesión con Google ({type(exc).__name__}: {exc}).")
        else:
            self._estado = EstadoLogin("listo")
            if self.al_terminar is not None:
                try:
                    self.al_terminar()
                except Exception:  # noqa: BLE001, S110 - la sesión ya quedó guardada; la sincronización la toma igual
                    pass
        finally:
            lista.set()

    def estado(self) -> EstadoLogin:
        return self._estado

    def iniciada(self) -> datetime | None:
        return inicio_de_sesion(self.rutas)

    def vence(self) -> datetime | None:
        """Cuándo vence la sesión (None: no vence, porque la app de Google está publicada, o no se sabe)."""
        return vencimiento_de_sesion(self.rutas)

    def faltan_permisos(self) -> bool:
        """El token guardado es de antes de algún permiso nuevo (mails, hoja de clientas)."""
        return bool(permisos_que_faltan(self.rutas))


@dataclass(frozen=True)
class AvisoSesion:
    tipo: str  # "falta", "permisos", "vencio" o "por_vencer"
    vence: datetime | None = None


_SEGUN_EL_INICIO = object()  # sin dato de Google: vence a los 7 días (modo Prueba)


def aviso_de_sesion(*, iniciada: datetime | None, ahora: datetime, falta_sesion: bool,
                    ultima_pasada: datetime | None, faltan_permisos: bool = False,
                    vence: datetime | None | object = _SEGUN_EL_INICIO) -> AvisoSesion | None:
    """Qué avisar arriba de la pantalla: que falta iniciar sesión, que hay permisos nuevos para aceptar, o que
    vence pronto (modo Prueba: 7 días).

    ``vence`` es lo que dijo Google al iniciar sesión: None si no vence (la app está publicada) y no se avisa. Sin
    ese dato (una sesión de antes), vence a los 7 días; si después de eso la sincronización sigue andando, la app
    está en Producción y no se avisa más.
    """
    if falta_sesion:
        return AvisoSesion("falta")
    if faltan_permisos:
        return AvisoSesion("permisos")
    if iniciada is None:
        return None
    if vence is _SEGUN_EL_INICIO:
        vence = iniciada + DURACION_EN_PRUEBA
    if not isinstance(vence, datetime):
        return None  # la app de Google está publicada: la sesión no vence
    if ultima_pasada is not None and ultima_pasada > vence + MARGEN_SIN_VENCER:
        return None
    if ahora >= vence:
        return AvisoSesion("vencio", vence)
    if ahora >= vence - AVISAR_ANTES:
        return AvisoSesion("por_vencer", vence)
    return None
