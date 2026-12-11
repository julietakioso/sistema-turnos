"""Arranca la pantalla web en esta PC: ``python -m turnos.web`` y abrir http://127.0.0.1:5000.

Como programa (en su ventana, escondido y al prender la PC) lo arranca ``python -m turnos.escritorio``."""

from __future__ import annotations

import argparse
import logging
import os
import secrets
import socket
import sys
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

from werkzeug.serving import make_server

from turnos.base_datos import RUTA_POR_DEFECTO
from turnos.calendario_google import ClienteCalendar, crear_servicio
from turnos.config import ConfigError, cargar_config
from turnos.correo import fabrica_desde_config as fabrica_de_correo
from turnos.empleadas import OpcionColor, colores_de_google
from turnos.escritorio import ARCHIVO_SERVIDOR, InfoServidor, borrar_info, guardar_info, huella_del_codigo
from turnos.hoja import fabrica_desde_config as fabrica_de_hoja
from turnos.proceso_sync import ProcesoSync, fabrica_desde_config
from turnos.sesion_google import cargar_credenciales, rutas_credenciales
from turnos.sesion_web import LoginGoogle
from turnos.web import crear_app

ESPERA_AL_CERRAR = 20  # segundos que se espera a la sincronización al cerrar con Ctrl+C

ESPERA_COLORES_SEGUNDOS = 10


def lector_de_colores(ruta_config: Path) -> Callable[[], list[OpcionColor]]:
    """Lee los colores del calendario para Nosotras, sin reintentos: si no hay conexión, se usa la copia."""
    def leer() -> list[OpcionColor]:
        config = cargar_config(ruta_config)
        credenciales = cargar_credenciales(rutas_credenciales(config, ruta_config.resolve().parent).token)
        cliente = ClienteCalendar(crear_servicio(credenciales, ESPERA_COLORES_SEGUNDOS), config.calendario_id,
                                  config.zona_horaria, solo_lectura=True, reintentos=0)
        return colores_de_google(cliente)

    return leer


def ya_esta_abierto(puerto: int) -> bool:
    """True si algo ya atiende en ese puerto. En Windows dos servidores pueden quedar en el mismo puerto
    y responde el viejo: por eso se revisa antes de arrancar."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as prueba:
        prueba.settimeout(0.5)
        return prueba.connect_ex(("127.0.0.1", puerto)) == 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m turnos.web", description="Pantalla web del sistema de turnos (solo en esta PC)."
    )
    parser.add_argument("--config", default="config.json", help="Archivo de configuración (por defecto: config.json).")
    parser.add_argument(
        "--base-datos",
        default=None,
        help=f"Archivo de la base de datos (por defecto: {RUTA_POR_DEFECTO} junto a config.json).",
    )
    parser.add_argument("--puerto", type=int, default=5000, help="Puerto local (por defecto 5000).")
    parser.add_argument("--sin-sincronizar", action="store_true",
                        help="No sincronizar con Google Calendar mientras la pantalla está abierta.")
    parser.add_argument("--segundo-plano", action="store_true",
                        help="Lo usa el programa de escritorio: sin anotar cada página que se abre.")
    args = parser.parse_args(argv)
    if args.segundo_plano:
        logging.getLogger("werkzeug").setLevel(logging.WARNING)  # el log queda para lo que importa

    ruta_config = Path(args.config)
    if not ruta_config.exists():
        print(
            f"ERROR: no se encontró {ruta_config}. Copiá config.example.json a config.json y completalo.",
            file=sys.stderr,
        )
        return 1
    servidor = None
    token = secrets.token_urlsafe(32)

    def apagar() -> None:  # lo pide el programa de escritorio (con el token): sigue como un Ctrl+C
        if servidor is not None:
            servidor.shutdown()

    try:
        config = cargar_config(ruta_config)
        ruta_base = Path(args.base_datos) if args.base_datos else ruta_config.resolve().parent / RUTA_POR_DEFECTO
        base = ruta_config.resolve().parent
        version = huella_del_codigo()
        correo = fabrica_de_correo(config, base, ruta_config)  # los cambios de Avanzados van por mail
        hoja = fabrica_de_hoja(config, base, ruta_config)  # la lista de clientas en Google Sheets
        login = LoginGoogle(rutas_credenciales(config, base))  # iniciar o renovar la sesión desde la pantalla
        app = crear_app(config, ruta_base, ruta_config=ruta_config, leer_colores=lector_de_colores(ruta_config),
                        fabrica_cliente=fabrica_desde_config(config, base, ruta_config), fabrica_correo=correo,
                        fabrica_hoja=hoja, login_google=login,
                        fabrica_cliente_escritura=lambda cfg: ClienteCalendar.desde_config(cfg, base),
                        version=version, apagar=apagar, token_apagado=token)
    except (ConfigError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if ya_esta_abierto(args.puerto):
        print(
            f"ERROR: ya hay un sistema abierto en http://127.0.0.1:{args.puerto} (seguramente el programa "
            "AgenditaMia, o en otra ventana de PowerShell). Usá ese, o cerralo antes de abrir otro: Ctrl+C en su "
            "ventana, o py -m turnos.escritorio apagar si es el programa.",
            file=sys.stderr,
        )
        return 1

    proceso = None
    hilo = None
    if not args.sin_sincronizar:
        # La sincronización corre en segundo plano mientras la pantalla está abierta (RNF4).
        proceso = ProcesoSync(ruta_base, config, fabrica_desde_config(config, ruta_config.resolve().parent, ruta_config),
                              avisar=lambda texto: print(f"Sincronización: {texto}", file=sys.stderr),
                              ruta_config=ruta_config, fabrica_correo=correo)
        hilo = threading.Thread(target=proceso.correr, name="sincronizacion", daemon=True)
        hilo.start()
        print(f"Sincronizando con Google Calendar cada {config.intervalo_sync_segundos} s.")
    print(f"Sistema de turnos: abrí http://127.0.0.1:{args.puerto} en el navegador. Para cerrarlo, Ctrl+C.")
    info = Path(ruta_base).parent / ARCHIVO_SERVIDOR  # para que el programa de escritorio lo reconozca y lo reinicie
    try:
        servidor = make_server("127.0.0.1", args.puerto, app, threaded=True)
        guardar_info(info, InfoServidor(puerto=args.puerto, token=token, version=version, pid=os.getpid()))
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        borrar_info(info, token)
        if proceso is not None:
            proceso.detener.set()
            proceso.despertar.set()
        if hilo is not None:
            # Esperar a que la sincronización termine y suelte su turno: así, apenas se cierra la
            # pantalla, se puede correr la migración (si no, había que esperar un minuto).
            hilo.join(timeout=ESPERA_AL_CERRAR)
    return 0


if __name__ == "__main__":
    sys.exit(main())
