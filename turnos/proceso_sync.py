"""Proceso de sincronización: una pasada cada ``intervalo_sync_segundos`` (Etapa 3: RF10, RF13, RNF4).

- **Uno solo:** antes de empezar toma un "turno" en la base (``estado_sync``) y lo renueva mientras
  corre. Si ya hay otra sincronización andando (por ejemplo la pantalla web y la consola a la vez),
  no arranca una segunda (RNF4).
- **PC apagada:** al arrancar, la primera pasada se pone al día con todo lo que cambió (RF13).
- **Sin internet o errores de Google:** no se cae. Guarda el aviso para la pantalla y reintenta con
  espera progresiva (hasta 1 minuto sin conexión, hasta 5 minutos ante otros errores).
- **Cambios locales:** ``pedir_sincronizacion`` adelanta la próxima pasada (RF10).
- **Botón «Sincronizar»:** la pantalla pide una pasada y ``esperar_pasada`` espera a que termine una
  que haya arrancado después del pedido, para mostrar cómo quedó.
"""

from __future__ import annotations

import json
import os
import socket
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from turnos.base_datos import conectar
from turnos.calendario_google import ClienteCalendar
from turnos.config import ConfigError, ConfigSistema, cargar_config
from turnos.correo import Enviador, mandar_pendientes
from turnos.repositorio import Repositorio, a_texto, de_texto
from turnos.resumen import anotar_mandado, mandar_si_toca, ultimo_sabado
from turnos.sesion_google import ErrorGoogle, SesionRequeridaError, SinConexionError
from turnos.sincronizacion import ResultadoSync, Sincronizador

CLAVE_TURNO = "proceso_sync"
CLAVE_PEDIDO = "pedido_sync"
CLAVE_ERROR = "ultimo_error"
CLAVE_ERROR_DESDE = "ultimo_error_desde"
CLAVE_ULTIMA = "ultima_sync"
CLAVE_INTENTO = "ultimo_intento"  # cuándo arrancó la última pasada que terminó, bien o con error
CLAVE_RESUMEN = "resumen_ultima"  # qué cambió en la última pasada que anduvo, para la pantalla
CLAVE_AVISOS = "avisos_ultima"  # avisos de la última pasada que anduvo (ej. LIBRE repetidos sin migrar)
CLAVE_SESION_NUEVA = "sesion_google_nueva"  # la pantalla inició sesión con Google: hay que usar el token nuevo
CLAVE_PAUSA = "sync_en_pausa"  # la pantalla pidió frenar la sincronización (migración, reinicio del estado)
CLAVE_SOLO_LECTURA_DESDE = "solo_lectura_desde"  # cuándo se vio por primera vez andando en modo solo lectura
MAX_PAUSA = timedelta(minutes=20)  # si quien pidió la pausa se cayó, la sincronización sigue sola
VENCIMIENTO_TURNO = timedelta(seconds=60)
RENOVAR_CADA = timedelta(seconds=10)
ESPERA_MAX_SIN_CONEXION = 60
ESPERA_MAX_ERROR = 300
ESPERA_SESION_VENCIDA = 300
ESPERA_SI_QUEDAN_ESCRITURAS = 2
ESPERA_SINCRONIZAR_AHORA = 20  # lo que la pantalla espera la pasada pedida con el botón

AVISO_SIN_CONEXION = "Sin conexión a internet: el sistema reintenta solo."
AVISO_SESION = "Hay que volver a iniciar sesión con Google: python -m turnos.cli_google login"


def nuevo_id_de_proceso() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


def tomar_turno(repo: Repositorio, quien: str, ahora: datetime) -> bool:
    """Toma (o renueva) el turno de escribir en el Calendar. False si otro proceso lo tiene vigente."""
    c = repo.conexion
    c.commit()
    c.execute("BEGIN IMMEDIATE")
    try:
        valor = repo.leer_estado(CLAVE_TURNO)
        if valor:
            datos = json.loads(valor)
            if datos["id"] != quien and ahora - de_texto(datos["latido"], ahora.tzinfo) < VENCIMIENTO_TURNO:
                c.rollback()
                return False
        repo.guardar_estado(CLAVE_TURNO, json.dumps({"id": quien, "latido": a_texto(ahora)}))
        c.commit()
        return True
    except BaseException:
        c.rollback()
        raise


