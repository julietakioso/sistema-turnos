"""Proceso de sincronización (Etapa 3): uno solo, espera progresiva, aviso sin conexión y consola."""

from __future__ import annotations

import io
import json
import os
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from turnos.base_datos import conectar
from turnos.calendario_google import ClienteCalendar
from turnos.config import cargar_config, cargar_config_desde_dict
from turnos.proceso_sync import (
    AVISO_SESION,
    AVISO_SIN_CONEXION,
    CLAVE_ERROR,
    CLAVE_INTENTO,
    CLAVE_PEDIDO,
    CLAVE_RESUMEN,
    CLAVE_TURNO,
    CLAVE_ULTIMA,
    ProcesoSync,
    avisar_sesion_nueva,
    esperar_pasada,
    estado_actual,
    pedir_sincronizacion,
    resumen_corto,
)
from turnos.repositorio import Repositorio, a_texto
from turnos.sesion_google import SesionRequeridaError, SinConexionError
from turnos.sincronizacion import ResultadoSync
from turnos.sincronizar import main as main_sync
from turnos.web import presentar_estado_sync

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
INICIO = datetime(2026, 12, 1, 15, 30, tzinfo=TZ)

CONFIG = {
    "zona_horaria": "America/Argentina/Buenos_Aires",
    "fecha_implementacion": "2026-12-01",
    "modo_solo_lectura": False,
    "calendario_id": "cal-prueba",
    "password_local": "x",
    "semanas_de_libre": 1,
    "empleadas": [{"id": 1, "nombre": "Lara", "color_id": "4", "bloque_habitual_min": 90,
                   "horarios_por_dia": {"miercoles": {"inicio": "15:00", "fin": "19:30"}}}],
}


class Reloj:
    def __init__(self) -> None:
        self.ahora = INICIO

    def __call__(self) -> datetime:
        return self.ahora

    def dormir(self, segundos: float, _evento: Any) -> bool:
        self.ahora += timedelta(seconds=segundos)
        return False


@pytest.fixture
def config():
    return cargar_config_desde_dict(CONFIG)


@pytest.fixture
def ruta(tmp_path):
    return tmp_path / "datos" / "turnos.db"


def _repo(ruta) -> Repositorio:
    return Repositorio(conectar(ruta), TZ)


def _proceso(ruta, config, fabrica, reloj=None, **kw) -> ProcesoSync:
    reloj = reloj or Reloj()
    return ProcesoSync(ruta, config, fabrica, reloj=reloj, dormir=reloj.dormir, **kw)


def test_una_pasada_anota_la_hora_y_suelta_el_turno(ruta, config, cliente):
    informes = []
    assert _proceso(ruta, config, lambda: cliente, informar=informes.append).correr(una_vez=True) == 0
    repo = _repo(ruta)
    assert repo.leer_estado(CLAVE_ULTIMA) == a_texto(INICIO)
    assert repo.leer_estado(CLAVE_ERROR) == "" and repo.leer_estado(CLAVE_TURNO) is None
    assert informes[0].libres_creados == 3


def test_no_arranca_una_segunda_sincronizacion(ruta, config, cliente):
    reloj = Reloj()
    primera = _proceso(ruta, config, lambda: cliente, reloj)
    repo = _repo(ruta)
    assert primera._tomar_turno(repo)
    avisos = []
    segunda = _proceso(ruta, config, lambda: cliente, reloj, avisar=avisos.append)
    assert segunda.correr(una_vez=True) == 2 and "otra sincronización" in avisos[0]
    reloj.ahora += timedelta(seconds=61)  # la primera dejó de dar señales: se puede tomar
    assert segunda.correr(una_vez=True) == 0


def _correr_con_esperas(proceso: ProcesoSync, pasadas: int) -> list[float]:
    esperas: list[float] = []

    def esperar(_repo, segundos):
        esperas.append(segundos)
        if len(esperas) >= pasadas:
            proceso.detener.set()

    proceso._esperar = esperar
    proceso.correr()
    return esperas


