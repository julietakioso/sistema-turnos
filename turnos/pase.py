"""Pase al local (Etapa 7): de «mirar sin escribir» a usar el sistema de verdad, paso a paso desde la pantalla.

1. **Solo lectura:** el sistema lee el Calendar y registra, pero no escribe nada. La pantalla cuenta los días.
2. **Fijar la fecha de implementación:** hace una copia de la base, reinicia lo que el sistema fue anotando
   mientras miraba (turnos, LIBRE, bloqueos, verificaciones, recordatorios e invitaciones a volver; las clientas y
   las empleadas se quedan, y lo resuelto en Verificación también: ``decisiones_solo_lectura``) y guarda la fecha en
   ``config.json``.
3. **Migrar y habilitar la escritura:** pasa los LIBRE repetidos a LIBRE sueltos (RF8), crea los del sistema y
   saca el modo solo lectura. Corre en segundo plano con la sincronización pausada.

Nada de esto toca lo que ya pasó en el Calendar (RNF9).
"""

from __future__ import annotations

import io
import json
import sqlite3
import threading
import time as reloj_de_pared
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from pathlib import Path

from turnos.calendario_google import ClienteCalendar
from turnos.config import ConfigError, cargar_config, empleadas_de_ejemplo, guardar_config
from turnos.migracion import MESES_POR_DEFECTO, MigracionDetenida, PlanMigracion, migrar, planificar
from turnos.modelos import ConfigSistema
from turnos.proceso_sync import (
    CLAVE_SOLO_LECTURA_DESDE,
    nuevo_id_de_proceso,
    pausar_sincronizacion,
    pedir_sincronizacion,
    reanudar_sincronizacion,
    soltar_turno,
    tomar_turno,
)
from turnos.repositorio import Repositorio, a_texto, de_texto
from turnos.sincronizacion import Sincronizador

CLAVE_FECHA_FIJADA = "pase_fecha_fijada"  # JSON: la fecha elegida y cuándo se hizo (con la copia de la base)
CLAVE_MIGRADO = "pase_migrado"  # cuándo terminó la migración y se habilitó la escritura
MAX_DIAS_ADELANTE = 30
ESPERA_PAUSA = 25.0  # segundos que se espera a que la sincronización suelte el turno
MAX_PASADAS_LIBRE = 30
# Lo que la sincronización fue anotando mientras miraba: se reinicia al fijar la fecha.
TABLAS_A_REINICIAR = ("verificacion_turnos", "verificaciones", "recordatorios", "invitaciones",
                      "historial_invitaciones", "turnos", "bloques_libres", "bloqueos")
CLAVES_A_REINICIAR = ("ultima_sync", "ultimo_intento", "resumen_ultima", "avisos_ultima", "ultimo_error",
                      "ultimo_error_desde", "pedido_sync", "equivalencias_color")


class PaseError(Exception):
    """Algo impide hacer el paso: el mensaje dice qué falta, en palabras para la pantalla."""


# ==================================================================== qué falta para pasar
@dataclass(frozen=True)
class Paso:
    titulo: str
    listo: bool
    detalle: str = ""
    enlace: str | None = None  # a dónde ir a resolverlo
    informativo: bool = False  # no es un «falta»: solo cuenta algo


@dataclass(frozen=True)
class EstadoPase:
    pasos: tuple[Paso, ...]
    en_solo_lectura: bool
    dias_en_solo_lectura: int | None  # «Día 3»: None si todavía no anduvo ninguna pasada
    fecha_fijada: date | None  # la que se fijó desde el pase (con copia de la base)
    migrado: bool
    puede_fijar_fecha: bool
    puede_migrar: bool


def dias_en_solo_lectura(repo: Repositorio, ahora: datetime) -> int | None:
    desde = repo.leer_estado(CLAVE_SOLO_LECTURA_DESDE)
    if not desde:
        return None
    return (ahora.date() - de_texto(desde, ahora.tzinfo).astimezone(ahora.tzinfo).date()).days + 1


def fecha_fijada(repo: Repositorio) -> date | None:
    datos = repo.leer_estado(CLAVE_FECHA_FIJADA)
    try:
        return date.fromisoformat(json.loads(datos)["fecha"]) if datos else None
    except (ValueError, KeyError, TypeError):
        return None