def soltar_turno(repo: Repositorio, quien: str) -> None:
    valor = repo.leer_estado(CLAVE_TURNO)
    if valor and json.loads(valor)["id"] == quien:
        repo.conexion.execute("DELETE FROM estado_sync WHERE clave = ?", (CLAVE_TURNO,))
        repo.commit()


def pedir_sincronizacion(repo: Repositorio, ahora: datetime) -> None:
    """Pide adelantar la próxima pasada (por ejemplo después de agendar desde el sistema)."""
    repo.guardar_estado(CLAVE_PEDIDO, a_texto(ahora))
    repo.commit()


def avisar_sesion_nueva(repo: Repositorio, ahora: datetime) -> None:
    """Se inició sesión con Google de nuevo: la sincronización deja el cliente viejo y pasa enseguida."""
    repo.guardar_estado(CLAVE_SESION_NUEVA, a_texto(ahora))
    pedir_sincronizacion(repo, ahora)


def pausar_sincronizacion(repo: Repositorio, ahora: datetime) -> None:
    """Pide que la sincronización suelte su turno y espere (se reanuda sola a los 20 minutos)."""
    repo.guardar_estado(CLAVE_PAUSA, a_texto(ahora + MAX_PAUSA))
    repo.commit()


def reanudar_sincronizacion(repo: Repositorio) -> None:
    repo.conexion.execute("DELETE FROM estado_sync WHERE clave = ?", (CLAVE_PAUSA,))
    repo.commit()


def sincronizacion_pausada(repo: Repositorio, ahora: datetime) -> bool:
    hasta = repo.leer_estado(CLAVE_PAUSA)
    return bool(hasta) and ahora < de_texto(hasta, ahora.tzinfo)


@dataclass(frozen=True)
class EstadoSync:
    """Lo que muestra la pantalla: cuándo fue la última pasada y si hay algún problema."""

    ultima: datetime | None
    error: str | None
    error_desde: datetime | None
    activa: bool
    avisos: tuple[str, ...] = ()  # cosas que el sistema no hace hasta que alguien las resuelva


def resumen_corto(r: ResultadoSync) -> str:
    """Qué cambió en una pasada, en pocas palabras («1 turno nuevo y 2 LIBRE acomodados»)."""
    conteos = (
        (r.turnos_nuevos + r.libres_ocupados, "turno nuevo", "turnos nuevos"),
        (r.turnos_modificados, "turno cambiado", "turnos cambiados"),
        (r.turnos_cancelados, "turno cancelado", "turnos cancelados"),
        (r.bloqueos_nuevos, "bloqueo nuevo", "bloqueos nuevos"),
        (r.verificaciones_nuevas, "para revisar", "para revisar"),
        (r.libres_creados + r.libres_borrados + r.libres_corregidos, "LIBRE acomodado", "LIBRE acomodados"),
        (r.titulos_normalizados, "título corregido", "títulos corregidos"),
    )
    partes = [f"{n} {uno if n == 1 else varios}" for n, uno, varios in conteos if n]
    if not partes:
        return ""
    return partes[0] if len(partes) == 1 else f"{', '.join(partes[:-1])} y {partes[-1]}"


def esperar_pasada(repo: Repositorio, pedido: datetime, *, segundos: float = ESPERA_SINCRONIZAR_AHORA,
                   dormir: Callable[[float], None] = time.sleep,
                   reloj: Callable[[], float] = time.monotonic) -> EstadoSync | None:
    """Espera a que termine una pasada que arrancó después de ``pedido`` (botón «Sincronizar»).

    Devuelve cómo quedó (con el error, si falló), o None si no terminó a tiempo: sigue sola.
    """
    desde = a_texto(pedido)
    limite = reloj() + segundos
    while True:
        repo.conexion.commit()  # para ver lo que escribe el proceso de sincronización
        intento = repo.leer_estado(CLAVE_INTENTO)
        if intento and intento >= desde:
            return estado_actual(repo, datetime.now(pedido.tzinfo))
        if reloj() >= limite:
            return None
        dormir(0.3)