def test_sin_conexion_avisa_y_reintenta_con_espera_progresiva(ruta, config, cliente, monkeypatch):
    fallas = {"quedan": 4}
    original = cliente.listar_eventos

    def listar(desde, hasta):
        if fallas["quedan"]:
            fallas["quedan"] -= 1
            raise SinConexionError("Sin conexión a internet.")
        return original(desde, hasta)

    monkeypatch.setattr(cliente, "listar_eventos", listar)
    avisos = []
    proceso = _proceso(ruta, config, lambda: cliente, avisar=avisos.append)
    esperas = _correr_con_esperas(proceso, pasadas=5)
    assert esperas == [15, 30, 60, 60, 15]  # 15 s, el doble cada vez hasta 1 minuto, y vuelve a 15 s
    assert avisos == [AVISO_SIN_CONEXION] * 4
    assert _repo(ruta).leer_estado(CLAVE_ERROR) == ""  # al volver la conexión se borra el aviso


def test_mientras_no_hay_conexion_la_pantalla_lo_avisa(ruta, config, cliente, monkeypatch):
    monkeypatch.setattr(cliente, "listar_eventos", lambda *_: (_ for _ in ()).throw(SinConexionError("x")))
    reloj = Reloj()
    proceso = _proceso(ruta, config, lambda: cliente, reloj)
    proceso.correr(una_vez=True)
    estado = estado_actual(_repo(ruta), reloj.ahora)
    assert estado.error == AVISO_SIN_CONEXION and estado.error_desde == INICIO
    aviso = presentar_estado_sync(estado)
    assert aviso["clase"] == "error" and aviso["texto"] == "Sin conexión" and "15:30" in aviso["detalle"]


def test_sesion_vencida_pide_volver_a_iniciar_sesion(ruta, config):
    def fabrica():
        raise SesionRequeridaError("No hay sesión.")

    avisos = []
    proceso = _proceso(ruta, config, fabrica, avisar=avisos.append)
    assert _correr_con_esperas(proceso, pasadas=1) == [300]
    assert avisos == [AVISO_SESION] and _repo(ruta).leer_estado(CLAVE_ERROR) == AVISO_SESION


def test_un_error_inesperado_no_frena_la_sincronizacion(ruta, config, cliente, monkeypatch):
    llamadas = {"n": 0}
    original = cliente.listar_eventos

    def listar(desde, hasta):
        llamadas["n"] += 1
        if llamadas["n"] == 1:
            raise RuntimeError("algo raro")
        return original(desde, hasta)

    monkeypatch.setattr(cliente, "listar_eventos", listar)
    avisos = []
    proceso = _proceso(ruta, config, lambda: cliente, avisar=avisos.append)
    assert _correr_con_esperas(proceso, pasadas=2) == [15, 15]
    assert "RuntimeError: algo raro" in avisos[0]


def test_un_pedido_adelanta_la_proxima_pasada(ruta, config, cliente):
    reloj = Reloj()
    proceso = _proceso(ruta, config, lambda: cliente, reloj)
    repo = _repo(ruta)
    repo.guardar_estado(CLAVE_ULTIMA, a_texto(INICIO))
    pedir_sincronizacion(repo, INICIO + timedelta(seconds=2))
    proceso._esperar(repo, 15)
    assert reloj.ahora == INICIO + timedelta(seconds=1)  # salió en el primer segundo
    assert repo.leer_estado(CLAVE_PEDIDO) is not None


def test_sin_pedidos_espera_el_intervalo_y_renueva_el_turno(ruta, config, cliente):
    reloj = Reloj()
    proceso = _proceso(ruta, config, lambda: cliente, reloj)
    repo = _repo(ruta)
    assert proceso._tomar_turno(repo)
    proceso._esperar(repo, 15)
    assert reloj.ahora == INICIO + timedelta(seconds=15)
    latido = json.loads(repo.leer_estado(CLAVE_TURNO))["latido"]
    assert latido == a_texto(INICIO + timedelta(seconds=10))


