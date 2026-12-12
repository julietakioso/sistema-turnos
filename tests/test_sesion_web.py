"""Iniciar o renovar la sesión de Google desde la pantalla (RNF3): el hilo del inicio de sesión y el aviso."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from turnos.sesion_google import CredencialesFaltantesError, RutasCredenciales, anotar_inicio_de_sesion
from turnos.sesion_web import AvisoSesion, LoginGoogle, aviso_de_sesion

DIRECCION = "https://accounts.google.com/o/oauth2/auth?prueba=1"
AHORA = datetime(2026, 12, 6, 19, 40, tzinfo=timezone.utc)


class GoogleFalso:
    """Hace de iniciar_sesion: pasa la dirección y espera a que la prueba diga cómo termina."""

    def __init__(self, momento: datetime = AHORA, vigencia: timedelta | None = timedelta(days=7)) -> None:
        self.momento = momento
        self.vigencia = vigencia  # None: la app de Google está publicada y la sesión no vence
        self.llamadas = 0
        self.terminar = threading.Event()
        self.error: Exception | None = None
        self.antes_de_la_direccion: Exception | None = None

    def __call__(self, rutas, *, al_tener_url, espera_maxima):  # noqa: ANN001, ANN204
        self.llamadas += 1
        self.espera_maxima = espera_maxima
        if self.antes_de_la_direccion is not None:
            raise self.antes_de_la_direccion
        al_tener_url(DIRECCION)
        assert self.terminar.wait(5), "la prueba no terminó el inicio de sesión"
        if self.error is not None:
            raise self.error
        anotar_inicio_de_sesion(rutas, self.momento, vigencia=self.vigencia)


@pytest.fixture
def rutas(tmp_path: Path) -> RutasCredenciales:
    return RutasCredenciales(client_secret=tmp_path / "credenciales" / "client_secret.json",
                             token=tmp_path / "credenciales" / "token.json")


@pytest.fixture
def google() -> GoogleFalso:
    return GoogleFalso()


def _esperar(login: LoginGoogle, estado: str) -> None:
    for _ in range(200):
        if login.estado().estado == estado:
            return
        threading.Event().wait(0.01)
    raise AssertionError(f"quedó en {login.estado()}")


def test_un_inicio_de_sesion_de_principio_a_fin(rutas, google) -> None:
    login = LoginGoogle(rutas, iniciar=google)
    avisos = []
    login.al_terminar = lambda: avisos.append("sesión nueva")
    assert login.estado().estado == "nada" and login.iniciada() is None

    assert login.empezar() == DIRECCION
    assert login.estado().estado == "esperando" and google.espera_maxima == 600
    assert login.empezar() == DIRECCION  # «Abrir Google de nuevo»: sigue el mismo, no empieza otro
    assert google.llamadas == 1

    google.terminar.set()
    _esperar(login, "listo")
    assert avisos == ["sesión nueva"] and login.iniciada() == AHORA

    google.terminar.clear()
    assert login.empezar() == DIRECCION and google.llamadas == 2  # ya terminó: uno nuevo
    google.terminar.set()


def test_si_falla_antes_de_tener_la_direccion(rutas, google) -> None:
    google.antes_de_la_direccion = CredencialesFaltantesError("No se encontró el archivo de credenciales.")
    login = LoginGoogle(rutas, iniciar=google)

    assert login.empezar() is None
    assert login.estado().estado == "error"
    assert login.estado().mensaje == "No se encontró el archivo de credenciales."


def test_si_se_cancela_o_falla_algo_raro_queda_el_motivo(rutas, google) -> None:
    login = LoginGoogle(rutas, iniciar=google)
    avisos = []
    login.al_terminar = lambda: avisos.append("no")
    login.empezar()
    google.error = KeyError("algo")
    google.terminar.set()
    _esperar(login, "error")
    assert login.estado().mensaje == "No se pudo iniciar sesión con Google (KeyError: 'algo')."
    assert avisos == []


def test_si_avisar_a_la_sincronizacion_falla_la_sesion_igual_queda(rutas, google) -> None:
    login = LoginGoogle(rutas, iniciar=google)

    def falla() -> None:
        raise OSError("base ocupada")
    login.al_terminar = falla
    login.empezar()
    google.terminar.set()
    _esperar(login, "listo")


@pytest.mark.parametrize(("dias", "esperado"), [
    (1, None),
    (4.9, None),
    (5.1, AvisoSesion("por_vencer", AHORA - timedelta(days=5.1) + timedelta(days=7))),
    (7.2, AvisoSesion("vencio", AHORA - timedelta(days=7.2) + timedelta(days=7))),
])
def test_aviso_dos_dias_antes_de_los_7(dias, esperado) -> None:
    iniciada = AHORA - timedelta(days=dias)
    assert aviso_de_sesion(iniciada=iniciada, ahora=AHORA, falta_sesion=False, ultima_pasada=None) == esperado


def test_aviso_cuando_falta_iniciar_sesion_o_no_se_sabe_cuando() -> None:
    assert aviso_de_sesion(iniciada=None, ahora=AHORA, falta_sesion=True, ultima_pasada=None) == AvisoSesion("falta")
    assert aviso_de_sesion(iniciada=None, ahora=AHORA, falta_sesion=False, ultima_pasada=None) is None


def test_si_la_sesion_sigue_andando_despues_de_los_7_dias_no_vence() -> None:
    iniciada = AHORA - timedelta(days=9)  # la app de Google pasó a Producción
    vence = iniciada + timedelta(days=7)
    assert aviso_de_sesion(iniciada=iniciada, ahora=AHORA, falta_sesion=False,
                           ultima_pasada=vence + timedelta(hours=3)) is None
    assert aviso_de_sesion(iniciada=iniciada, ahora=AHORA, falta_sesion=False,
                           ultima_pasada=vence + timedelta(hours=1)) == AvisoSesion("vencio", vence)


def test_aviso_de_permisos_nuevos() -> None:
    reciente = AHORA - timedelta(days=1)
    assert aviso_de_sesion(iniciada=reciente, ahora=AHORA, falta_sesion=False, ultima_pasada=None,
                           faltan_permisos=True) == AvisoSesion("permisos")
    assert aviso_de_sesion(iniciada=reciente, ahora=AHORA, falta_sesion=True, ultima_pasada=None,
                           faltan_permisos=True) == AvisoSesion("falta")  # primero lo que frena al Calendar



def test_con_la_app_publicada_no_avisa_que_vence() -> None:
    iniciada = AHORA - timedelta(days=6)  # en modo Prueba ya estaría por vencer
    assert aviso_de_sesion(iniciada=iniciada, ahora=AHORA, falta_sesion=False, ultima_pasada=None,
                           vence=None) is None
    vence = iniciada + timedelta(days=7)  # lo que dijo Google al dar el permiso
    assert aviso_de_sesion(iniciada=iniciada, ahora=AHORA, falta_sesion=False, ultima_pasada=None,
                           vence=vence) == AvisoSesion("por_vencer", vence)
    # Que falte iniciar sesión o falten permisos se avisa igual.
    assert aviso_de_sesion(iniciada=iniciada, ahora=AHORA, falta_sesion=True, ultima_pasada=None,
                           vence=None) == AvisoSesion("falta")