def estado_del_pase(repo: Repositorio, config: ConfigSistema, ahora: datetime, *, sesion_ok: bool,
                    clientas: int, pendientes: int, resumen_pasada: str | None,
                    hoja_creada: bool) -> EstadoPase:
    """Cada paso con su estado, para armar la lista de la pantalla."""
    ejemplo = empleadas_de_ejemplo(config.empleadas)
    solo_lectura = config.modo_solo_lectura
    dias = dias_en_solo_lectura(repo, ahora) if solo_lectura else None
    fijada = fecha_fijada(repo)
    migrado = not solo_lectura  # con la escritura habilitada ya no hay nada para hacer acá
    ejemplo_cal = config.calendario_id.lower().startswith("ejemplo")
    pasos = [
        Paso("Las empleadas de verdad", not ejemplo,
             "Cargadas con su color y sus horarios." if not ejemplo
             else f"Siguen las de ejemplo ({', '.join(ejemplo)}): cargá las reales.", "/nosotras"),
        Paso("El horario del local", config.horario_local is not None,
             "Guardado." if config.horario_local is not None else "Falta guardarlo en Avanzados.",
             "/nosotras/avanzados"),
        Paso("El calendario del local", not ejemplo_cal,
             "Conectado." if not ejemplo_cal else "config.json todavía tiene el calendario de ejemplo."),
        Paso("La sesión de Google", sesion_ok,
             "Iniciada con todos los permisos." if sesion_ok else "Falta iniciar sesión (aviso de arriba)."),
        Paso("Las clientas", clientas > 0,
             f"{clientas} cargadas." if clientas else "Todavía no hay: Clientas → Importar del Calendar.", "/clientas"),
        Paso("La hoja de clientas", hoja_creada,
             "Creada." if hoja_creada else "Opcional: Clientas → Crear la hoja.", "/clientas", informativo=True),
    ]
    if solo_lectura:
        if dias is None:
            detalle = "Todavía no anduvo ninguna pasada de la sincronización."
        else:
            detalle = f"Día {dias} mirando el Calendar sin escribir nada."
            if dias < 3:
                detalle += " Conviene dejarlo unos días."
        if resumen_pasada:
            detalle += f" Última pasada: {resumen_pasada}."
        pasos.append(Paso("Solo lectura", dias is not None and dias >= 1, detalle, informativo=True))
        pasos.append(Paso("Lo que quedó para revisar", pendientes == 0,
                          "Nada pendiente." if not pendientes
                          else f"{pendientes} pendiente{'s' if pendientes != 1 else ''} en Verificación.",
                          "/agenda", informativo=True))
    pasos.append(Paso("La fecha de implementación", fijada is not None or not solo_lectura,
                      f"Fijada desde el {fijada.day}/{fijada.month}/{fijada.year}." if fijada
                      else ("Ya está en uso." if not solo_lectura else "Falta fijarla (paso 2).")))
    pasos.append(Paso("Escritura habilitada y LIBRE migrados", migrado,
                      "Hecho." if migrado else "Falta (paso 3)."))
    base_lista = not ejemplo and not ejemplo_cal and sesion_ok
    return EstadoPase(
        pasos=tuple(pasos), en_solo_lectura=solo_lectura, dias_en_solo_lectura=dias, fecha_fijada=fijada,
        migrado=migrado, puede_fijar_fecha=solo_lectura and base_lista,
        puede_migrar=solo_lectura and base_lista and fijada is not None,
    )


# ==================================================================== frenar la sincronización
def tomar_la_base(repo: Repositorio, ahora: Callable[[], datetime], *, espera: float = ESPERA_PAUSA,
                  dormir: Callable[[float], None] = reloj_de_pared.sleep) -> str:
    """Pausa la sincronización y toma su turno. Devuelve el id con el que hay que soltarlo.

    Si la pantalla no tiene sincronización andando, el turno se toma enseguida. Si hay otra (por ejemplo
    ``python -m turnos.sincronizar`` en otra ventana) y no lo suelta, se avisa.
    """
    quien = nuevo_id_de_proceso()
    pausar_sincronizacion(repo, ahora())
    limite = reloj_de_pared.monotonic() + espera
    while True:
        repo.conexion.commit()  # para ver cuándo la sincronización suelta el turno
        if tomar_turno(repo, quien, ahora()):
            return quien
        if reloj_de_pared.monotonic() >= limite:
            reanudar_sincronizacion(repo)
            raise PaseError("No se pudo pausar la sincronización: hay otra andando (¿otra ventana con "
                            "py -m turnos.sincronizar?). Cerrala y probá de nuevo.")
        dormir(0.3)


def soltar_la_base(repo: Repositorio, quien: str) -> None:
    soltar_turno(repo, quien)
    reanudar_sincronizacion(repo)


