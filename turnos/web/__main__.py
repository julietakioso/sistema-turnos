"""Arranca la pantalla web en esta PC: ``python -m turnos.web`` y abrir http://127.0.0.1:5000."""

from __future__ import annotations

import argparse
import sys
import threading
from collections.abc import Sequence
from pathlib import Path

from turnos.base_datos import RUTA_POR_DEFECTO
from turnos.config import ConfigError, cargar_config
from turnos.proceso_sync import ProcesoSync, fabrica_desde_config
from turnos.web import crear_app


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
    args = parser.parse_args(argv)

    ruta_config = Path(args.config)
    if not ruta_config.exists():
        print(
            f"ERROR: no se encontró {ruta_config}. Copiá config.example.json a config.json y completalo.",
            file=sys.stderr,
        )
        return 1
    try:
        config = cargar_config(ruta_config)
        ruta_base = Path(args.base_datos) if args.base_datos else ruta_config.resolve().parent / RUTA_POR_DEFECTO
        app = crear_app(config, ruta_base)
    except (ConfigError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    proceso = None
    if not args.sin_sincronizar:
        # La sincronización corre en segundo plano mientras la pantalla está abierta (RNF4).
        proceso = ProcesoSync(ruta_base, config, fabrica_desde_config(config, ruta_config.resolve().parent),
                              avisar=lambda texto: print(f"Sincronización: {texto}", file=sys.stderr))
        threading.Thread(target=proceso.correr, name="sincronizacion", daemon=True).start()
        print(f"Sincronizando con Google Calendar cada {config.intervalo_sync_segundos} s.")
    print(f"Sistema de turnos: abrí http://127.0.0.1:{args.puerto} en el navegador. Para cerrarlo, Ctrl+C.")
    try:
        app.run(host="127.0.0.1", port=args.puerto, debug=False)
    finally:
        if proceso is not None:
            proceso.detener.set()
            proceso.despertar.set()
    return 0


if __name__ == "__main__":
    sys.exit(main())