def test_cada_pasada_anota_cuando_arranco_y_que_cambio(ruta, config, cliente):
    _proceso(ruta, config, lambda: cliente).correr(una_vez=True)
    repo = _repo(ruta)
    assert repo.leer_estado(CLAVE_INTENTO) == a_texto(INICIO)
    assert repo.leer_estado(CLAVE_RESUMEN) == "3 LIBRE acomodados"


def test_una_pasada_que_falla_igual_atiende_el_pedido(ruta, config, cliente, monkeypatch):
    # Sin internet: el pedido queda atendido y la próxima espera respeta la pausa (no reintenta cada segundo).
    monkeypatch.setattr(cliente, "listar_eventos", lambda *_: (_ for _ in ()).throw(SinConexionError("x")))
    reloj = Reloj()
    repo = _repo(ruta)
    pedir_sincronizacion(repo, INICIO)
    proceso = _proceso(ruta, config, lambda: cliente, reloj)
    proceso.correr(una_vez=True)
    assert repo.leer_estado(CLAVE_INTENTO) == a_texto(INICIO) and repo.leer_estado(CLAVE_ULTIMA) is None
    proceso._esperar(repo, 15)
    assert reloj.ahora == INICIO + timedelta(seconds=15)


def test_esperar_la_pasada_pedida(ruta):
    repo = _repo(ruta)
    segundos = {"t": 0.0}

    def dormir(s: float) -> None:
        segundos["t"] += s

    def esperar():
        segundos["t"] = 0.0
        return esperar_pasada(repo, INICIO, segundos=5, dormir=dormir, reloj=lambda: segundos["t"])

    assert esperar() is None and segundos["t"] >= 5  # nadie la hizo: no espera más de la cuenta
    repo.guardar_estado(CLAVE_INTENTO, a_texto(INICIO - timedelta(seconds=10)))
    assert esperar() is None  # la última arrancó antes del pedido: no sirve
    repo.guardar_estado(CLAVE_INTENTO, a_texto(INICIO + timedelta(seconds=1)))
    repo.guardar_estado(CLAVE_ULTIMA, a_texto(INICIO + timedelta(seconds=1)))
    repo.commit()
    estado = esperar()
    assert estado is not None and estado.ultima == INICIO + timedelta(seconds=1) and segundos["t"] == 0


def test_resumen_de_lo_que_cambio():
    assert resumen_corto(ResultadoSync()) == ""
    assert resumen_corto(ResultadoSync(turnos_nuevos=1)) == "1 turno nuevo"
    r = ResultadoSync(turnos_nuevos=1, libres_ocupados=1, turnos_cancelados=1, libres_creados=2, libres_borrados=1)
    assert resumen_corto(r) == "2 turnos nuevos, 1 turno cancelado y 3 LIBRE acomodados"


def test_estado_para_la_pantalla(ruta, config, cliente):
    repo = _repo(ruta)
    assert presentar_estado_sync(estado_actual(repo, INICIO))["texto"] == "Calendar sin sincronizar"
    proceso = _proceso(ruta, config, lambda: cliente)
    proceso._tomar_turno(repo)
    assert presentar_estado_sync(estado_actual(repo, INICIO))["texto"] == "Sincronizando…"
    repo.guardar_estado(CLAVE_ULTIMA, a_texto(INICIO))
    assert presentar_estado_sync(estado_actual(repo, INICIO + timedelta(seconds=5)))["texto"] == "Calendar al día · 15:30"
    assert presentar_estado_sync(estado_actual(repo, INICIO + timedelta(minutes=2)))["clase"] == "apagada"