# ==================================================================== fijar la fecha y reiniciar lo simulado
@dataclass(frozen=True)
class ResultadoFecha:
    fecha: date
    copia: Path
    borrados: dict[str, int]


def copiar_base(conexion: sqlite3.Connection, carpeta: Path, ahora: datetime) -> Path:
    """Copia la base entera (con el modo seguro de SQLite, aunque otro proceso la esté usando)."""
    carpeta.mkdir(parents=True, exist_ok=True)
    destino = carpeta / f"turnos-{ahora:%Y%m%d-%H%M%S}.db"
    copia = sqlite3.connect(destino)
    try:
        conexion.commit()
        conexion.backup(copia)
    finally:
        copia.close()
    return destino


def validar_fecha(fecha: date | None, hoy: date) -> date:
    if fecha is None:
        raise PaseError("Elegí desde qué día se usa el sistema.")
    if fecha < hoy:
        raise PaseError("Esa fecha ya pasó: la implementación empieza hoy o más adelante.")
    if fecha > hoy + timedelta(days=MAX_DIAS_ADELANTE):
        raise PaseError(f"Como mucho dentro de {MAX_DIAS_ADELANTE} días.")
    return fecha


def fijar_fecha_de_implementacion(repo: Repositorio, ruta_config: Path, ruta_base: Path, fecha: date | None,
                                  ahora: Callable[[], datetime], *, espera: float = ESPERA_PAUSA,
                                  dormir: Callable[[float], None] = reloj_de_pared.sleep) -> ResultadoFecha:
    """Paso 2: copia de la base, reinicio de lo simulado y la fecha en ``config.json``.

    Solo en modo solo lectura: con la escritura habilitada, lo que anotó el sistema ya es de verdad.
    """
    cfg = cargar_config(ruta_config)
    if not cfg.modo_solo_lectura:
        raise PaseError("El sistema ya escribe en el Calendar: no se reinicia lo anotado.")
    if empleadas_de_ejemplo(cfg.empleadas):
        raise PaseError("Primero cargá las empleadas reales en Nosotras.")
    fecha = validar_fecha(fecha, ahora().date())
    quien = tomar_la_base(repo, ahora, espera=espera, dormir=dormir)
    try:
        copia = copiar_base(repo.conexion, ruta_base.resolve().parent / "copias", ahora())
        borrados: dict[str, int] = {}
        for tabla in TABLAS_A_REINICIAR:
            borrados[tabla] = repo.conexion.execute(f"DELETE FROM {tabla}").rowcount  # noqa: S608 - lista fija
        for clave in CLAVES_A_REINICIAR:
            repo.conexion.execute("DELETE FROM estado_sync WHERE clave = ?", (clave,))
        repo.guardar_estado(CLAVE_FECHA_FIJADA, json.dumps({"fecha": fecha.isoformat(), "cuando": a_texto(ahora()),
                                                             "copia": copia.name}))
        repo.commit()
        guardar_config(replace(cargar_config(ruta_config), fecha_implementacion=fecha), ruta_config)
    finally:
        soltar_la_base(repo, quien)
    pedir_sincronizacion(repo, ahora())
    return ResultadoFecha(fecha, copia, borrados)


# ==================================================================== migrar y habilitar la escritura
def texto_del_plan(plan: PlanMigracion, config: ConfigSistema) -> str:
    """El plan de la migración como lo muestra la consola (migrar-libres), para verlo antes de confirmar."""
    from turnos.cli_google import _imprimir_plan  # noqa: PLC0415 - evita un import circular

    salida = io.StringIO()
    _imprimir_plan(plan, config, salida)
    return salida.getvalue().strip()


@dataclass
class Avance:
    """Cómo va el trabajo en segundo plano, para que la pantalla lo muestre."""

    estado: str = "nada"  # "nada", "corriendo", "listo" o "error"
    lineas: list[str] = field(default_factory=list)
    error: str | None = None


