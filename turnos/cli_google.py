"""Comandos de consola para conectar y probar Google Calendar (Etapa 2).

Desde la carpeta del proyecto, con el entorno virtual activado:

    python -m turnos.cli_google login          # abre el navegador para iniciar sesión
    python -m turnos.cli_google calendarios    # calendarios de la cuenta y sus IDs
    python -m turnos.cli_google colores        # colores de Google, de las empleadas y de los eventos
    python -m turnos.cli_google asignar-color EMPLEADA COLOR   # le asigna un color a una empleada
    python -m turnos.cli_google eventos        # próximos eventos y cómo los interpreta el sistema
    python -m turnos.cli_google prueba         # crea, edita y borra eventos de prueba
    python -m turnos.cli_google logout         # cierra la sesión

Todos aceptan ``--config RUTA`` (por defecto ``config.json``).
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import TextIO

from turnos.calendario_google import (
    ClienteCalendar,
    ColorGoogle,
    EtiquetaColor,
    EventoCambiadoError,
    EventoCalendar,
    EventoNoEncontradoError,
    colores_fuera_de_paleta,
    es_etiqueta,
    resolver_color,
)
from turnos.config import ConfigError, cargar_config, empleadas_de_ejemplo, guardar_config
from turnos.base_datos import RUTA_POR_DEFECTO, conectar
from turnos.migracion import MESES_POR_DEFECTO, MigracionDetenida, PlanMigracion, migrar, planificar
from turnos.proceso_sync import nuevo_id_de_proceso, soltar_turno, tomar_turno
from turnos.repositorio import Repositorio
from turnos.sincronizacion import Sincronizador, describir
from turnos.modelos import ConfigSistema, MotivoVerificacion
from turnos.sesion_google import (
    ErrorGoogle,
    RutasCredenciales,
    SesionRequeridaError,
    cerrar_sesion,
    iniciar_sesion,
    rutas_credenciales,
)
from turnos.titulos import TipoEventoCalendar, interpretar_evento_calendar, normalizar_texto_busqueda

FabricaCliente = Callable[[ConfigSistema, Path], ClienteCalendar]
Muestra = Callable[[str], str]

DIAS_CORTOS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")
ROLES = {
    "owner": "dueña (puede editar)",
    "writer": "puede editar",
    "reader": "solo ver",
    "freeBusyReader": "solo ver libre/ocupado",
}
TITULO_PRUEBA = "PRUEBA sistema de turnos (se borra sola)"
RESPUESTAS_SI = {"s", "si", "sí", "y", "yes"}
LARGO_ETIQUETA_CORTA = 8


class _PruebaFallida(Exception):
    """Un paso del comando 'prueba' no dio el resultado esperado."""


def _fabrica_real(config: ConfigSistema, base: Path) -> ClienteCalendar:
    return ClienteCalendar.desde_config(config, base)


# --- Colores ------------------------------------------------------------------------------


def _crear_muestra(out: TextIO) -> Muestra:
    """Cuadradito del color en la terminal, si la terminal lo soporta (Windows Terminal, VS Code...)."""
    es_terminal = hasattr(out, "isatty") and out.isatty()
    soporta = os.name != "nt" or "WT_SESSION" in os.environ or os.environ.get("TERM_PROGRAM") == "vscode"
    usar = es_terminal and soporta

    def muestra(hexa: str) -> str:
        valor = hexa.strip().lstrip("#")
        if not usar or len(valor) != 6:
            return ""
        try:
            r, g, b = (int(valor[i : i + 2], 16) for i in (0, 2, 4))
        except ValueError:
            return ""
        return f"\x1b[38;2;{r};{g};{b}m██\x1b[0m "

    return muestra


def _sin_muestra(_hexa: str) -> str:
    return ""


def _texto_color(color: str | None) -> str:
    if not color:
        return "sin color"
    if es_etiqueta(color):
        return f"etiqueta {color[:LARGO_ETIQUETA_CORTA]}"
    return f"color {color}"


def _describir_color(
    color: str | None,
    paleta: Mapping[str, ColorGoogle],
    etiquetas: Mapping[str, EtiquetaColor],
    muestra: Muestra = _sin_muestra,
) -> str:
    texto = _texto_color(color)
    if color and color in etiquetas:
        etiqueta = etiquetas[color]
        nombre = f", {etiqueta.nombre}" if etiqueta.nombre else ""
        return f"{muestra(etiqueta.fondo)}{texto} ({etiqueta.fondo}{nombre})"
    if color and color in paleta:
        return f"{muestra(paleta[color].fondo)}{texto} ({paleta[color].fondo}, paleta clásica)"
    return texto


# --- Comandos -----------------------------------------------------------------------------


def _comando_login(rutas: RutasCredenciales, out: TextIO) -> int:
    if rutas.client_secret.exists():
        print("Se abre el navegador para iniciar sesión con Google.", file=out)
        print("Elegí la cuenta del calendario y aceptá todos los permisos: también el de mandar mails (con ese "
              "el sistema te avisa los cambios de Avanzados) y el de los archivos de Drive que crea el sistema "
              "(la hoja de clientas; no ve ningún otro).", file=out)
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


def _comando_colores(cliente: ClienteCalendar, config: ConfigSistema, todos: bool, out: TextIO) -> int:
    muestra = _crear_muestra(out)
    paleta = cliente.obtener_paleta_colores()
    lista_etiquetas = cliente.obtener_etiquetas_color() if config.calendario_id else []
    etiquetas = {etiqueta.id: etiqueta for etiqueta in lista_etiquetas}

    print(f"Paleta clásica de Google (colors.get): {len(paleta)} colores", file=out)
    if config.calendario_id:
        print(f"Etiquetas de color del calendario (sistema nuevo de Google): {len(etiquetas)}", file=out)
    if todos:
        for color in paleta.values():
            print(f"  {muestra(color.fondo)}color {color.id:<3} {color.fondo}", file=out)
        for etiqueta in lista_etiquetas:
            nombre = f"  {etiqueta.nombre}" if etiqueta.nombre else ""
            print(f"  {muestra(etiqueta.fondo)}etiqueta {etiqueta.id}  {etiqueta.fondo}{nombre}", file=out)

    print("\nColores de las empleadas en config.json:", file=out)
    fuera = {emp.id for emp in colores_fuera_de_paleta(config.empleadas, paleta, lista_etiquetas)}
    for emp in config.empleadas:
        estado = "  -> NO EXISTE en este calendario" if emp.id in fuera else ""
        print(f"  {emp.nombre}: {_describir_color(emp.color_id, paleta, etiquetas, muestra)}{estado}", file=out)

    if not config.calendario_id:
        print(
            "\nCompletá 'calendario_id' en config.json para revisar las etiquetas y los eventos del calendario.",
            file=out,
        )
        return 0

    ahora = datetime.now(config.zona_horaria)
    semanas = config.semanas_libre_adelante
    eventos = cliente.listar_eventos(ahora, ahora + timedelta(weeks=semanas))
    print(f"\nColores usados en los próximos eventos ({semanas} semanas, {len(eventos)} eventos):", file=out)
    grupos: dict[str | None, list[EventoCalendar]] = {}
    for evento in eventos:
        grupos.setdefault(evento.color, []).append(evento)
    duenas = {emp.color_id: emp.nombre for emp in config.empleadas}
    sin_duena = 0
    for color, del_color in sorted(grupos.items(), key=lambda par: (-len(par[1]), par[0] or "")):
        ejemplo = del_color[0]
        cuando = f"{DIAS_CORTOS[ejemplo.inicio.weekday()]} {ejemplo.inicio:%d/%m %H:%M}"
        if color is None:
            duena = ""
        elif color in duenas:
            duena = f"  -> {duenas[color]}"
        else:
            duena = "  -> sin empleada asignada"
            sin_duena += 1
        print(
            f"  {_describir_color(color, paleta, etiquetas, muestra)}: {len(del_color)} eventos, "
            f"ej. '{ejemplo.titulo or '(sin título)'}' {cuando}{duena}",
            file=out,
        )

    if sin_duena:
        print(
            "\nPara asignarle a cada empleada su color, usá el comienzo de la etiqueta que aparece arriba:\n"
            "  python -m turnos.cli_google asignar-color NOMBRE COLOR\n"
            "  (por ejemplo: python -m turnos.cli_google asignar-color EmpleadaUno 6e39f010)",
            file=out,
        )
    if fuera:
        print(
            "\nATENCIÓN: hay empleadas con un color que no existe en este calendario. "
            "Corregilo con 'asignar-color'.",
            file=out,
        )
    return 0


def _comando_asignar_color(
    cliente: ClienteCalendar,
    config: ConfigSistema,
    ruta_config: Path,
    nombre: str,
    color: str,
    out: TextIO,
) -> int:
    clave = normalizar_texto_busqueda(nombre)
    empleada = next((e for e in config.empleadas if normalizar_texto_busqueda(e.nombre) == clave), None)
    if empleada is None:
        nombres = ", ".join(e.nombre for e in config.empleadas)
        print(f"ERROR: no hay ninguna empleada '{nombre}' en config.json. Las empleadas son: {nombres}.", file=sys.stderr)
        return 1

    paleta = cliente.obtener_paleta_colores()
    lista_etiquetas = cliente.obtener_etiquetas_color() if config.calendario_id else []
    try:
        color_final = resolver_color(color, paleta, lista_etiquetas)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    otra = next((e for e in config.empleadas if e.color_id == color_final and e.id != empleada.id), None)
    if otra is not None:
        print(
            f"ERROR: ese color ya lo tiene {otra.nombre}. Cada empleada tiene que tener un color distinto.",
            file=sys.stderr,
        )
        return 1

    empleadas = tuple(replace(e, color_id=color_final) if e.id == empleada.id else e for e in config.empleadas)
    guardar_config(replace(config, empleadas=empleadas), ruta_config)
    etiquetas = {etiqueta.id: etiqueta for etiqueta in lista_etiquetas}
    descripcion = _describir_color(color_final, paleta, etiquetas, _crear_muestra(out))
    print(f"Listo: {empleada.nombre} ahora tiene {descripcion}.", file=out)
    return 0


def _describir_interpretacion(evento: EventoCalendar, config: ConfigSistema) -> str:
    resultado = interpretar_evento_calendar(evento.titulo, evento.color, config.empleadas, clientas=())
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
        color_esperado = _texto_color(resultado.color_id_esperado)
        partes.append(f"se normalizaría a '{resultado.titulo_normalizado}' ({color_esperado})")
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
        extras = [_texto_color(evento.color)]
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
        etiquetas = cliente.obtener_etiquetas_color()
        _paso_ok(out, "Leer los colores", f"{len(paleta)} de la paleta clásica y {len(etiquetas)} etiquetas")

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
        _paso_ok(out, "Editar título y color clásico", f"color {editado.color_id}")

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

        if etiquetas:
            ids_etiquetas = {e.id for e in etiquetas}
            etiqueta = next(
                (emp.color_id for emp in config.empleadas if emp.color_id in ids_etiquetas), etiquetas[0].id
            )
            con_etiqueta = cliente.actualizar_evento(evento.id, color_id=etiqueta)
            if con_etiqueta.etiqueta_id != etiqueta:
                raise _PruebaFallida("Google no guardó la etiqueta de color en el evento.")
            _paso_ok(out, "Poner color con etiqueta", _texto_color(etiqueta))

            solo_titulo = cliente.actualizar_evento(evento.id, titulo="PRUEBA con etiqueta (se borra sola)")
            if solo_titulo.etiqueta_id != etiqueta:
                raise _PruebaFallida(
                    "Al cambiar solo el título, Google le quitó la etiqueta de color al evento."
                )
            _paso_ok(out, "Cambiar el título sin perder la etiqueta")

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


_DIAS_LARGOS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def _imprimir_plan(plan: PlanMigracion, config: ConfigSistema, out: TextIO) -> None:
    corte = plan.corte
    print("Migración de LIBRE repetidos a LIBRE sueltos (RF8)", file=out)
    print(f"Corte: desde el {_DIAS_LARGOS[corte.weekday()]} {corte:%d/%m/%Y %H:%M} en adelante. "
          "Nada de antes se toca.", file=out)
    if plan.series:
        print(f"\nSeries LIBRE que se cortan ({len(plan.series)}):", file=out)
        for s in plan.series:
            ev = s.serie.evento
            de_quien = f"{s.empleada.nombre} (por el color de sus repeticiones)" if s.por_las_repeticiones \
                else s.empleada.nombre
            print(f"  - {de_quien}: «{ev.titulo}» {_DIAS_LARGOS[ev.inicio.weekday()]} {ev.inicio:%H:%M}–{ev.fin:%H:%M} · "
                  f"{len(s.libres)} LIBRE futuros · {len(s.sobreescritas)} ya ocupados", file=out)
    turnos = [o for s in plan.series for o in s.sobreescritas]
    if turnos:
        print(f"\nTurnos sobre esas series que pasan a ser eventos sueltos ({len(turnos)}), "
              "con el mismo título, color y horario:", file=out)
        for o in turnos:
            print(f"  - {describir(o.titulo, o.inicio, o.fin)}", file=out)
    extras = [(s, o) for s in plan.series for o in s.fuera_de_horario]
    if extras:
        print(f"\nLIBRE fuera del horario de la empleada que pasan a ser eventos sueltos ({len(extras)}): "
              "no se borran y quedan en Verificación para confirmar si está libre.", file=out)
        for s, o in extras:
            print(f"  - {s.empleada.nombre}: {describir(o.titulo, o.inicio, o.fin)}", file=out)
    for s in plan.series:
        if s.fuera_de_horario_lejos:
            ev = s.serie.evento
            print(f"\nOjo: «{ev.titulo}» de {s.empleada.nombre} los {_DIAS_LARGOS[ev.inicio.weekday()]} cae fuera de su "
                  f"horario y se repite más allá de las próximas {config.semanas_libre_adelante} semanas. Si trabaja "
                  "ese día todas las semanas, agregalo a su horario en Nosotras.", file=out)
    if plan.sin_empleada:
        print(f"\nSeries LIBRE sin color de ninguna empleada ({len(plan.sin_empleada)}): no se tocan. "
              "Si son de una empleada, poneles su color en el Calendar (a todos los eventos de la serie) o asigná "
              "ese color a la empleada con asignar-color, y volvé a correr esto. Si no hacen falta, borralas en el "
              "Calendar: mientras tanto el sistema no las toca, pero tampoco lo frenan.", file=out)
        for s in plan.sin_empleada:
            ev = s.serie.evento
            print(f"  - «{ev.titulo}» {_DIAS_LARGOS[ev.inicio.weekday()]} {ev.inicio:%H:%M}–{ev.fin:%H:%M}", file=out)
    if plan.series:
        print(f"\nDespués se crean los LIBRE sueltos de las próximas {config.semanas_libre_adelante} semanas "
              "(la sincronización los mantiene de ahí en más).", file=out)


def _comando_migrar_libres(
    cliente: ClienteCalendar,
    config: ConfigSistema,
    ruta_config: Path,
    sin_confirmar: bool,
    meses: int,
    confirmar: Callable[[str], str],
    out: TextIO,
) -> int:
    if config.modo_solo_lectura:
        print("config.json tiene modo_solo_lectura: true, así que no se puede migrar (hay que escribir en el "
              "Calendar). Cambialo a false para migrar.", file=sys.stderr)
        return 1
    de_ejemplo = empleadas_de_ejemplo(config.empleadas)
    if de_ejemplo:
        print(f"Las empleadas siguen con los nombres de ejemplo ({', '.join(de_ejemplo)}). Antes de migrar, "
              "cargá las empleadas reales (nombre, color y horarios) en la pestaña Nosotras: "
              "python -m turnos.web --sin-sincronizar", file=sys.stderr)
        return 1
    conexion = conectar(ruta_config.resolve().parent / RUTA_POR_DEFECTO)
    repo = Repositorio(conexion, config.zona_horaria)
    quien = nuevo_id_de_proceso()
    try:
        if not tomar_turno(repo, quien, datetime.now(config.zona_horaria)):
            print("ERROR: la sincronización está andando (la pantalla del sistema o py -m turnos.sincronizar). "
                  "Cerrala con Ctrl+C y volvé a correr la migración. Si la acabás de cerrar, esperá un minuto "
                  "y probá de nuevo.", file=sys.stderr)
            return 1
        plan = planificar(cliente, config, datetime.now(config.zona_horaria), meses)
        _imprimir_plan(plan, config, out)
        if not plan.series:
            if plan.sin_empleada:
                print("\nNo se migró nada: primero hay que ponerles el color de una empleada a esas series.", file=out)
            else:
                print("\nNo hay LIBRE repetidos para migrar.", file=out)
            return 0
        if not sin_confirmar:
            respuesta = confirmar("\n¿Hacer la migración? (s/n): ")
            if respuesta.strip().lower() not in RESPUESTAS_SI:
                print("Cancelado: no se cambió nada.", file=out)
                return 1
        resultado = migrar(cliente, config, plan, repo)
        print(f"\nListo: {len(resultado.copias)} turnos copiados como eventos sueltos, "
              f"{resultado.series_cortadas} series cortadas y {resultado.series_borradas} borradas.", file=out)
        if resultado.ocurrencias_limpiadas:
            print(f"Se borraron {resultado.ocurrencias_limpiadas} ocurrencias que habían quedado colgadas.", file=out)
        print("Creando los LIBRE sueltos...", file=out)
        creados = 0
        for _ in range(30):
            tomar_turno(repo, quien, datetime.now(config.zona_horaria))
            pasada = Sincronizador(repo, cliente, config).sincronizar()
            creados += pasada.libres_creados
            if not pasada.quedan_escrituras:
                break
            print(f"  {creados} LIBRE creados, sigue...", file=out, flush=True)
        print(f"LIBRE sueltos creados: {creados}. Ya podés abrir el sistema: la sincronización sigue desde acá.",
              file=out)
        for aviso in pasada.avisos:  # por ejemplo, series sin el color de ninguna empleada que quedaron
            print(f"AVISO: {aviso}", file=out)
        print("Siguiente paso: en el sistema, Clientas → Importar del Calendar, para agregar las clientas de los "
              "turnos del último mes y de los ya agendados.", file=out)
        return 0
    except MigracionDetenida as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        soltar_turno(repo, quien)
        conexion.close()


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
    colores = sub.add_parser(
        "colores", parents=[comun], help="Ver los colores de Google, de las empleadas y de los próximos eventos."
    )
    colores.add_argument("--todos", action="store_true", help="Listar todos los colores y etiquetas disponibles.")
    asignar = sub.add_parser("asignar-color", parents=[comun], help="Asignarle un color de Google a una empleada.")
    asignar.add_argument("empleada", help="Nombre de la empleada, como figura en config.json.")
    asignar.add_argument(
        "color",
        help="Comienzo del ID de la etiqueta (ej. 6e39f010), color en hexadecimal entre comillas "
        "(ej. '#7986cb') o colorId clásico (1 a 11).",
    )
    eventos = sub.add_parser("eventos", parents=[comun], help="Ver los próximos eventos interpretados.")
    eventos.add_argument("--dias", type=int, default=7, help="Cuántos días mirar (por defecto 7).")
    prueba = sub.add_parser("prueba", parents=[comun], help="Crear, editar y borrar eventos de prueba.")
    prueba.add_argument("--si", action="store_true", help="No pedir confirmación.")
    migrar_ = sub.add_parser("migrar-libres", parents=[comun],
                             help="Pasar los LIBRE repetidos (series) a LIBRE sueltos, una sola vez (RF8).")
    migrar_.add_argument("--si", action="store_true", help="No pedir confirmación.")
    migrar_.add_argument("--meses", type=int, default=MESES_POR_DEFECTO,
                         help=f"Hasta cuántos meses buscar turnos sobre las series (por defecto {MESES_POR_DEFECTO}).")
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
            return _comando_colores(cliente, config, args.todos, out)
        if args.comando == "asignar-color":
            return _comando_asignar_color(cliente, config, ruta_config, args.empleada, args.color, out)
        if args.comando == "eventos":
            return _comando_eventos(cliente, config, args.dias, out)
        if args.comando == "migrar-libres":
            return _comando_migrar_libres(cliente, config, ruta_config, args.si, args.meses, confirmar, out)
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