def estado_actual(repo: Repositorio, ahora: datetime) -> EstadoSync:
    ultima = repo.leer_estado(CLAVE_ULTIMA)
    error = repo.leer_estado(CLAVE_ERROR) or None
    desde = repo.leer_estado(CLAVE_ERROR_DESDE)
    turno = repo.leer_estado(CLAVE_TURNO)
    activa = False
    if turno:
        latido = de_texto(json.loads(turno)["latido"], ahora.tzinfo)
        activa = ahora - latido < VENCIMIENTO_TURNO
    try:
        avisos = tuple(str(a) for a in json.loads(repo.leer_estado(CLAVE_AVISOS) or "[]"))
    except (ValueError, TypeError):
        avisos = ()
    return EstadoSync(
        ultima=de_texto(ultima, ahora.tzinfo) if ultima else None,
        error=error,
        error_desde=de_texto(desde, ahora.tzinfo) if desde and error else None,
        activa=activa,
        avisos=avisos,
    )


class ProcesoSync:
    def __init__(
        self,
        ruta_base_datos: str | Path,
        config: ConfigSistema,
        fabrica_cliente: Callable[[], ClienteCalendar],
        *,
        simular: bool = False,
        informar: Callable[[ResultadoSync], None] | None = None,
        avisar: Callable[[str], None] | None = None,
        reloj: Callable[[], datetime] | None = None,
        dormir: Callable[[float, threading.Event], bool] | None = None,
        ruta_config: str | Path | None = None,
        fabrica_correo: Callable[[], Enviador] | None = None,
    ) -> None:
        self.ruta = Path(ruta_base_datos)
        # Los mails que no salieron al momento (por ejemplo sin internet) se mandan en cada pasada.
        self.fabrica_correo = fabrica_correo
        self.config = config
        self.fabrica_cliente = fabrica_cliente
        self.simular = simular
        self.informar = informar or (lambda _r: None)
        self.avisar = avisar or (lambda _t: None)
        self.reloj = reloj or (lambda: datetime.now(config.zona_horaria))
        self.dormir = dormir or (lambda segundos, evento: evento.wait(segundos))
        self.id = nuevo_id_de_proceso()
        # Si se cambian las empleadas desde Nosotras, la pasada siguiente usa la config nueva.
        self.ruta_config = Path(ruta_config) if ruta_config else None
        self._version_config = self._version_de_config()
        self.despertar = threading.Event()
        self.detener = threading.Event()

    # ---------------------------------------------------------------- un solo proceso
    def _tomar_turno(self, repo: Repositorio) -> bool:
        return tomar_turno(repo, self.id, self.reloj())

    def _soltar_turno(self, repo: Repositorio) -> None:
        soltar_turno(repo, self.id)

    # ---------------------------------------------------------------- bucle
    def correr(self, una_vez: bool = False) -> int:
        """Corre hasta que se pida detener (o una sola pasada). Devuelve 0 si anduvo, 2 si ya había otra."""
        conexion = conectar(self.ruta)
        repo = Repositorio(conexion, self.config.zona_horaria)
        try:
            if not self.simular and not self._tomar_turno(repo):
                self.avisar("Ya hay otra sincronización andando en esta PC: no se abre una segunda.")
                return 2
            cliente: ClienteCalendar | None = None
            errores = 0
            sesion_vista = repo.leer_estado(CLAVE_SESION_NUEVA)
            while True:
                if self._recargar_config_si_cambio():
                    cliente = None  # por si cambió el calendario o el modo solo lectura
                sesion = repo.leer_estado(CLAVE_SESION_NUEVA)
                if sesion != sesion_vista:  # se renovó la sesión desde la pantalla: el cliente viejo vence
                    cliente, sesion_vista = None, sesion
                if not self.simular and not una_vez and sincronizacion_pausada(repo, self.reloj()):
                    self._esperar_pausa(repo)  # la pantalla está migrando o reiniciando: se suelta el turno y se espera
                    if self.detener.is_set():
                        return 0
                    continue
                inicio = self.reloj()
                try:
                    if cliente is None:
                        cliente = self.fabrica_cliente()
                    resultado = Sincronizador(repo, cliente, self.config, simular=self.simular).sincronizar(inicio)
                    errores = 0
                    if not self.simular:
                        self._guardar_error(repo, None)
                        repo.guardar_estado(CLAVE_RESUMEN, resumen_corto(resultado))
                        repo.guardar_estado(CLAVE_AVISOS, json.dumps(list(dict.fromkeys(resultado.avisos)),
                                                                     ensure_ascii=False))
                    if not self.simular and self.config.modo_solo_lectura and not repo.leer_estado(CLAVE_SOLO_LECTURA_DESDE):
                        repo.guardar_estado(CLAVE_SOLO_LECTURA_DESDE, a_texto(inicio))  # para contar los días
                    self.informar(resultado)
                    espera = ESPERA_SI_QUEDAN_ESCRITURAS if resultado.quedan_escrituras else self.config.intervalo_sync_segundos
                except SesionRequeridaError as exc:
                    cliente, errores = None, errores + 1
                    self._registrar_falla(repo, AVISO_SESION, exc)
                    espera = ESPERA_SESION_VENCIDA
                except SinConexionError as exc:
                    errores += 1
                    self._registrar_falla(repo, AVISO_SIN_CONEXION, exc)
                    espera = min(self.config.intervalo_sync_segundos * 2 ** (errores - 1), ESPERA_MAX_SIN_CONEXION)
                except ErrorGoogle as exc:
                    cliente, errores = None, errores + 1
                    self._registrar_falla(repo, f"Error con Google Calendar: {exc}", exc)
                    espera = min(self.config.intervalo_sync_segundos * 2 ** (errores - 1), ESPERA_MAX_ERROR)
                except Exception as exc:  # noqa: BLE001 - un error inesperado no puede frenar la sincronización
                    cliente, errores = None, errores + 1
                    self._registrar_falla(repo, f"Error inesperado en la sincronización ({type(exc).__name__}: {exc})", exc)
                    espera = min(self.config.intervalo_sync_segundos * 2 ** (errores - 1), ESPERA_MAX_ERROR)
                self._armar_resumen(repo)
                self._mandar_correos(repo)
                if not self.simular:
                    # Con esto el pedido queda atendido aunque la pasada falle (si no, reintentaría cada segundo).
                    repo.guardar_estado(CLAVE_INTENTO, a_texto(inicio))
                    repo.commit()
                if una_vez or self.detener.is_set():
                    return 0
                self._esperar(repo, espera)
                if self.detener.is_set():
                    return 0
        finally:
            try:
                if not self.simular:
                    self._soltar_turno(repo)
            finally:
                conexion.close()

    def _esperar_pausa(self, repo: Repositorio) -> None:
        """Suelta el turno mientras la pantalla trabaja sola con el Calendar, y lo vuelve a tomar al terminar."""
        self._soltar_turno(repo)
        while not self.detener.is_set():
            self.dormir(1.0, self.despertar)
            self.despertar.clear()
            repo.conexion.commit()  # para ver lo que escribe la pantalla
            if not sincronizacion_pausada(repo, self.reloj()):
                break
        if not self.detener.is_set():
            self._tomar_turno(repo)

    def _armar_resumen(self, repo: Repositorio) -> None:
        """El sábado, 45 minutos después del último turno: el resumen de la semana va a la cola de mails (sale
        enseguida, en ``_mandar_correos``). Nunca frena la sincronización."""
        if self.simular or self.fabrica_correo is None:
            return
        momento = self.reloj()
        try:
            correo_id = mandar_si_toca(repo, self.config, momento)
        except Exception as exc:  # noqa: BLE001 - un resumen que no se arma no puede frenar nada
            repo.conexion.rollback()
            texto = f"No se pudo armar el resumen de la semana ({type(exc).__name__}: {exc})."
            self.avisar(texto)
            try:  # para no reintentarlo en cada pasada: desde la pantalla se puede mandar a mano
                anotar_mandado(repo, ultimo_sabado(momento.astimezone(self.config.zona_horaria).date()), momento,
                               error=texto)
            except Exception:  # noqa: BLE001
                repo.conexion.rollback()
            return
        if correo_id is not None:
            self.avisar("Resumen de la semana listo para mandar por mail.")

    def _mandar_correos(self, repo: Repositorio) -> None:
        """Los mails de Avanzados que quedaron sin mandar. Nunca frena la sincronización."""
        if self.simular or self.fabrica_correo is None:
            return
        try:
            r = mandar_pendientes(repo, self.config, self.fabrica_correo, self.reloj())
        except Exception as exc:  # noqa: BLE001
            repo.conexion.rollback()
            self.avisar(f"No se pudieron revisar los mails para mandar ({type(exc).__name__}: {exc}).")
            return
        for c in r.enviados:
            self.avisar(f"Mail mandado a {r.para}: {c.asunto}")
        if r.error:
            self.avisar(f"Mail sin mandar: {r.error}")

    def _version_de_config(self) -> float | None:
        try:
            return self.ruta_config.stat().st_mtime_ns if self.ruta_config else None
        except OSError:
            return None

    def _recargar_config_si_cambio(self) -> bool:
        version = self._version_de_config()
        if version is None or version == self._version_config:
            return False
        self._version_config = version
        try:
            self.config = cargar_config(self.ruta_config)
        except ConfigError as exc:
            self.avisar(f"config.json cambió pero tiene un error ({exc}): se sigue con la anterior.")
            return False
        return True

    def _registrar_falla(self, repo: Repositorio, texto: str, exc: BaseException) -> None:
        repo.conexion.rollback()
        if not self.simular:
            self._guardar_error(repo, texto)
        self.avisar(texto)

    def _guardar_error(self, repo: Repositorio, texto: str | None) -> None:
        anterior = repo.leer_estado(CLAVE_ERROR) or None
        repo.guardar_estado(CLAVE_ERROR, texto or "")
        if texto and texto != anterior:
            repo.guardar_estado(CLAVE_ERROR_DESDE, a_texto(self.reloj()))
        repo.commit()

    def _esperar(self, repo: Repositorio, segundos: float) -> None:
        """Espera hasta la próxima pasada; se adelanta si alguien la pide o si se pide detener."""
        objetivo = self.reloj() + timedelta(seconds=segundos)
        ultima = repo.leer_estado(CLAVE_INTENTO) or repo.leer_estado(CLAVE_ULTIMA)
        renovado = self.reloj()
        while not self.detener.is_set():
            restante = (objetivo - self.reloj()).total_seconds()
            if restante <= 0:
                return
            if self.dormir(min(1.0, restante), self.despertar):
                self.despertar.clear()
                return
            pedido = repo.leer_estado(CLAVE_PEDIDO)
            repo.conexion.commit()  # cerrar la lectura para ver lo que escriben otros procesos
            if pedido and (ultima is None or pedido > ultima):
                return
            if not self.simular and sincronizacion_pausada(repo, self.reloj()):
                return
            if not self.simular and self.reloj() - renovado >= RENOVAR_CADA:
                self._tomar_turno(repo)
                renovado = self.reloj()


def fabrica_desde_config(config: ConfigSistema, base: Path,
                         ruta_config: str | Path | None = None) -> Callable[[], ClienteCalendar]:
    """Crea el cliente de Google; con ``ruta_config`` relee la config (por si cambió) cada vez."""
    def crear() -> ClienteCalendar:
        actual = config
        if ruta_config is not None:
            try:
                actual = cargar_config(ruta_config)
            except ConfigError:
                pass
        return ClienteCalendar.desde_config(actual, base)

    return crear