class TrabajoPase:
    """Corre la migración en un hilo aparte (puede tardar minutos) y deja el avance para mirar."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._avance = Avance()
        self._hilo: threading.Thread | None = None

    def avance(self) -> Avance:
        with self._lock:
            return Avance(self._avance.estado, list(self._avance.lineas), self._avance.error)

    def corriendo(self) -> bool:
        return self.avance().estado == "corriendo"

    def empezar(self, trabajo: Callable[[Callable[[str], None]], None]) -> bool:
        """Arranca ``trabajo(anotar)``. False si ya hay uno corriendo."""
        with self._lock:
            if self._avance.estado == "corriendo":
                return False
            self._avance = Avance("corriendo")
            self._hilo = threading.Thread(target=self._correr, args=(trabajo,), daemon=True, name="pase-al-local")
            self._hilo.start()
        return True

    def esperar(self, segundos: float = 30.0) -> None:  # para las pruebas
        hilo = self._hilo
        if hilo is not None:
            hilo.join(segundos)

    def _correr(self, trabajo: Callable[[Callable[[str], None]], None]) -> None:
        def anotar(texto: str) -> None:
            with self._lock:
                self._avance.lineas.append(texto)

        try:
            trabajo(anotar)
        except (PaseError, MigracionDetenida) as exc:
            with self._lock:
                self._avance.estado, self._avance.error = "error", str(exc)
        except Exception as exc:  # noqa: BLE001 - lo que sea, se muestra en la pantalla en vez de perderse
            with self._lock:
                self._avance.estado, self._avance.error = "error", f"{type(exc).__name__}: {exc}"
        else:
            with self._lock:
                self._avance.estado = "listo"


def migrar_y_habilitar_escritura(repo: Repositorio, ruta_config: Path, fabrica_cliente: Callable[[ConfigSistema], ClienteCalendar],
                                 ahora: Callable[[], datetime], anotar: Callable[[str], None], *,
                                 espera: float = ESPERA_PAUSA, dormir: Callable[[float], None] = reloj_de_pared.sleep,
                                 meses: int = MESES_POR_DEFECTO) -> None:
    """Paso 3: migra los LIBRE repetidos, crea los LIBRE sueltos y recién ahí saca el modo solo lectura.

    Si algo falla antes de terminar, ``config.json`` queda en solo lectura y se puede volver a correr (las copias
    tienen un ID fijo: no se duplica nada).
    """
    cfg = cargar_config(ruta_config)
    if not cfg.modo_solo_lectura:
        raise PaseError("El sistema ya escribe en el Calendar.")
    if empleadas_de_ejemplo(cfg.empleadas):
        raise PaseError("Primero cargá las empleadas reales en Nosotras.")
    if fecha_fijada(repo) is None:
        raise PaseError("Primero fijá la fecha de implementación (paso 2).")
    escritura = replace(cfg, modo_solo_lectura=False)
    cliente = fabrica_cliente(escritura)
    quien = tomar_la_base(repo, ahora, espera=espera, dormir=dormir)
    try:
        anotar("Buscando los LIBRE repetidos en el Calendar…")
        plan = planificar(cliente, escritura, ahora(), meses)
        if plan.series:
            anotar(f"Migrando {len(plan.series)} series (copias de {len(plan.copias)} turnos ya agendados)…")
            resultado = migrar(cliente, escritura, plan, repo)
            anotar(f"{len(resultado.copias)} turnos copiados como eventos sueltos, {resultado.series_cortadas} series "
                   f"cortadas y {resultado.series_borradas} borradas.")
        elif plan.sin_empleada:
            anotar("No se migró nada: hay series LIBRE sin el color de ninguna empleada (no se tocan).")
        else:
            anotar("No hay LIBRE repetidos para migrar.")
        anotar("Creando los LIBRE sueltos…")
        creados = 0
        avisos: list[str] = []
        for _ in range(MAX_PASADAS_LIBRE):
            tomar_turno(repo, quien, ahora())
            pasada = Sincronizador(repo, cliente, escritura).sincronizar(ahora())
            creados += pasada.libres_creados
            avisos = list(pasada.avisos)
            if not pasada.quedan_escrituras:
                break
            anotar(f"{creados} LIBRE creados, sigue…")
        anotar(f"LIBRE sueltos creados: {creados}.")
        for aviso in dict.fromkeys(avisos):
            anotar(f"Aviso: {aviso}")
        try:  # recién ahora: si algo falló antes, sigue en solo lectura
            actual = cargar_config(ruta_config)
        except ConfigError as exc:
            raise PaseError(f"No se pudo leer config.json para habilitar la escritura: {exc}") from exc
        guardar_config(replace(actual, modo_solo_lectura=False), ruta_config)
        repo.conexion.execute("DELETE FROM estado_sync WHERE clave = ?", (CLAVE_SOLO_LECTURA_DESDE,))
        repo.guardar_estado(CLAVE_MIGRADO, a_texto(ahora()))
        repo.commit()
        anotar("Listo: el sistema ya escribe en el Calendar.")
    finally:
        soltar_la_base(repo, quien)
        pedir_sincronizacion(repo, ahora())
