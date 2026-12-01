"""Comandos de consola para conectar y probar Google Calendar (Etapa 2).

Desde la carpeta del proyecto, con el entorno virtual activado:

    python -m turnos.cli_google login         # abre el navegador para iniciar sesión
    python -m turnos.cli_google calendarios   # calendarios de la cuenta y sus IDs
    python -m turnos.cli_google colores       # paleta de Google y colores de las empleadas
    python -m turnos.cli_google eventos       # próximos eventos y cómo los interpreta el sistema
    python -m turnos.cli_google prueba        # crea, edita y borra eventos de prueba
    python -m turnos.cli_google logout        # cierra la sesión

Todos aceptan ``--config RUTA`` (por defecto ``config.json``).
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import TextIO

from turnos.calendario_google import (
    ClienteCalendar,
    EventoCambiadoError,
    EventoCalendar,
    EventoNoEncontradoError,
    colores_fuera_de_paleta,
)
from turnos.config import ConfigError, cargar_config
from turnos.modelos import ConfigSistema, MotivoVerificacion
from turnos.sesion_google import (
    ErrorGoogle,
    RutasCredenciales,
    SesionRequeridaError,
    cerrar_sesion,
    iniciar_sesion,
    rutas_credenciales,
)
from turnos.titulos import TipoEventoCalendar, interpretar_evento_calendar

FabricaCliente = Callable[[ConfigSistema, Path], ClienteCalendar]

DIAS_CORTOS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")
ROLES = {
    "owner": "dueña (puede editar)",
    "writer": "puede editar",
    "reader": "solo ver",
    "freeBusyReader": "solo ver libre/ocupado",
}
TITULO_PRUEBA = "PRUEBA sistema de turnos (se borra sola)"
RESPUESTAS_SI = {"s", "si", "sí", "y", "yes"}


class _PruebaFallida(Exception):
    """Un paso del comando 'prueba' no dio el resultado esperado."""


def _fabrica_real(config: ConfigSistema, base: Path) -> ClienteCalendar:
    return ClienteCalendar.desde_config(config, base)


def _comando_login(rutas: RutasCredenciales, out: TextIO) -> int:
    if rutas.client_secret.exists():
        print("Se abre el navegador para iniciar sesión con Google.", file=out)
        print("Elegí la cuenta del calendario y aceptá todos los permisos.", file=out)
        print(
            "Si aparece el aviso de app no verificada, tocá 'Avanzado' (o 'Configuración avanzada') "
            "y después 'Ir a ... (no seguro)': es tu propia app.",
            file=out,
        )
    iniciar_sesion(rutas)  # Si falta client_secret.json, explica cómo conseguirlo.
    print(f"Listo: sesión iniciada. El token quedó en {rutas.token} (no se sube a GitHub).", file=out)
    print("Siguiente paso: python -m turnos.cli_google calendarios", file=out)
    return 0


def _comando_logout(rutas: RutasCredenciales, out: TextIO) -> int:
    resultado = cerrar_sesion(rutas)
    if not resultado.habia_sesion:
        print("No había ninguna sesión iniciada.", file=out)
        return 0
    print("Sesión cerrada: se borró el token local.", file=out)
    if not resultado.revocada_en_google:
        print(
            "No se pudo avisar a Google (¿sin internet?). Si querés, quitá el acceso de la app "
            "desde la configuración de seguridad de tu cuenta de Google.",
            file=out,
        )
    return 0


def _comando_calendarios(cliente: ClienteCalendar, config: ConfigSistema, out: TextIO) -> int:
    calendarios = cliente.listar_calendarios()
    print("Calendarios de la cuenta (copiá el ID del calendario en 'calendario_id' de config.json):", file=out)
    for cal in calendarios:
        marca = "*" if cal.id == config.calendario_id else " "
        principal = " (principal)" if cal.principal else ""
        rol = ROLES.get(cal.rol, cal.rol)
        print(f" {marca} {cal.nombre}{principal}", file=out)
        print(f"     ID: {cal.id}   permiso: {rol}", file=out)
    if config.calendario_id and not any(cal.id == config.calendario_id for cal in calendarios):
        print(
            f"Ojo: el calendario_id de config.json ('{config.calendario_id}') no está en esta cuenta.",
            file=out,
        )
    return 0


def _clave_color(evento: EventoCalendar) -> str:
    if evento.etiqueta_id:
        extra = f" (+ color {evento.color_id})" if evento.color_id else ""
        return f"etiqueta {evento.etiqueta_id}{extra}"
    if evento.color_id:
        return f"color {evento.color_id}"
    return "sin color"


def _comando_colores(cliente: ClienteCalendar, config: ConfigSistema, out: TextIO) -> int:
    paleta = cliente.obtener_paleta_colores()
    print(f"Paleta de colores de eventos de Google (colors.get): {len(paleta)} colores", file=out)
    for color in paleta.values():
        print(f"  {color.id:>3}  {color.fondo}", file=out)

    print("\nColores de las empleadas en config.json:", file=out)
    fuera = {emp.id for emp in colores_fuera_de_paleta(config.empleadas, paleta)}
    for emp in config.empleadas:
        estado = "NO EXISTE en la paleta de Google" if emp.id in fuera else f"OK ({paleta[emp.color_id].fondo})"
        print(f"  {emp.nombre}: color {emp.color_id} -> {estado}", file=out)

    if not config.calendario_id:
        print(
            "\nCompletá 'calendario_id' en config.json para revisar las etiquetas y los eventos del calendario.",
            file=out,
        )
        return 0

    etiquetas = cliente.obtener_etiquetas_color()
    print(f"\nEtiquetas de color del calendario (sistema nuevo de Google): {len(etiquetas)}", file=out)
    for etiqueta in etiquetas:
        nombre = f"  {etiqueta.nombre}" if etiqueta.nombre else ""
        print(f"  {etiqueta.id}  {etiqueta.fondo}{nombre}", file=out)

    ahora = datetime.now(config.zona_horaria)
    semanas = config.semanas_libre_adelante
    eventos = cliente.listar_eventos(ahora, ahora + timedelta(weeks=semanas))
    print(f"\nColores usados en los próximos eventos ({semanas} semanas, {len(eventos)} eventos):", file=out)
    conteo = Counter(_clave_color(ev) for ev in eventos)
    for clave, cantidad in sorted(conteo.items()):
        print(f"  {clave}: {cantidad}", file=out)

    con_etiqueta = sum(1 for ev in eventos if ev.etiqueta_id)
    if con_etiqueta:
        print(
            f"\nATENCIÓN: {con_etiqueta} eventos usan etiquetas de color (sistema nuevo de Google). "
            "El sistema todavía identifica a las empleadas por colorId: hay que adaptarlo antes "
            "de seguir con la Etapa 3.",
            file=out,
        )
    if fuera:
        print(
            "\nATENCIÓN: hay empleadas con un color que Google no tiene en la paleta. "
            "Corregí 'color_id' en config.json.",
            file=out,
        )
    return 0


def _describir_interpretacion(evento: EventoCalendar, config: ConfigSistema) -> str:
    resultado = interpretar_evento_calendar(evento.titulo, evento.color_id, config.empleadas, clientas=())
    empleada = resultado.empleada.nombre if resultado.empleada else None
    if resultado.tipo == TipoEventoCalendar.LIBRE:
        return f"LIBRE de {empleada}" if empleada else "LIBRE (sin empleada identificada)"
    if resultado.tipo == TipoEventoCalendar.BLOQUEO:
        return f"BLOQUEO de {empleada}" if empleada else "BLOQUEO de todo el local"

    partes = [f"TURNO de {empleada}" if empleada else "TURNO (sin empleada identificada)"]
    if resultado.nombre_clienta_detectado:
        partes.append(f"clienta: {resultado.nombre_clienta_detectado}")
    if resultado.servicio:
        partes.append(f"servicio: {resultado.servicio}")
    if resultado.requiere_normalizar_calendar and resultado.titulo_normalizado:
        partes.append(
            f"se normalizaría a '{resultado.titulo_normalizado}' (color {resultado.color_id_esperado})"
        )
    # Sin lista de clientas todavía, todos los nombres saldrían como desconocidos.
    motivos = [m.value for m in resultado.motivos_verificacion if m != MotivoVerificacion.NOMBRE_DESCONOCIDO]
    if motivos:
        partes.append(f"a verificar: {', '.join(motivos)}")
    return " | ".join(partes)


def _comando_eventos(cliente: ClienteCalendar, config: ConfigSistema, dias: int, out: TextIO) -> int:
    if dias < 1:
        print("ERROR: --dias tiene que ser 1 o más.", file=sys.stderr)
        return 1
    ahora = datetime.now(config.zona_horaria)
    eventos = cliente.listar_eventos(ahora, ahora + timedelta(days=dias))
    print(f"Eventos de los próximos {dias} días: {len(eventos)}", file=out)
    print("(Todavía no hay lista de clientas: los nombres nuevos no se marcan como 'a verificar'.)", file=out)
    dia_actual = None
    for evento in eventos:
        fecha = evento.inicio.date()
        if fecha != dia_actual:
            print(f"\n{DIAS_CORTOS[fecha.weekday()]} {fecha:%d/%m}", file=out)
            dia_actual = fecha
        horario = "todo el día" if evento.todo_el_dia else f"{evento.inicio:%H:%M}-{evento.fin:%H:%M}"
        extras = [_clave_color(evento)]
        if evento.es_de_serie:
            extras.append("serie")
        if evento.tipo_evento != "default":
            extras.append(evento.tipo_evento)
        print(f"  {horario:<11}  {evento.titulo or '(sin título)'}  [{', '.join(extras)}]", file=out)
        print(f"  {'':<11}  -> {_describir_interpretacion(evento, config)}", file=out)
    return 0


def _paso_ok(out: TextIO, paso: str, detalle: str = "") -> None:
    print(f"  OK  {paso}{f': {detalle}' if detalle else ''}", file=out)


def _comando_prueba(
    cliente: ClienteCalendar,
    config: ConfigSistema,
    sin_confirmar: bool,
    confirmar: Callable[[str], str],
    out: TextIO,
) -> int:
    if config.modo_solo_lectura:
        print(
            "config.json tiene modo_solo_lectura: true, así que el sistema no escribe en Google "
            "Calendar. Para esta prueba en el calendario de PRUEBA cambialo a false (en el local "
            "queda en true hasta la Etapa 7).",
            file=sys.stderr,
        )
        return 1
    if not config.calendario_id:
        print(
            "ERROR: falta 'calendario_id' en config.json. Podés ver los IDs con: "
            "python -m turnos.cli_google calendarios",
            file=sys.stderr,
        )
        return 1
    if not sin_confirmar:
        respuesta = confirmar(
            f"Se van a crear, editar y borrar eventos de prueba en el calendario "
            f"'{config.calendario_id}'. ¿Seguimos? (s/n): "
        )
        if respuesta.strip().lower() not in RESPUESTAS_SI:
            print("Cancelado: no se tocó el calendario.", file=out)
            return 1

    tz = config.zona_horaria
    manana = datetime.now(tz).date() + timedelta(days=1)
    inicio = datetime.combine(manana, time(6, 0), tzinfo=tz)
    fin = inicio + timedelta(minutes=30)
    creados: list[str] = []
    print(f"Probando el calendario {config.calendario_id}:", file=out)
    try:
        paleta = cliente.obtener_paleta_colores()
        _paso_ok(out, "Leer la paleta de colores", f"{len(paleta)} colores")

        evento = cliente.crear_evento(TITULO_PRUEBA, inicio, fin, descripcion="Prueba de la Etapa 2.")
        creados.append(evento.id)
        _paso_ok(out, "Crear evento", f"{evento.inicio:%d/%m %H:%M}-{evento.fin:%H:%M}")

        leido = cliente.obtener_evento(evento.id)
        if leido.inicio != inicio or leido.fin != fin or leido.titulo != TITULO_PRUEBA:
            raise _PruebaFallida(
                f"El evento leído no coincide con el creado (llegó {leido.inicio.isoformat()} - "
                f"{leido.fin.isoformat()}, '{leido.titulo}')."
            )
        _paso_ok(out, "Leerlo con la zona horaria correcta", leido.inicio.isoformat())

        color = next((emp.color_id for emp in config.empleadas if emp.color_id in paleta), None)
        color = color or next(iter(paleta), None)
        titulo_editado = "PRUEBA editada (se borra sola)"
        editado = cliente.actualizar_evento(
            evento.id, titulo=titulo_editado, color_id=color, etag_esperado=leido.etag
        )
        if editado.titulo != titulo_editado or (color is not None and editado.color_id != color):
            raise _PruebaFallida("La edición de título y color no quedó aplicada.")
        _paso_ok(out, "Editar título y color", f"color {editado.color_id}")

        try:
            cliente.actualizar_evento(
                evento.id, titulo="PRUEBA que NO tiene que aplicarse", etag_esperado=leido.etag
            )
        except EventoCambiadoError:
            _paso_ok(out, "No pisar cambios ajenos", "Google rechazó una edición con una versión vieja")
        else:
            raise _PruebaFallida(
                "Google aceptó una edición con una versión vieja del evento: la protección "
                "contra pisar cambios ajenos (etag) no está funcionando."
            )

        dia = cliente.crear_evento_dia_completo("PRUEBA día completo (se borra sola)", manana, manana)
        creados.append(dia.id)
        if not dia.todo_el_dia or dia.inicio.date() != manana or dia.fin.date() != manana + timedelta(days=1):
            raise _PruebaFallida("El evento de día completo no quedó en la fecha correcta.")
        _paso_ok(out, "Crear evento de día completo", f"{manana:%d/%m}")

        for evento_id in list(creados):
            cliente.borrar_evento(evento_id)
            creados.remove(evento_id)
        try:
            cliente.obtener_evento(evento.id)
        except EventoNoEncontradoError:
            _paso_ok(out, "Borrar los eventos de prueba")
        else:
            raise _PruebaFallida("El evento de prueba sigue existiendo después de borrarlo.")
    finally:
        for evento_id in creados:
            try:
                cliente.borrar_evento(evento_id)
            except ErrorGoogle:
                print(
                    f"No se pudo borrar el evento de prueba {evento_id}: borralo a mano desde Google Calendar.",
                    file=sys.stderr,
                )

    print("Todo OK: la conexión con Google Calendar funciona (leer, crear, editar y borrar).", file=out)
    return 0


def _crear_parser() -> argparse.ArgumentParser:
    comun = argparse.ArgumentParser(add_help=False)
    comun.add_argument(
        "--config", default="config.json", help="Archivo de configuración (por defecto: config.json)."
    )
    parser = argparse.ArgumentParser(
        prog="python -m turnos.cli_google",
        description="Conexión con Google Calendar del sistema de turnos (Etapa 2).",
    )
    sub = parser.add_subparsers(dest="comando", required=True, metavar="COMANDO")
    sub.add_parser("login", parents=[comun], help="Iniciar sesión con Google (abre el navegador).")
    sub.add_parser("logout", parents=[comun], help="Cerrar la sesión y borrar el token local.")
    sub.add_parser("calendarios", parents=[comun], help="Ver los calendarios de la cuenta y sus IDs.")
    sub.add_parser("colores", parents=[comun], help="Ver la paleta de Google y los colores de las empleadas.")
    eventos = sub.add_parser("eventos", parents=[comun], help="Ver los próximos eventos interpretados.")
    eventos.add_argument("--dias", type=int, default=7, help="Cuántos días mirar (por defecto 7).")
    prueba = sub.add_parser("prueba", parents=[comun], help="Crear, editar y borrar eventos de prueba.")
    prueba.add_argument("--si", action="store_true", help="No pedir confirmación.")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    fabrica_cliente: FabricaCliente = _fabrica_real,
    salida: TextIO | None = None,
    confirmar: Callable[[str], str] = input,
) -> int:
    args = _crear_parser().parse_args(argv)
    out = salida or sys.stdout
    ruta_config = Path(args.config)
    if not ruta_config.exists():
        print(
            f"ERROR: no se encontró {ruta_config}. Copiá config.example.json a config.json "
            "y completalo (los pasos están en el README).",
            file=sys.stderr,
        )
        return 1
    try:
        config = cargar_config(ruta_config)
        base = ruta_config.resolve().parent
        rutas = rutas_credenciales(config, base)
        if args.comando == "login":
            return _comando_login(rutas, out)
        if args.comando == "logout":
            return _comando_logout(rutas, out)

        cliente = fabrica_cliente(config, base)
        if args.comando == "calendarios":
            return _comando_calendarios(cliente, config, out)
        if args.comando == "colores":
            return _comando_colores(cliente, config, out)
        if args.comando == "eventos":
            return _comando_eventos(cliente, config, args.dias, out)
        return _comando_prueba(cliente, config, args.si, confirmar, out)
    except SesionRequeridaError as exc:
        print(f"ERROR: {exc}\nPara iniciar sesión: python -m turnos.cli_google login", file=sys.stderr)
        return 1
    except (ConfigError, ErrorGoogle, _PruebaFallida) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nCancelado.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
