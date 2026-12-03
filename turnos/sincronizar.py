"""Sincronización con Google Calendar desde la consola (Etapa 3).

    python -m turnos.sincronizar --simular   # una pasada sin escribir nada: muestra qué haría
    python -m turnos.sincronizar --una-vez   # una pasada de verdad
    python -m turnos.sincronizar             # queda andando, una pasada cada intervalo_sync_segundos

La pantalla web (``python -m turnos.web``) ya corre la sincronización sola; este comando sirve
para probarla y para verla en detalle.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import TextIO

from turnos.base_datos import RUTA_POR_DEFECTO
from turnos.calendario_google import ClienteCalendar
from turnos.config import ConfigError, ConfigSistema, cargar_config
from turnos.proceso_sync import ProcesoSync, fabrica_desde_config
from turnos.sincronizacion import MAX_DETALLES, ResultadoSync

FabricaCliente = Callable[[ConfigSistema, Path], Callable[[], ClienteCalendar]]


def resumen(r: ResultadoSync, simular: bool, con_pendientes: bool = True) -> list[str]:
    """Texto para la consola con lo que encontró y lo que hizo (o haría).

    Con ``con_pendientes=False`` deja afuera lo que no se escribió y los avisos (en el modo
    continuo se muestran aparte y solo cuando cambian, para no repetirlos cada 15 segundos).
    """
    lineas = [f"Eventos leídos: {r.eventos_leidos}"]
    conteos = [
        ("Turnos nuevos", r.turnos_nuevos), ("LIBRE ocupados", r.libres_ocupados),
        ("Turnos modificados", r.turnos_modificados), ("Turnos cancelados", r.turnos_cancelados),
        ("Bloqueos nuevos", r.bloqueos_nuevos), ("Para verificar", r.verificaciones_nuevas),
        ("LIBRE creados", r.libres_creados), ("LIBRE borrados", r.libres_borrados),
        ("LIBRE corregidos", r.libres_corregidos), ("Títulos normalizados", r.titulos_normalizados),
        ("Turnos vinculados a su clienta", r.clientas_vinculadas),
        ("Notificaciones quitadas", r.avisos_quitados),
    ]
    lineas += [f"{nombre}: {n}" for nombre, n in conteos if n]

    def bloque(titulo: str, items: list[str]) -> None:
        if not items:
            return
        lineas.append("")
        lineas.append(f"{titulo} ({len(items)}):")
        lineas.extend(f"  - {item}" for item in items[:MAX_DETALLES])
        if len(items) > MAX_DETALLES:
            lineas.append(f"  ... y {len(items) - MAX_DETALLES} más")

    bloque("Lo que encontró", r.acciones)
    bloque("Pasa al panel de verificación", r.para_verificar)
    if con_pendientes:
        for tipo, items in r.sin_escribir.items():
            bloque(f"{tipo}{' (haría)' if simular else ' (sin escribir)'}", items)
        for aviso in r.avisos:
            lineas.append("")
            lineas.append(f"AVISO: {aviso}")
    if r.quedan_escrituras:
        lineas.append("")
        lineas.append("Quedan cambios para escribir: siguen en la pasada siguiente.")
    if simular:
        lineas.append("")
        lineas.append("Fue una simulación: no se escribió nada en el Calendar ni en la base.")
    return lineas


def main(argv: Sequence[str] | None = None, *, fabrica: FabricaCliente | None = None,
         salida: TextIO | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m turnos.sincronizar",
                                     description="Sincronización con Google Calendar (Etapa 3).")
    parser.add_argument("--config", default="config.json", help="Archivo de configuración (por defecto: config.json).")
    parser.add_argument("--base-datos", default=None,
                        help=f"Archivo de la base (por defecto: {RUTA_POR_DEFECTO} junto a config.json).")
    modo = parser.add_mutually_exclusive_group()
    modo.add_argument("--simular", action="store_true", help="Una pasada sin escribir nada: muestra qué haría.")
    modo.add_argument("--una-vez", action="store_true", help="Una sola pasada.")
    args = parser.parse_args(argv)
    out = salida or sys.stdout

    ruta_config = Path(args.config)
    if not ruta_config.exists():
        print(f"ERROR: no se encontró {ruta_config}. Copiá config.example.json a config.json y completalo.",
              file=sys.stderr)
        return 1
    try:
        config = cargar_config(ruta_config)
    except ConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    base = ruta_config.resolve().parent
    ruta_base = Path(args.base_datos) if args.base_datos else base / RUTA_POR_DEFECTO
    continuo = not (args.simular or args.una_vez)
    fallas: list[str] = []

    anterior: dict[str, object] = {"primera": True, "pendientes": {}, "avisos": ()}

    def informar(r: ResultadoSync) -> None:
        hora = datetime.now(config.zona_horaria).strftime("%H:%M:%S")
        if continuo:
            # Solo lo nuevo: la primera pasada, cambios reales y avisos o pendientes que cambiaron.
            lineas: list[str] = []
            if anterior["primera"] or r.acciones or r.para_verificar or r.escrituras:
                lineas += resumen(r, simular=False, con_pendientes=False)
            pendientes = {tipo: len(items) for tipo, items in r.sin_escribir.items()}
            if pendientes and pendientes != anterior["pendientes"]:
                lineas.append("Sin escribir en el Calendar: "
                              + ", ".join(f"{tipo.lower()} ({n})" for tipo, n in pendientes.items()))
            if tuple(r.avisos) != anterior["avisos"]:
                lineas += [f"AVISO: {aviso}" for aviso in r.avisos]
            anterior.update(primera=False, pendientes=pendientes, avisos=tuple(r.avisos))
            if lineas:
                print(f"[{hora}]", file=out)
                for linea in lineas:
                    print(f"  {linea}" if linea else "", file=out)
            return
        for linea in resumen(r, simular=args.simular):
            print(linea, file=out)

    def avisar(texto: str) -> None:
        fallas.append(texto)
        print(f"[{datetime.now(config.zona_horaria):%H:%M:%S}] {texto}", file=sys.stderr)

    crear_cliente = fabrica(config, base) if fabrica else fabrica_desde_config(config, base, ruta_config)
    proceso = ProcesoSync(ruta_base, config, crear_cliente, simular=args.simular, informar=informar,
                          avisar=avisar, ruta_config=ruta_config)
    if config.modo_solo_lectura and not args.simular:
        print("modo_solo_lectura está activado en config.json: lee y registra, pero no escribe en el Calendar.",
              file=out)
    if continuo:
        print(f"Sincronizando cada {config.intervalo_sync_segundos} s. Para cortar: Ctrl+C.", file=out)
    try:
        codigo = proceso.correr(una_vez=not continuo)
    except KeyboardInterrupt:
        print("\nSincronización detenida.", file=out)
        return 0
    if codigo:
        return codigo
    return 1 if (fallas and not continuo) else 0


if __name__ == "__main__":
    sys.exit(main())