def test_los_avisos_de_la_pasada_quedan_para_la_pantalla(ruta, config, cliente, servicio_falso):
    # Un «Turno libre» que se repite (serie sin migrar): el sistema no toca los LIBRE y lo avisa arriba.
    manana = INICIO + timedelta(days=1)
    ocurrencia = servicio_falso.agregar_evento(summary="Turno libre", colorId="4", recurringEventId="serie",
                                               start={"dateTime": manana.isoformat()},
                                               end={"dateTime": (manana + timedelta(minutes=90)).isoformat()})
    repo = _repo(ruta)
    proceso = _proceso(ruta, config, lambda: cliente)

    def avisos_en_pantalla() -> list[str]:
        proceso._tomar_turno(repo)  # la sincronización sigue andando
        return presentar_estado_sync(estado_actual(repo, INICIO))["avisos"]

    proceso.correr(una_vez=True)
    [aviso] = avisos_en_pantalla()
    assert aviso.startswith("En el Calendar hay LIBRE que se repiten todas las semanas")
    assert "py -m turnos.cli_google migrar-libres" in aviso
    assert presentar_estado_sync(estado_actual(repo, INICIO + timedelta(minutes=5)))["avisos"] == []  # si se apagó, no
    # Cuando la serie ya no está (por ejemplo, después de migrar), el aviso se va.
    servicio_falso.eventos[ocurrencia["id"]]["status"] = "cancelled"
    proceso.correr(una_vez=True)
    assert avisos_en_pantalla() == []


# ------------------------------------------------------------------ consola
def _escribir_config(tmp_path, **cambios) -> str:
    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps({**CONFIG, **cambios}), encoding="utf-8")
    return str(ruta)


def test_consola_simular_muestra_lo_que_haria_sin_escribir(tmp_path, servicio_falso):
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False)
    salida = io.StringIO()
    codigo = main_sync(["--config", _escribir_config(tmp_path, semanas_de_libre=2), "--simular"],
                       fabrica=lambda _c, _b: (lambda: cliente), salida=salida)
    texto = salida.getvalue()
    assert codigo == 0 and "Crear LIBRE (haría)" in texto and "Fue una simulación" in texto
    assert servicio_falso.llamadas_de("events.insert") == []


def test_consola_una_vez_escribe_y_resume(tmp_path, servicio_falso):
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False)
    salida = io.StringIO()
    codigo = main_sync(["--config", _escribir_config(tmp_path, semanas_de_libre=2), "--una-vez"],
                       fabrica=lambda _c, _b: (lambda: cliente), salida=salida)
    assert codigo == 0 and "LIBRE creados:" in salida.getvalue()


def test_consola_sin_config(tmp_path, capsys):
    assert main_sync(["--config", str(tmp_path / "no.json"), "--una-vez"]) == 1
    assert "config.example.json" in capsys.readouterr().err


def test_consola_avisa_el_modo_solo_lectura(tmp_path, servicio_falso):
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=True)
    salida = io.StringIO()
    main_sync(["--config", _escribir_config(tmp_path, modo_solo_lectura=True, semanas_de_libre=2), "--una-vez"],
              fabrica=lambda _c, _b: (lambda: cliente), salida=salida)
    assert "modo_solo_lectura" in salida.getvalue() and "(sin escribir)" in salida.getvalue()


def test_consola_continua_muestra_solo_lo_nuevo(tmp_path, servicio_falso, monkeypatch):
    """Andando sin parar no repite cada 15 s los mismos avisos ni la lista de lo que no escribe."""
    manana = datetime.now(TZ).replace(hour=15, minute=0, second=0, microsecond=0) + timedelta(days=1)
    servicio_falso.agregar_evento(summary="LIBRE", colorId="4", recurringEventId="serie",
                                  start={"dateTime": manana.isoformat()},
                                  end={"dateTime": (manana + timedelta(minutes=90)).isoformat()})
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=True)

    class ProcesoDePrueba(ProcesoSync):
        pasadas = 0

        def _esperar(self, _repo, _segundos):
            ProcesoDePrueba.pasadas += 1
            if ProcesoDePrueba.pasadas == 2:  # entre la 2.ª y la 3.ª pasada llega un turno desde el celular
                servicio_falso.agregar_evento(summary="Ana Ruiz", colorId="4",
                                              start={"dateTime": (manana + timedelta(hours=2)).isoformat()},
                                              end={"dateTime": (manana + timedelta(hours=3)).isoformat()})
            if ProcesoDePrueba.pasadas == 4:
                self.detener.set()

    monkeypatch.setattr("turnos.sincronizar.ProcesoSync", ProcesoDePrueba)
    salida = io.StringIO()
    main_sync(["--config", _escribir_config(tmp_path, modo_solo_lectura=True, semanas_de_libre=2)],
              fabrica=lambda _c, _b: (lambda: cliente), salida=salida)
    texto = salida.getvalue()
    assert ProcesoDePrueba.pasadas == 4
    assert texto.count("AVISO: En el Calendar hay LIBRE que se repiten todas las semanas") == 1
    assert texto.count("Eventos leídos") == 2 and "Turno nuevo: Ana Ruiz" in texto
    assert texto.count("Sin escribir en el Calendar") == 1  # aparece cuando hay algo nuevo (normalizar el turno)
    assert "- Lara: LIBRE" not in texto  # no lista uno por uno lo que no escribe


# ------------------------------------------------------------------ cambios en Nosotras
NATI = {"id": 2, "nombre": "Nati", "color_id": "2", "bloque_habitual_min": 60,
        "horarios_por_dia": {"miercoles": {"inicio": "14:00", "fin": "19:00"}}}


def _reescribir(ruta_config: str, contenido: str) -> None:
    anterior = os.stat(ruta_config).st_mtime_ns
    with open(ruta_config, "w", encoding="utf-8") as archivo:
        archivo.write(contenido)
    os.utime(ruta_config, ns=(anterior + 1_000_000_000, anterior + 1_000_000_000))  # que se note el cambio


def test_toma_las_empleadas_nuevas_sin_reiniciar(tmp_path, ruta, cliente):
    ruta_config = _escribir_config(tmp_path)
    informes = []
    proceso = _proceso(ruta, cargar_config(ruta_config), lambda: cliente, informar=informes.append,
                       ruta_config=ruta_config)
    _reescribir(ruta_config, json.dumps({**CONFIG, "empleadas": [*CONFIG["empleadas"], NATI]}))
    assert proceso.correr(una_vez=True) == 0
    assert [e.nombre for e in proceso.config.empleadas] == ["Lara", "Nati"]
    assert informes[0].libres_creados == 3 + 5


def test_config_con_error_no_frena_la_sincronizacion(tmp_path, ruta, cliente):
    ruta_config = _escribir_config(tmp_path)
    avisos = []
    proceso = _proceso(ruta, cargar_config(ruta_config), lambda: cliente, avisar=avisos.append,
                       ruta_config=ruta_config)
    assert proceso._recargar_config_si_cambio() is False  # sin cambios
    _reescribir(ruta_config, "{roto")
    assert proceso._recargar_config_si_cambio() is False
    assert [e.nombre for e in proceso.config.empleadas] == ["Lara"] and "tiene un error" in avisos[-1]
    assert proceso._recargar_config_si_cambio() is False and len(avisos) == 1  # avisa una sola vez


def test_si_se_renueva_la_sesion_desde_la_pantalla_usa_el_token_nuevo(ruta, config, cliente):
    clientes = []

    def fabrica():
        clientes.append(cliente)
        return cliente

    reloj = Reloj()
    avisado = []

    def dormir(segundos, evento):  # mientras espera la próxima pasada, se inicia sesión desde la pantalla
        if not avisado:
            avisado.append(1)
            otra = _repo(ruta)
            avisar_sesion_nueva(otra, reloj.ahora + timedelta(seconds=1))
            otra.conexion.close()
        return reloj.dormir(segundos, evento)

    pasadas = []

    def informar(_resultado):
        pasadas.append(1)
        if len(pasadas) == 2:
            proceso.detener.set()

    proceso = ProcesoSync(ruta, config, fabrica, reloj=reloj, dormir=dormir, informar=informar)
    assert proceso.correr() == 0
    assert len(pasadas) == 2 and len(clientes) == 2  # el cliente viejo se dejó: venía con la sesión anterior
    assert _repo(ruta).leer_estado(CLAVE_ERROR) == ""  # sin errores en el medio
