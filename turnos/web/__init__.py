"""Pantalla web local del sistema de turnos (Etapa 4): Agenda, Recordatorios, Clientas y Nosotras.

Corre solo en la PC (127.0.0.1) y pide la contraseña simple de ``config.json`` (RNF5).
Todos los formularios llevan un token propio para que otra página abierta en el navegador
no pueda mandar cambios en nombre de la usuaria.
"""

from __future__ import annotations

import colorsys
import hashlib
import hmac
import io
import mimetypes
import os
import re
import secrets
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timedelta
from itertools import zip_longest
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from flask import Flask, abort, flash, g, jsonify, redirect, render_template, request, send_file, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from turnos import resumen as res
from turnos.resumen_pdf import armar_pdf

from turnos.agendar import (
    DURACIONES,
    AvisosAlAgendar,
    NoSePuedeAgendar,
    _Google,
    agendar_turno,
    agendar_turnos_seguidos,
    armar_dia,
    cancelar_turno,
    cliente_de,
    dia_corto,
    franjas_del_dia,
    horario_en_palabras,
    opciones_de_horario,
    opciones_seguidas,
    texto_duracion,
)
from turnos.base_datos import conectar
from turnos.calendario_google import ClienteCalendar, nuevo_id_evento
from turnos.clientas import (
    MESES,
    ClientaNoEncontradaError,
    DatosClientaInvalidosError,
    guardar_clienta,
    homonimas,
    limpiar_nombre,
    listar_clientas,
    obtener_clienta,
    partes_del_cumple,
)
from turnos.cumples import (
    Cumple,
    RegaloInvalidoError,
    cumpleanios,
    cumples_de_hoy,
    desmarcar_saludo,
    leer_mensaje_cumple,
    leer_regalo,
    marcar_saludo,
)
from turnos.cumples import armar_mensaje as armar_mensaje_cumple
from turnos.correo import (
    Enviador,
    cambios_del_horario_local,
    cuerpo_del_mail,
    encolar,
    mail_del_calendario,
    mandar_pendientes,
    sin_mandar,
)
from turnos.correo import obtener as obtener_correo
from turnos.config import (
    SEMANAS_DE_LIBRE,
    ConfigError,
    cargar_config,
    empleadas_de_ejemplo,
    es_mail,
    guardar_config,
)
from turnos.editar import TurnoEditado, TurnoParaEditar, editar_turno, turno_para_editar
from turnos.importar import (
    MAX_FILAS_IMPORTAR,
    MAX_MESES_ATRAS,
    MESES_ATRAS,
    ArchivoDeContactosError,
    Busqueda,
    Candidata,
    Fila,
    ImportacionInvalidaError,
    buscar_en_calendar,
    guardar_importacion,
    leer_contactos,
)
from turnos.empleadas import (
    BLOQUES,
    DIAS,
    DIAS_CORTOS,
    HEX_CLASICOS,
    leer_hora,
    BajaNoPermitidaError,
    DatosEmpleadaInvalidosError,
    OpcionColor,
    borrar_empleada,
    colores_con_turnos_de_otras,
    colores_de_sus_turnos,
    colores_disponibles,
    guardar_empleada,
    nombre_de_color,
    resumen_horario,
    resumen_semana,
    texto_franjas,
    texto_hora,
    turnos_desde,
)
from turnos.hoja import ClienteHoja, actualizar_hoja, estado_de_la_hoja, por_que
from turnos.horarios import (
    DatosHorarioInvalidosError,
    guardar_cambio_de_horario,
    guardar_dia_especial,
    quitar_cambio_de_horario,
    quitar_dia_especial,
    sacar_dias_especiales,
)
from turnos.local import (
    DatosLocalInvalidosError,
    dia_sin_trabajar,
    ultimo_inicio_del_dia,
    describir_dias,
    describir_horas,
    es_bloqueo_de_horas,
    horario_sugerido,
    leer_bloqueo_horas,
    leer_dia_cerrado,
    leer_horario_local,
    motivo_cerrado,
    titulo_bloqueo_horas,
    titulo_dia_cerrado,
    turnos_fuera_del_horario,
)
from turnos.modelos import (
    MAX_DESCUENTO,
    MAX_MENSAJE_RECORDATORIO,
    MAX_REGALO,
    MENSAJE_CUMPLE,
    MENSAJE_RECORDATORIO,
    MENSAJE_VOLVER,
    ConfigSistema,
    DiaCerrado,
    Empleada,
)
from turnos.pase import (
    PaseError,
    TrabajoPase,
    estado_del_pase,
    fijar_fecha_de_implementacion,
    migrar_y_habilitar_escritura,
    texto_del_plan,
)
from turnos.migracion import planificar
from turnos.pendientes import OpcionesDelPendiente, opciones_del_pendiente
from turnos.pendientes import cancelar as cancelar_del_pendiente
from turnos.pendientes import dejar_asi as dejar_asi_los_turnos
from turnos.pendientes import elegir_empleada
from turnos.proceso_sync import (
    AVISO_SESION,
    AVISO_SIN_CONEXION,
    CLAVE_RESUMEN,
    ESPERA_SINCRONIZAR_AHORA,
    EstadoSync,
    avisar_sesion_nueva,
    esperar_pasada,
    estado_actual,
    pedir_sincronizacion,
)
from turnos.recordatorios import (
    DIAS_LARGOS,
    MensajeInvalidoError,
    Recordatorio,
    armar_mensaje,
    desmarcar,
    leer_mensaje,
    link_para,
    marcar_enviado,
    mensaje_para,
    proximo_dia_con_turnos,
    recordatorios_del_dia,
    texto_del_dia,
)
from turnos.repositorio import Repositorio
from turnos.sesion_google import ErrorGoogle
from turnos.sesion_web import LoginGoogle, aviso_de_sesion
from turnos.sincronizacion import MOTIVOS_TEXTO
from turnos.telefonos import (
    ABRIR_EN_APP,
    ABRIR_EN_WEB,
    PAISES_TELEFONO,
    formatear_telefono_visual,
    generar_link_whatsapp,
    prefijo_telefono,
    separar_telefono_para_formulario,
)
from turnos.titulos import normalizar_texto_busqueda
from turnos.verificacion import (
    MOTIVOS_DEL_TITULO,
    BloqueoPropuesto,
    ClientaDelPendiente,
    DatosBloqueoInvalidosError,
    NoSePuedeResolver,
    agregar_clienta,
    bloqueo_del_pendiente,
    borrar_libre,
    clienta_del_pendiente,
    confirmar_libre,
    dejar_asi,
    ignorar_turno,
    libre_del_pendiente,
    pasar_a_bloqueo,
    vincular_clienta,
)
from turnos.volver import (
    DescuentoInvalidoError,
    ParaVolver,
    anotar,
    leer_descuento,
    leer_mensaje_volver,
    para_volver,
    pendientes,
    proximos_turnos,
    turnos_de_la_clienta,
    ultimos_turnos,
)
from turnos.volver import armar_mensaje as armar_mensaje_volver
from turnos.volver import desmarcar as desmarcar_invitacion

PESTANAS: tuple[tuple[str, str], ...] = (
    ("agenda", "Agenda"),
    ("recordatorios", "Recordatorios"),
    ("clientas", "Clientas"),
    ("nosotras", "Nosotras"),
)
PREFIJOS = {region: prefijo_telefono(region) for region, _ in PAISES_TELEFONO}
COLOR_DESCONOCIDO = "#a38a97"
_COLOR_HEX = re.compile(r"^#[0-9a-fA-F]{3,8}$")
_DIAS_SEMANA = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")
_DIAS_CHICOS = ("LUN", "MAR", "MIÉ", "JUE", "VIE", "SÁB", "DOM")
NOMBRE_ARCHIVO_CLAVE = ".clave_sesion"
# Con qué datos se muestra el mensaje de los recordatorios de ejemplo (Avanzados y el mail del cambio).
EJEMPLO_MENSAJE = {"nombre": "Ana", "hora": "15:00"}
# El mail de un cambio de Avanzados lo manda la pantalla en el momento; la sincronización lo toma solo si no salió.
RESERVA_CORREO = timedelta(minutes=2)
ABIERTO_RESUMEN = timedelta(minutes=20)  # con la contraseña del resumen puesta: después se vuelve a pedir
MIN_CLAVE_RESUMEN = 4
MAX_CLAVE_RESUMEN = 100
MAX_MAIL_RESUMEN = 100


def _huella(clave_cifrada: str) -> str:
    """Para la sesión: si se cambia la contraseña del resumen, lo que estaba abierto se cierra."""
    return hashlib.sha256(clave_cifrada.encode("utf-8")).hexdigest()[:16]


def _clave_correcta(clave_cifrada: str, escrita: str) -> bool:
    """Si alguien tocó a mano «clave_resumen» en config.json y quedó mal, no rompe: no entra (y se borra ese
    renglón para crear una nueva)."""
    try:
        return bool(clave_cifrada) and check_password_hash(clave_cifrada, escrita)
    except (ValueError, TypeError):
        return False


def _problema_de_clave(clave: str, repetida: str, config: ConfigSistema) -> dict[str, str] | None:
    if len(clave) < MIN_CLAVE_RESUMEN:
        return {"clave": f"Que tenga por lo menos {MIN_CLAVE_RESUMEN} letras o números."}
    if len(clave) > MAX_CLAVE_RESUMEN:
        return {"clave": f"Que tenga hasta {MAX_CLAVE_RESUMEN} letras o números."}
    if hmac.compare_digest(clave, config.password_local):
        return {"clave": "Tiene que ser distinta de la contraseña para entrar al sistema (esa la saben todas)."}
    if clave != repetida:
        return {"repetir": "No coinciden: escribila igual las dos veces."}
    return None
# Lo elegido en el formulario de la Agenda: se conserva al cambiar de día (y al volver de un pendiente).
CLAVES_SELECCION = ("clienta_id", "clienta_nombre", "texto_previo", "servicio", "modo", "empleada", "dur", "inicio",
                    "manual", "a", "da", "b", "db", "inicio_a")


def _clave_de_sesion(carpeta: Path) -> str:
    """Clave para firmar la sesión, guardada junto a la base para no pedir la contraseña tras cada reinicio."""
    archivo = carpeta / NOMBRE_ARCHIVO_CLAVE
    try:
        clave = archivo.read_text(encoding="utf-8").strip()
        if clave:
            return clave
    except OSError:
        pass
    clave = secrets.token_hex(32)
    carpeta.mkdir(parents=True, exist_ok=True)
    archivo.write_text(clave, encoding="utf-8")
    try:
        os.chmod(archivo, 0o600)
    except OSError:
        pass
    return clave


def _token_csrf() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def _verificar_csrf() -> None:
    esperado = session.get("csrf")
    recibido = request.form.get("csrf", "")
    if not esperado or not hmac.compare_digest(recibido, esperado):
        abort(400, description="El formulario venció. Volvé a cargar la página y probá de nuevo.")


mimetypes.add_type("application/manifest+json", ".webmanifest")  # la ficha del programa (ícono, nombre, colores)

COOKIE_WHATSAPP = "whatsapp"  # en cada compu: «web» si los recordatorios se abren en WhatsApp Web y no en la app
DURACION_COOKIE_WHATSAPP = 10 * 365 * 24 * 3600


def _whatsapp_de_esta_compu() -> str:
    return ABRIR_EN_WEB if request.cookies.get(COOKIE_WHATSAPP) == ABRIR_EN_WEB else ABRIR_EN_APP


def _es_ruta_interna(destino: str | None) -> bool:
    return bool(destino) and destino.startswith("/") and not destino.startswith("//") and "\\" not in destino


def _pagina_actual() -> str:
    """Adónde volver después de sincronizar: esta página, o la anterior si esta es la respuesta a un formulario."""
    if request.method == "GET":
        return request.full_path.rstrip("?")
    anterior = urlsplit(request.referrer or "")
    if anterior.netloc == request.host and _es_ruta_interna(anterior.path):
        return anterior.path + (f"?{anterior.query}" if anterior.query else "")
    return "/"


def presentar_estado_sync(estado: EstadoSync) -> dict[str, Any]:
    """Aviso de la barra superior sobre la sincronización con el Calendar (RNF4).

    ``avisos``: lo que la sincronización no hace hasta que alguien lo resuelva (por ejemplo, LIBRE que se
    repiten sin migrar). Se muestran arriba de cada página mientras la sincronización está andando.
    """
    datos = _estado_de_la_barra(estado)
    datos["avisos"] = list(estado.avisos) if estado.activa else []
    return datos


def _estado_de_la_barra(estado: EstadoSync) -> dict[str, Any]:
    if estado.error:
        desde = f" (desde las {estado.error_desde:%H:%M})" if estado.error_desde else ""
        textos = {AVISO_SIN_CONEXION: "Sin conexión", AVISO_SESION: "Falta iniciar sesión con Google"}
        texto = textos.get(estado.error, "Problema con Google Calendar")
        return {"clase": "error", "texto": texto, "detalle": estado.error + desde}
    if not estado.activa:
        return {"clase": "apagada", "texto": "Calendar sin sincronizar",
                "detalle": "La sincronización no está andando: se activa al abrir el sistema con python -m turnos.web."}
    if estado.ultima is None:
        return {"clase": "ok", "texto": "Sincronizando…", "detalle": "Primera pasada con el Calendar."}
    return {"clase": "ok", "texto": f"Calendar al día · {estado.ultima:%H:%M}",
            "detalle": f"Última sincronización: {estado.ultima:%H:%M:%S}"}


def _fondo_seguro(fondo: str | None) -> str:
    return fondo if fondo and _COLOR_HEX.match(fondo) else COLOR_DESCONOCIDO


def _orden_de_color(fondo: str | None) -> tuple[int, float, float]:
    """Ordena la paleta por tono, con los grises y marrones apagados al final."""
    if not fondo or not _COLOR_HEX.match(fondo) or len(fondo) not in (4, 7):
        return (2, 0.0, 0.0)
    hexa = fondo[1:] if len(fondo) == 7 else "".join(ch * 2 for ch in fondo[1:])
    rojo, verde, azul = (int(hexa[i:i + 2], 16) / 255 for i in (0, 2, 4))
    tono, luz, saturacion = colorsys.rgb_to_hls(rojo, verde, azul)
    if saturacion < 0.25:
        return (1, luz, tono)
    return (0, round(tono * 24) / 24, luz)


_MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
          "octubre", "noviembre", "diciembre")


def _fecha_larga(fecha: date, hoy: date) -> str:
    texto = f"{DIAS[fecha.weekday()]} {fecha.day} de {_MESES[fecha.month - 1]}"
    if fecha.year != hoy.year:
        texto += f" de {fecha.year}"
    cerca = {hoy: "Hoy", hoy + timedelta(days=1): "Mañana", hoy - timedelta(days=1): "Ayer"}.get(fecha)
    return f"{cerca}, {texto[0].lower()}{texto[1:]}" if cerca else texto


def _dia_en_texto(fecha: date, hoy: date) -> str:
    """«martes 10 de noviembre», «ayer, miércoles 9 de diciembre» o «10 de noviembre de 2025» si es de otro año."""
    texto = _fecha_larga(fecha, hoy)
    return texto[0].lower() + texto[1:]


def _hace_cuanto(ultimo: date, hoy: date) -> tuple[str, str]:
    """Cuánto hace que vino, en número y unidad: («1», «mes»), («3», «meses») o («+1», «año»)."""
    meses = (hoy.year - ultimo.year) * 12 + hoy.month - ultimo.month - (hoy.day < ultimo.day)
    if meses >= 12:
        return "+1", "año"
    meses = max(meses, 1)
    return str(meses), "mes" if meses == 1 else "meses"


def _dia_y_hora(momento: datetime, hoy: date) -> str:
    """«hoy a las 15:40», «ayer a las 9:05», «mañana a las 16:40» o «el sáb 5/12 a las 18:30»."""
    cerca = {hoy: "hoy", hoy - timedelta(days=1): "ayer", hoy + timedelta(days=1): "mañana"}.get(momento.date())
    return f"{cerca or 'el ' + dia_corto(momento.date())} a las {texto_hora(momento.time())}"


def _cuantas(n: int, singular: str, plural: str) -> str:
    return f"{n} {singular if n == 1 else plural}"


def _cuando(inicio: datetime, fin: datetime) -> str:
    return f"{_DIAS_SEMANA[inicio.weekday()]} {inicio.day}/{inicio.month} {texto_hora(inicio.time())}–{texto_hora(fin.time())}"


def texto_semanas(semanas: int) -> str:
    """Hasta cuándo hay LIBRE, en palabras: «2 meses» (lo de siempre, 9 semanas) o «3 semanas»."""
    return "2 meses" if semanas == SEMANAS_DE_LIBRE else f"{semanas} semana{'s' if semanas != 1 else ''}"


def _fecha(texto: str | None) -> date | None:
    try:
        return date.fromisoformat((texto or "").strip())
    except ValueError:
        return None


def _juntar(nombres) -> str:  # noqa: ANN001
    """«Juli», «Juli y Nico», «Juli, Nico y Tito»."""
    lista = list(nombres)
    return " y ".join([", ".join(lista[:-1]), lista[-1]]) if len(lista) > 1 else "".join(lista)


def _para_el_mail(texto: str) -> str:
    """El mismo mensaje de la pantalla, sin el «Listo: »."""
    return _mayuscula(texto.removeprefix("Listo: "))


def _mayuscula(texto: str) -> str:
    return texto[:1].upper() + texto[1:]


def _aviso_fuera(fuera, cuando: str) -> str:  # noqa: ANN001
    """Los turnos ya agendados que quedan fuera del horario nuevo no se tocan: se avisa para moverlos."""
    if not fuera:
        return ""
    g, n = fuera[0], len(fuera)
    ejemplo = f"«{g.titulo}», {_cuando(g.turno.inicio, g.turno.fin)}"
    if n == 1:
        return f" Ojo: {cuando} hay un turno fuera de ese horario ({ejemplo}): no se toca. Si hace falta, cambialo en la Agenda."
    return (f" Ojo: {cuando} hay {n} turnos fuera de ese horario (por ejemplo {ejemplo}): no se tocan. "
            "Si hace falta, cambialos en la Agenda.")


def _seleccion(args) -> dict[str, str]:  # noqa: ANN001
    return {k: str(args.get(k))[:80] for k in CLAVES_SELECCION if args.get(k)}


def _tel(telefono: str | None) -> str:
    return (formatear_telefono_visual(telefono) or "") if telefono else ""


def _bloqueo_propuesto(b: BloqueoPropuesto | None) -> dict | None:
    """Lo que el panel precarga para pasar el evento a bloqueo (lo que dice el evento)."""
    if b is None:
        return None
    # Si no se sabe de quién es, se elige: «todo el local» de entrada podría cerrar el día por error.
    return {"empleada": str(b.empleada_id) if b.empleada_id is not None else "", "todo_el_dia": False,
            "fecha": b.fecha.isoformat(), "fecha_hasta": b.fecha.isoformat(), "desde": texto_hora(b.desde),
            "hasta": texto_hora(b.hasta), "motivo": b.motivo}


def _opciones_de_clienta(c: ClientaDelPendiente | None) -> dict | None:
    """Lo que muestra el panel para elegir o agregar la clienta de un turno (RF16)."""
    if c is None:
        return None
    return {
        "nombre": c.nombre, "apellido": c.apellido, "telefono": c.telefono, "pais": c.pais,
        "telefono_titulo": _tel(c.telefono_titulo),
        "sugeridas": [{"id": s.id, "nombre": s.nombre_completo, "telefono": _tel(s.telefono)} for s in c.sugeridas],
        "duena": {"id": c.duena_telefono.id, "nombre": c.duena_telefono.nombre_completo} if c.duena_telefono else None,
        "observacion": c.observacion, "observacion_otra": c.observacion_otra,
        "misma": {"id": c.misma.id, "nombre": c.misma.nombre_completo, "telefono": _tel(c.misma.telefono)} if c.misma else None,
    }


def crear_app(
    config: ConfigSistema,
    ruta_base_datos: str | Path,
    *,
    clave_secreta: str | None = None,
    ruta_config: str | Path | None = None,
    leer_colores: Callable[[], list[OpcionColor]] | None = None,
    fabrica_cliente: Callable[[], ClienteCalendar] | None = None,
    espera_sincronizar: float = ESPERA_SINCRONIZAR_AHORA,
    fabrica_correo: Callable[[], Enviador] | None = None,
    fabrica_hoja: Callable[[], ClienteHoja] | None = None,
    login_google: LoginGoogle | None = None,
    fabrica_cliente_escritura: Callable[[ConfigSistema], ClienteCalendar] | None = None,
    version: str | None = None,
    apagar: Callable[[], None] | None = None,
    token_apagado: str | None = None,
) -> Flask:
    """Arma la pantalla. Con ``ruta_config`` se habilita Nosotras (alta, edición y baja de empleadas);
    ``leer_colores`` trae los colores del calendario de Google para elegir el de cada empleada.
    ``espera_sincronizar``: segundos que el botón «Sincronizar» espera la pasada antes de seguir.
    ``fabrica_correo``: manda los mails con los cambios de Avanzados (Gmail).
    ``fabrica_hoja``: pasa la lista de clientas a la hoja de Google Sheets (RF20).
    ``login_google``: iniciar (o renovar) la sesión de Google desde la pantalla, sin la consola (RNF3).
    ``fabrica_cliente_escritura``: cliente de Google que puede escribir (con la config en modo escritura) para la
    migración del pase al local (Etapa 7).
    ``version``, ``apagar`` y ``token_apagado``: para el programa de escritorio (``turnos.escritorio``), que pregunta
    con qué código está andando y lo reinicia después de una actualización."""
    if not config.password_local.strip():
        raise ValueError("Falta 'password_local' en config.json: es la contraseña para entrar al sistema.")
    ruta = Path(ruta_base_datos)
    conectar(ruta).close()  # Crea la base y el esquema al arrancar

    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=clave_secreta or _clave_de_sesion(ruta.parent),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
    )
    pestanas_activas = {"agenda": "agenda", "recordatorios": "recordatorios", "clientas": "lista_clientas"}
    if ruta_config is not None:
        pestanas_activas["nosotras"] = "lista_empleadas"
    app.jinja_env.globals.update(
        pestanas=PESTANAS,
        pestanas_activas=pestanas_activas,
        telefono_visual=formatear_telefono_visual,
        normalizar=normalizar_texto_busqueda,
    )

    def conexion() -> sqlite3.Connection:
        if "conexion" not in g:
            g.conexion = conectar(ruta)
        return g.conexion

    @app.teardown_appcontext
    def cerrar_conexion(_error: BaseException | None) -> None:
        conn = g.pop("conexion", None)
        if conn is not None:
            conn.close()

    @app.context_processor
    def datos_de_plantilla() -> dict[str, object]:
        datos: dict[str, object] = {"token_csrf": _token_csrf()}
        if session.get("ingresada"):
            ahora = datetime.now(config.zona_horaria)
            estado = estado_actual(Repositorio(conexion(), config.zona_horaria), ahora)
            datos["estado_sync"] = presentar_estado_sync(estado)
            datos["volver_aqui"] = _pagina_actual()
            datos["aviso_sesion"] = presentar_aviso_de_sesion(estado, ahora)
            datos["cumples_hoy"] = [{"nombre": c.clienta.nombre_completo, "edad": c.edad, "saludada": bool(c.saludada)}
                                    for c in cumples_de_hoy(Repositorio(conexion(), config.zona_horaria), ahora.date())]
        return datos

    # ---------------------------------------------------------------- sesión de Google desde la pantalla (RNF3)
    def presentar_aviso_de_sesion(estado: EstadoSync, ahora: datetime) -> dict[str, str] | None:
        if login_google is None:
            return None
        iniciada = login_google.iniciada()
        en_curso = login_google.estado().estado
        if en_curso == "esperando":
            return {"tipo": "esperando", "boton": "Abrir Google de nuevo",
                    "texto": "Se abrió Google en otra pestaña: elegí la cuenta, aceptá todos los permisos y volvé acá."}
        recien = iniciada is not None and ahora - iniciada < timedelta(minutes=5)
        falta = estado.error == AVISO_SESION and not (en_curso == "listo" and recien)  # la sincronización ya la toma
        aviso = aviso_de_sesion(iniciada=iniciada, ahora=ahora, falta_sesion=falta, ultima_pasada=estado.ultima,
                                faltan_permisos=login_google.faltan_permisos(), vence=login_google.vence())
        if aviso is None:
            return None
        if aviso.tipo == "falta":
            return {"tipo": "falta", "boton": "Iniciar sesión con Google",
                    "texto": "Hay que iniciar sesión con Google: mientras tanto el Calendar no se sincroniza."}
        if aviso.tipo == "permisos":
            return {"tipo": "permisos", "boton": "Iniciar sesión con Google",
                    "texto": "Hay permisos nuevos de Google para aceptar (los mails de Avanzados y la hoja de "
                             "clientas): volvé a iniciar sesión y marcá todos."}
        cuando = _dia_y_hora(aviso.vence.astimezone(config.zona_horaria), ahora.date())
        verbo = "venció" if aviso.tipo == "vencio" else "vence"
        return {"tipo": aviso.tipo, "boton": "Renovar la sesión",
                "texto": f"La sesión de Google {verbo} {cuando}. Renovala así el Calendar no deja de sincronizarse."}

    def avisar_a_la_sincronizacion() -> None:
        """Corre en el hilo del inicio de sesión (con su propia conexión a la base)."""
        conn = conectar(ruta)
        try:
            avisar_sesion_nueva(Repositorio(conn, config.zona_horaria), datetime.now(config.zona_horaria))
        finally:
            conn.close()

    if login_google is not None:
        login_google.al_terminar = avisar_a_la_sincronizacion

    @app.post("/google/iniciar-sesion")
    def iniciar_sesion_google():  # noqa: ANN202
        """Se abre en otra pestaña: la manda a Google. Al terminar, Google vuelve a la PC y la sesión queda guardada."""
        if login_google is None:
            abort(404)
        direccion = login_google.empezar()
        if direccion:
            return redirect(direccion)
        motivo = login_google.estado().mensaje or "Google no respondió a tiempo. Probá de nuevo."
        return render_template("google_sesion.html", motivo=motivo), 502

    @app.get("/google/sesion")
    def estado_sesion_google():  # noqa: ANN202
        if login_google is None:
            abort(404)
        estado = login_google.estado()
        datos: dict[str, object] = {"estado": estado.estado, "mensaje": estado.mensaje}
        iniciada = login_google.iniciada()
        if estado.estado == "listo" and iniciada is not None:
            vence = login_google.vence()
            if vence is None:
                datos["mensaje"] = "Listo: la sesión de Google quedó renovada. La app está publicada: no vence."
            else:
                datos["mensaje"] = (f"Listo: la sesión de Google quedó renovada. En modo Prueba dura 7 días: vence "
                                    f"{_dia_y_hora(vence.astimezone(config.zona_horaria), ahora().date())}.")
        return jsonify(datos)

    # ---------------------------------------------------------------- para el programa de escritorio
    @app.get("/sistema/estado")
    def sistema_estado():  # noqa: ANN202
        """Si el sistema está andando y con qué código (no dice nada de las clientas ni del local)."""
        return jsonify({"sistema": "turnos", "version": version})

    @app.post("/sistema/apagar")
    def sistema_apagar():  # noqa: ANN202
        """Lo cierra el programa de escritorio para abrirlo con el código nuevo. Pide el token que el sistema dejó en
        ``datos/servidor.json`` al arrancar: una página de internet no lo conoce, así que no lo puede cerrar."""
        if apagar is None or not token_apagado:
            abort(404)
        if not hmac.compare_digest(request.form.get("token", ""), token_apagado):
            abort(403)
        threading.Timer(0.2, apagar).start()  # primero responde
        return jsonify({"apagando": True})

    @app.before_request
    def proteger():  # noqa: ANN202
        if request.endpoint in ("static", "sistema_estado", "sistema_apagar"):  # el apagado tiene su propio token
            return None
        if request.method == "POST":
            _verificar_csrf()
        if request.endpoint == "ingresar" or session.get("ingresada"):
            return None
        siguiente = request.full_path.rstrip("?") if request.method == "GET" else None
        return redirect(url_for("ingresar", siguiente=siguiente))

    @app.route("/ingresar", methods=["GET", "POST"])
    def ingresar():  # noqa: ANN202
        error = None
        if request.method == "POST":
            if hmac.compare_digest(request.form.get("password", ""), config.password_local):
                session["ingresada"] = True
                session["csrf"] = secrets.token_urlsafe(32)
                siguiente = request.args.get("siguiente")
                return redirect(siguiente if _es_ruta_interna(siguiente) else url_for("agenda"))
            error = "Contraseña incorrecta."
        return render_template("ingresar.html", error=error), (401 if error else 200)

    @app.post("/salir")
    def salir():  # noqa: ANN202
        session.clear()
        return redirect(url_for("ingresar"))

    @app.post("/sincronizar")
    def sincronizar_ahora():  # noqa: ANN202
        """Botón «Sincronizar»: una pasada con el Calendar ya, sin esperar los 15 s."""
        volver = request.form.get("volver", "")
        if not _es_ruta_interna(volver):
            volver = url_for("agenda")
        repo = repositorio()
        momento = ahora()
        if not estado_actual(repo, momento).activa:
            flash("La sincronización no está andando: se activa sola al abrir el sistema con py -m turnos.web.", "error")
            return redirect(volver)
        pedir_sincronizacion(repo, momento)
        estado = esperar_pasada(repo, momento, segundos=espera_sincronizar)
        if estado is None:
            flash("La sincronización está tardando más de lo normal: sigue sola y en un rato queda al día.", "aviso")
        elif estado.error:
            flash(f"No se pudo sincronizar. {estado.error}", "error")
        else:
            cambios = repo.leer_estado(CLAVE_RESUMEN)
            flash(f"Listo: sincronizado con Google Calendar ({cambios or 'sin cambios'}).", "exito")
        return redirect(volver)

    @app.get("/")
    def inicio():  # noqa: ANN202
        return redirect(url_for("agenda"))

    @app.get("/clientas")
    def lista_clientas():  # noqa: ANN202
        busqueda = request.args.get("q", "")
        resaltar = request.args.get("resaltar", type=int)
        recien = None  # la que se acaba de cargar o editar: para darle un turno enseguida
        if resaltar is not None:
            try:
                recien = obtener_clienta(conexion(), resaltar)
            except ClientaNoEncontradaError:
                recien = None
        return render_template(
            "clientas.html",
            pestana_activa="clientas",
            clientas=listar_clientas(conexion(), busqueda),
            turnos_de=turnos_para_la_lista(),
            busqueda=busqueda,
            resaltar=resaltar,
            recien=recien,
            para_volver=pendientes(para_volver(repositorio(), ahora())),
            cumples=aviso_de_cumples(),
            **datos_de_la_hoja(),
        )

    def turnos_para_la_lista() -> dict[int, dict[str, str | None]]:
        """Por clienta, cuándo fue su último turno y cuándo es el próximo (para el panel que se abre al tocarla)."""
        momento = ahora()
        hoy = momento.date()
        ultimos = ultimos_turnos(repositorio(), momento)
        proximos = proximos_turnos(repositorio(), momento)
        return {
            clienta_id: {
                "ultimo": _dia_en_texto(ultimos[clienta_id], hoy) if clienta_id in ultimos else None,
                "proximo": (f"{_dia_en_texto(proximos[clienta_id].date(), hoy)} a las "
                            f"{texto_hora(proximos[clienta_id].time())}") if clienta_id in proximos else None,
                "dia_proximo": proximos[clienta_id].date().isoformat() if clienta_id in proximos else None,
            }
            for clienta_id in set(ultimos) | set(proximos)
        }

    def aviso_de_cumples() -> dict[str, object]:
        """Para el aviso de Clientas: las de hoy o, si no hay, la próxima."""
        hoy = ahora().date()
        c = cumpleanios(repositorio(), hoy)
        proxima = c.proximos[0] if c.proximos else None
        cuando = None
        if proxima is not None:
            cuando = "mañana" if proxima.fecha == hoy + timedelta(days=1) else f"el {_dia_en_texto(proxima.fecha, hoy)}"
        return {"hoy": [x.clienta.nombre_completo for x in c.hoy], "ayer": [x.clienta.nombre_completo for x in c.ayer],
                "faltan": sum(1 for x in c.hoy + c.ayer if x.saludada is None),
                "proxima": {"nombre": proxima.clienta.nombre_completo, "cuando": cuando} if proxima else None}

    # ---------------------------------------------------------------- hoja de Google Sheets (RF20)
    def datos_de_la_hoja() -> dict[str, object]:
        if fabrica_hoja is None:
            return {"hoja_disponible": False}
        hoja = estado_de_la_hoja(repositorio(), listar_clientas(conexion()))
        return {"hoja_disponible": True, "hoja": hoja,
                "hoja_cuando": _dia_y_hora(hoja.actualizada, ahora().date()) if hoja else None}

    @app.post("/clientas/hoja")
    def actualizar_hoja_de_clientas():  # noqa: ANN202
        """Pasa la lista a la hoja de Google (la crea la primera vez). Va en un solo sentido: sistema → hoja."""
        volver = redirect(url_for("lista_clientas"))
        if fabrica_hoja is None:
            flash("La hoja de Google no está disponible: abrí el sistema con «py -m turnos.web».", "error")
            return volver
        try:
            r = actualizar_hoja(repositorio(), fabrica_hoja(), ahora())
        except (ErrorGoogle, OSError) as exc:
            flash(f"No se pudo actualizar la hoja de Google. {por_que(exc)}", "error")
            return volver
        clientas = _cuantas(r.total, "clienta", "clientas")
        if r.habia_otra:
            texto = (f"La hoja de antes ya no estaba (se borró o es de otra cuenta de Google): se creó una nueva "
                     f"con {'la' if r.total == 1 else 'las'} {clientas}.")
        elif r.creada:
            texto = (f"Listo: se creó la hoja «Clientas - Sistema de turnos» en el Drive de la cuenta de Google del "
                     f"sistema, con {'la' if r.total == 1 else 'las'} {clientas}.")
        elif r.nuevas or r.cambiadas:
            partes = [_cuantas(r.nuevas, "nueva", "nuevas")] if r.nuevas else []
            partes += [f"{r.cambiadas} con cambios"] if r.cambiadas else []
            texto = f"Listo: la hoja de Google quedó al día ({' y '.join(partes)})."
        else:
            texto = "La hoja de Google ya estaba al día."
        flash(texto, "exito")
        return volver

    def formulario(clienta_id: int | None):  # noqa: ANN202
        conn = conexion()
        clienta = None
        if clienta_id is not None:
            try:
                clienta = obtener_clienta(conn, clienta_id)
            except ClientaNoEncontradaError:
                abort(404)

        if request.method == "GET":
            pais, numero = separar_telefono_para_formulario(clienta.telefono if clienta else None)
            dia, mes, anio = partes_del_cumple(clienta.cumple if clienta else None) or ("", "", None)
            datos = {
                "nombre": clienta.nombre if clienta else "",
                "apellido": clienta.apellido if clienta else "",
                "telefono": numero,
                "pais": pais,
                "cumple_dia": str(dia), "cumple_mes": str(mes), "cumple_anio": str(anio or ""),
            }
            return _mostrar_formulario(clienta, datos)

        pais = request.form.get("pais", "AR")
        datos = {
            "nombre": request.form.get("nombre", ""),
            "apellido": request.form.get("apellido", ""),
            "telefono": request.form.get("telefono", ""),
            "pais": pais if pais in PREFIJOS else "AR",
            "cumple_dia": request.form.get("cumple_dia", ""), "cumple_mes": request.form.get("cumple_mes", ""),
            "cumple_anio": request.form.get("cumple_anio", ""),
        }
        try:
            guardada = guardar_clienta(conn, clienta_id=clienta_id, nombre=datos["nombre"], apellido=datos["apellido"],
                                       telefono=datos["telefono"], pais=datos["pais"],
                                       cumple=(datos["cumple_dia"], datos["cumple_mes"], datos["cumple_anio"]),
                                       hoy=ahora().date())
        except DatosClientaInvalidosError as exc:
            return _mostrar_formulario(clienta, datos, exc.errores, exc.clienta_con_mismo_telefono), 422

        accion = "Se agregó a" if clienta_id is None else "Se guardaron los cambios de"
        flash(f"{accion} {guardada.nombre_completo}.", "exito")
        if homonimas(conn, guardada.nombre, guardada.apellido, excluir_id=guardada.id):
            flash(
                f"Ojo: ya hay otra clienta que se llama {guardada.nombre_completo}. Si es otra persona, "
                "está bien; si es la misma, conviene dejar una sola.",
                "aviso",
            )
        volver = request.form.get("volver", "")
        if _es_ruta_interna(volver):  # por ejemplo, de Recordatorios a cargarle el teléfono
            return redirect(volver)
        return redirect(url_for("lista_clientas", resaltar=guardada.id, _anchor=f"clienta-{guardada.id}"))

    def _mostrar_formulario(clienta, datos, errores=None, duplicada=None):  # noqa: ANN001, ANN202
        volver = request.values.get("volver", "")
        ultimo_texto = proximo_texto = None
        if clienta is not None:
            momento = ahora()
            ultimo, proximo = turnos_de_la_clienta(repositorio(), clienta.id, momento)
            ultimo_texto = _dia_en_texto(ultimo, momento.date()) if ultimo else None
            if proximo:
                proximo_texto = f"{_dia_en_texto(proximo.date(), momento.date())} a las {texto_hora(proximo.time())}"
        return render_template(
            "clienta_form.html",
            pestana_activa="clientas",
            clienta=clienta,
            datos=datos,
            errores=errores or {},
            duplicada=duplicada,
            paises=PAISES_TELEFONO,
            prefijos=PREFIJOS,
            meses=MESES,
            volver=volver if _es_ruta_interna(volver) else None,
            ultimo_turno=ultimo_texto,
            proximo_turno=proximo_texto,
        )

    @app.route("/clientas/nueva", methods=["GET", "POST"])
    def nueva_clienta():  # noqa: ANN202
        return formulario(None)

    @app.route("/clientas/<int:clienta_id>/editar", methods=["GET", "POST"])
    def editar_clienta(clienta_id: int):  # noqa: ANN202
        return formulario(clienta_id)

    # ================================================================ Agenda (RF1-RF7)
    def config_vigente() -> ConfigSistema:
        """La config de ahora (las empleadas se editan en Nosotras sin reiniciar)."""
        if ruta_config is None:
            return config
        try:
            return cargar_config(ruta_config)
        except ConfigError:
            return config

    def fondos_de_color() -> dict[str, str]:
        colores, _ = colores_disponibles(repositorio(), leer_colores, ahora())
        return {**HEX_CLASICOS, **{c.id: _fondo_seguro(c.fondo) for c in colores}}

    def fecha_pedida(texto: str | None) -> date:
        try:
            return date.fromisoformat(texto) if texto else ahora().date()
        except ValueError:
            return ahora().date()

    def mostrar_agenda(fecha: date, *, seleccion: dict | None = None, avisos: list[str] | None = None,
                       resaltar: set[int] | None = None, error_verif: dict | None = None,
                       editando: TurnoParaEditar | None = None):  # noqa: ANN202
        cfg = config_vigente()
        repo = repositorio()
        fondos = fondos_de_color()
        dia = armar_dia(repo, cfg, fecha, ahora())
        minutos_desde = dia.desde.hour * 60 + dia.desde.minute
        minutos_hasta = dia.hasta.hour * 60 + dia.hasta.minute
        bloques = []
        for b in dia.bloques:
            inicio_min = b.inicio.hour * 60 + b.inicio.minute if b.inicio.date() == fecha else 0
            fin_min = b.fin.hour * 60 + b.fin.minute if b.fin.date() == fecha else 24 * 60
            inicio_min, fin_min = max(inicio_min, minutos_desde), min(fin_min, minutos_hasta)
            if fin_min <= inicio_min:
                continue
            bloques.append({
                "tipo": b.tipo, "emp": b.empleada_id, "titulo": b.titulo, "turno_id": b.turno_id,
                "alerta": b.alerta, "nuevo": b.turno_id is not None and b.turno_id in (resaltar or set()),
                "color": fondos.get(b.color or "", COLOR_DESCONOCIDO) if b.tipo != "bloqueo" else None,
                "ini": inicio_min, "fin": fin_min, "top": inicio_min - minutos_desde, "alto": fin_min - inicio_min,
                "col": b.col, "ancho": b.ancho,
                "horario": f"{texto_hora(b.inicio.time())}–{texto_hora(b.fin.time())}",
            })
        empleadas = []
        for e in cfg.empleadas:
            libre = dia_sin_trabajar(cfg, e.id, fecha)  # vacaciones o un día libre cargado en Nosotras
            empleadas.append({
                "id": e.id, "nombre": e.nombre, "color": fondos.get(e.color_id, COLOR_DESCONOCIDO),
                "franjas": ("No trabaja" + (f" ({libre.motivo})" if libre.motivo else "")) if libre
                else franjas_del_dia(e, fecha) or "No atiende",
                "horario": "" if libre else horario_en_palabras(e, fecha),
                "bloque": e.bloque_habitual_min,
            })
        nombres = {e.id: e.nombre for e in cfg.empleadas}
        pendientes = []
        momento = ahora()
        for v in repo.verificaciones():
            try:
                turno = repo.obtener_turno(v.turno_ids[0]).turno if v.turno_ids else None
            except KeyError:
                turno = None
            libre = libre_del_pendiente(repo, v)  # «Turno libre» puesto a mano fuera de horario
            if libre is not None:
                pendientes.append({
                    "id": v.id, "clave": v.motivo.value, "clienta": None, "bloqueo": None, "libre": True,
                    "motivo": MOTIVOS_TEXTO.get(v.motivo, v.motivo.value), "titulo": libre.titulo or "LIBRE",
                    "cuando": _cuando(libre.bloque.inicio, libre.bloque.fin),
                    "empleada": nombres.get(libre.bloque.empleada_id, ""),
                    "fecha": libre.bloque.inicio.date().isoformat(), "turno_id": None, "orden": libre.bloque.inicio,
                })
                continue
            opciones = opciones_del_pendiente(repo, cfg, v, momento)
            pendientes.append({
                "id": v.id,
                "clave": v.motivo.value,
                "clienta": _opciones_de_clienta(clienta_del_pendiente(repo, cfg, v)) if turno else None,
                "opciones": _opciones_de_turnos(opciones, v, fondos, momento) if opciones else None,
                "ignorar": v.motivo in MOTIVOS_DEL_TITULO and len(v.turno_ids) == 1 and turno is not None,
                # Pasar a bloqueo borra el evento original: solo si todavía no empezó (lo que pasó no se borra).
                "bloqueo": _bloqueo_propuesto(bloqueo_del_pendiente(repo, cfg, v)) if turno and turno.inicio >= momento else None,
                "motivo": MOTIVOS_TEXTO.get(v.motivo, v.motivo.value),
                "titulo": v.titulo_original or "Turno",
                "cuando": _cuando(turno.inicio, turno.fin) if turno else "",
                "empleada": nombres.get(turno.empleada_id, "") if turno else "",
                "fecha": turno.inicio.date().isoformat() if turno else None,
                "turno_id": turno.id if turno else None,
                "orden": turno.inicio if turno else momento,
            })
        pendientes.sort(key=lambda p: p["orden"])
        turnos_info = {}
        for b in dia.bloques:
            if b.tipo != "turno" or b.turno_id is None:
                continue
            otros = [o for o in repo.turnos_del_grupo(b.grupo_id) if o.turno.id != b.turno_id] if b.grupo_id else []
            turnos_info[str(b.turno_id)] = {
                "titulo": b.titulo,
                "horario": f"{_cuando(b.inicio, b.fin)}" + (f" · {nombres[b.empleada_id]}" if b.empleada_id in nombres else ""),
                "grupo": " y ".join(f"{nombres.get(o.turno.empleada_id, 'otra empleada')} {texto_hora(o.turno.inicio.time())}–"
                                    f"{texto_hora(o.turno.fin.time())}" for o in otros) or None,
                "cancelable": True,
                "pasado": b.inicio < ahora(),
                "terminado": b.fin <= ahora(),
                "grupo_pasado": any(o.turno.inicio < ahora() for o in otros),  # Dos juntos: el otro ya empezó
                "editar": url_for("agenda", fecha=fecha.isoformat(), editar=b.turno_id),
            }
        clientas = [{"id": c.id, "nombre": c.nombre_completo,
                     "telefono": formatear_telefono_visual(c.telefono) if c.telefono else "",
                     "digitos": c.telefono or ""} for c in listar_clientas(repo.conexion)]
        hoy = ahora().date()
        duraciones = [(d, texto_duracion(d)) for d in DURACIONES]
        if editando is not None and editando.duracion_rara:  # cargado a mano con otra duración: se puede dejar así
            duraciones = sorted([*duraciones, (editando.duracion_min, texto_duracion(editando.duracion_min))])
        return render_template(
            "agenda.html",
            pestana_activa="agenda",
            fecha=fecha,
            fecha_texto=_fecha_larga(fecha, hoy),
            anterior=(fecha - timedelta(days=1)).isoformat(),
            siguiente=(fecha + timedelta(days=1)).isoformat(),
            es_hoy=fecha == hoy,
            hoy=hoy.isoformat(),
            en_3_semanas=(hoy + timedelta(weeks=3)).isoformat(),
            en_3_semanas_texto=_fecha_larga(hoy + timedelta(weeks=3), hoy).lower(),
            empleadas=empleadas,
            duraciones=duraciones,
            bloques=bloques,
            horas=[h for h in range(dia.desde.hour, 24) if h * 60 <= minutos_hasta],
            minutos_desde=minutos_desde,
            alto_total=minutos_hasta - minutos_desde,
            pendientes=pendientes,
            clientas=clientas,
            seleccion=seleccion or {},
            avisos=avisos or [],
            solo_lectura=cfg.modo_solo_lectura,
            turnos_info=turnos_info,
            ultimo_turno=texto_hora(ultimo_inicio_del_dia(cfg, fecha)),
            cerrado=dia.cerrado,
            error_verif=error_verif,
            editando=_editando(editando, nombres),
        )

    def _opciones_de_turnos(o: OpcionesDelPendiente, v, fondos: dict[str, str], momento: datetime) -> dict:  # noqa: ANN001
        """Lo que el panel ofrece para un pendiente de turnos: elegir la empleada, pasarlo, cambiarlo, cancelarlo…"""
        nombres = repositorio().nombres_de_empleadas()

        def emp(e: Empleada) -> dict:
            return {"id": e.id, "nombre": e.nombre, "color": fondos.get(e.color_id, COLOR_DESCONOCIDO)}

        return {
            "nota": o.nota, "empezado": o.empezado, "dejar_asi": o.dejar_asi, "cancelar": o.cancelar,
            "elegir": [emp(e) for e in o.elegir], "pasar": [emp(e) for e in o.pasar],
            "sin_pasar": v.motivo.value in ("conflicto_bloqueo", "empleada_de_baja") and not o.pasar and not o.empezado,
            "turnos": [{
                "id": g.turno.id, "titulo": g.titulo, "cuando": _cuando(g.turno.inicio, g.turno.fin),
                "empleada": nombres.get(g.turno.empleada_id, ""),
                "editar": url_for("agenda", fecha=g.turno.inicio.date().isoformat(), editar=g.turno.id)
                if g.turno.inicio >= momento else None,
            } for g in o.turnos],
        }

    def _editando(e: TurnoParaEditar | None, nombres: dict[int, str]) -> dict | None:
        """El turno que se está cambiando: arriba se avisa cuál es y cómo salir sin cambiar nada."""
        if e is None:
            return None
        t = e.guardado.turno
        return {
            "id": t.id, "titulo": e.guardado.titulo, "seguido": e.seguido, "dur_rara": e.duracion_min if e.duracion_rara else None,
            "cuando": _cuando(t.inicio, t.fin) + (f" · {nombres[t.empleada_id]}" if t.empleada_id in nombres else ""),
            "volver": url_for("agenda", fecha=e.fecha.isoformat(), resaltar=t.id, _anchor="vista-dia"),
        }

    def _seleccion_del_turno(e: TurnoParaEditar) -> dict[str, str]:
        """Lo que va arriba al empezar a cambiar un turno: lo que tiene ahora."""
        return {"clienta_id": str(e.clienta_id or ""), "clienta_nombre": e.clienta_nombre, "servicio": e.observacion,
                "texto_previo": e.texto_previo,
                "empleada": str(e.empleada_id or ""), "dur": str(e.duracion_min), "inicio": e.inicio,
                "manual": "1" if e.manual else "", "modo": "uno"}

    @app.get("/agenda")
    def agenda():  # noqa: ANN202
        resaltar = {int(x) for x in request.args.get("resaltar", "").split(",") if x.strip().isdigit()}
        seleccion = _seleccion(request.args)
        editando = None
        if request.args.get("editar", "").isdigit():
            try:
                editando = turno_para_editar(repositorio(), config_vigente(), int(request.args["editar"]), ahora())
            except NoSePuedeAgendar as exc:
                flash(str(exc), "error")
            else:
                if not seleccion:  # recién tocó «Editar»: lo que tiene el turno
                    seleccion = _seleccion_del_turno(editando)
                seleccion["modo"] = "uno"
        fecha = fecha_pedida(request.args.get("fecha") or (editando.fecha.isoformat() if editando else None))
        return mostrar_agenda(fecha, seleccion=seleccion, resaltar=resaltar, editando=editando)

    @app.get("/agenda/horarios")
    def agenda_horarios():  # noqa: ANN202
        try:
            sugeridos, otros = opciones_de_horario(
                repositorio(), config_vigente(), request.args.get("empleada", type=int) or 0,
                fecha_pedida(request.args.get("fecha")), request.args.get("dur", type=int) or 0, ahora(),
                excluir=request.args.get("excluir", type=int))
        except (NoSePuedeAgendar, ValueError) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"sugeridos": sugeridos, "otros": otros})

    @app.post("/agenda/turno/<int:turno_id>/editar")
    def agenda_editar(turno_id: int):  # noqa: ANN202
        f = request.form
        fecha = fecha_pedida(f.get("fecha"))
        seleccion = {k: f.get(k, "") for k in ("clienta_id", "clienta_nombre", "texto_previo", "empleada", "dur",
                                                "inicio", "manual", "servicio")}
        seleccion["modo"] = "uno"
        cfg, repo = config_vigente(), repositorio()
        try:
            editando = turno_para_editar(repo, cfg, turno_id, ahora())
        except NoSePuedeAgendar as exc:
            flash(str(exc), "error")
            return redirect(url_for("agenda", fecha=fecha.isoformat(), _anchor="vista-dia"))
        hora = leer_hora(f.get("inicio"))
        try:
            if hora is None:
                raise NoSePuedeAgendar("Elegí un horario.")
            r = editar_turno(
                repo, cliente_google(), cfg, turno_id=turno_id, **_clienta_del_formulario(f),
                empleada_id=int(f.get("empleada") or 0), inicio=datetime.combine(fecha, hora, tzinfo=cfg.zona_horaria),
                duracion_min=int(f.get("dur") or 0), ahora=ahora(), confirmado=f.get("confirmar") == "1",
                observacion=f.get("servicio"),
            )
        except AvisosAlAgendar as exc:
            return mostrar_agenda(fecha, seleccion=seleccion, avisos=exc.avisos, editando=editando), 409
        except (NoSePuedeAgendar, ValueError) as exc:
            flash(str(exc), "error")
            return mostrar_agenda(fecha, seleccion=seleccion, editando=editando), 422
        flash(_mensaje_edicion(r, cfg), "exito")
        t = r.despues.turno
        return redirect(url_for("agenda", fecha=t.inicio.date().isoformat(), resaltar=t.id, _anchor="vista-dia"))

    def _mensaje_edicion(r: TurnoEditado, cfg: ConfigSistema) -> str:
        if r.sin_cambios:
            return "No había nada para cambiar: el turno quedó como estaba."
        t = r.despues.turno
        empleada = next((e.nombre for e in cfg.empleadas if e.id == t.empleada_id), "")
        texto = (f"Turno cambiado: {r.nombre} con {empleada}, {_fecha_larga(t.inicio.date(), ahora().date()).lower()} "
                 f"de {texto_hora(t.inicio.time())} a {texto_hora(t.fin.time())}.")
        if r.despues.titulo != r.antes.titulo:
            texto += f" En el Calendar dice «{r.despues.titulo}»."
        if r.seguido:
            texto += f" El otro turno seguido ({r.seguido}) quedó como estaba."
        if r.telefono_guardado:
            texto += " Se guardó el teléfono del turno en su ficha."
        if r.falta_cargar:
            texto += (f" {r.nombre} no está en Clientas: quedó en Verificación para cargarla cuando quieras "
                      "(hace falta para el recordatorio por WhatsApp).")
        return texto

    @app.get("/agenda/seguidos")
    def agenda_seguidos():  # noqa: ANN202
        a = request.args
        try:
            sugeridas, otras = opciones_seguidas(
                repositorio(), config_vigente(), empleada_a=a.get("a", type=int) or 0, duracion_a=a.get("da", type=int) or 0,
                empleada_b=a.get("b", type=int) or 0, duracion_b=a.get("db", type=int) or 0,
                fecha=fecha_pedida(a.get("fecha")), ahora=ahora(), clienta_id=a.get("clienta", type=int))
        except (NoSePuedeAgendar, ValueError) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"sugeridos": sugeridas, "otros": otras})

    @app.post("/agenda/turno/<int:turno_id>/cancelar")
    def agenda_cancelar(turno_id: int):  # noqa: ANN202
        fecha = fecha_pedida(request.form.get("fecha"))
        try:
            cancelados = cancelar_turno(repositorio(), cliente_google(), turno_id=turno_id,
                                        ahora=ahora(), con_grupo=request.form.get("grupo") == "1",
                                        confirmado_pasado=request.form.get("pasado") == "1")
        except NoSePuedeAgendar as exc:
            flash(str(exc), "error")
            return redirect(url_for("agenda", fecha=fecha.isoformat(), _anchor="vista-dia"))
        nombres = {e.id: e.nombre for e in config_vigente().empleadas}
        partes = [f"{g.titulo} ({nombres.get(g.turno.empleada_id, '')} {texto_hora(g.turno.inicio.time())}–"
                  f"{texto_hora(g.turno.fin.time())})" for g in cancelados]
        flash(("Se cancelaron los turnos " if len(partes) > 1 else "Se canceló el turno ") + " y ".join(partes) + ".", "exito")
        fecha = cancelados[0].turno.inicio.date()
        return redirect(url_for("agenda", fecha=fecha.isoformat(), _anchor="vista-dia"))

    def _clienta_del_formulario(f) -> dict:  # noqa: ANN001
        """La clienta elegida de la lista o, si no está, el nombre escrito (RF1)."""
        texto = f.get("clienta_id") or ""
        return {"clienta_id": int(texto) if texto.isdigit() else None, "nombre_clienta": f.get("clienta_nombre", ""),
                "texto_previo": f.get("texto_previo", "")}

    def _quien(t, f) -> tuple[str, str]:  # noqa: ANN001
        """Nombre para el mensaje y, si no está en Clientas, qué quedó para después."""
        if t.clienta_id is not None:
            try:
                nombre = obtener_clienta(conexion(), t.clienta_id).nombre_completo
                previo = " ".join((f.get("texto_previo") or "").split())
                return (f"{previo} {nombre}" if previo else nombre), ""
            except ClientaNoEncontradaError:
                return f.get("clienta_nombre") or "", ""
        nombre = limpiar_nombre(f.get("clienta_nombre"))
        return nombre, (f" {nombre} no está en Clientas: quedó en Verificación para cargarla cuando quieras "
                        "(hace falta para el recordatorio por WhatsApp).")

    def _agendar_dos(f, fecha: date) -> tuple:  # noqa: ANN001
        cfg = config_vigente()
        hora = leer_hora(f.get("inicio_a"))
        if hora is None:
            raise NoSePuedeAgendar("Elegí un horario.")
        return agendar_turnos_seguidos(
            repositorio(), cliente_google(), cfg, **_clienta_del_formulario(f),
            empleada_a=int(f.get("a") or 0), duracion_a=int(f.get("da") or 0),
            empleada_b=int(f.get("b") or 0), duracion_b=int(f.get("db") or 0),
            inicio_a=datetime.combine(fecha, hora, tzinfo=cfg.zona_horaria), ahora=ahora(),
            confirmado=f.get("confirmar") == "1", servicio=" ".join((f.get("servicio") or "").split()) or None,
        )

    @app.post("/agenda/turno")
    def agenda_turno():  # noqa: ANN202
        f = request.form
        fecha = fecha_pedida(f.get("fecha"))
        seleccion = {k: f.get(k, "") for k in ("clienta_id", "clienta_nombre", "texto_previo", "empleada", "dur",
                                                "inicio", "manual", "servicio", "modo", "a", "da", "b", "db",
                                                "inicio_a")}
        if f.get("modo") == "dos":
            try:
                primero, segundo = _agendar_dos(f, fecha)
            except AvisosAlAgendar as exc:
                return mostrar_agenda(fecha, seleccion=seleccion, avisos=exc.avisos), 409
            except (NoSePuedeAgendar, ValueError) as exc:
                flash(str(exc), "error")
                return mostrar_agenda(fecha, seleccion=seleccion), 422
            nombres = {e.id: e.nombre for e in config_vigente().empleadas}
            detalle = " y ".join(f"{nombres.get(g.turno.empleada_id, '')} ({texto_hora(g.turno.inicio.time())}–"
                                 f"{texto_hora(g.turno.fin.time())})" for g in (primero, segundo))
            nombre, despues = _quien(primero.turno, f)
            flash(f"Turnos seguidos agendados: {nombre or primero.titulo} con {detalle}, "
                  f"{_fecha_larga(fecha, ahora().date()).lower()}.{despues}", "exito")
            return redirect(url_for("agenda", fecha=fecha.isoformat(), resaltar=f"{primero.turno.id},{segundo.turno.id}",
                                    _anchor="vista-dia"))
        hora = leer_hora(f.get("inicio"))
        try:
            if hora is None:
                raise NoSePuedeAgendar("Elegí un horario.")
            cfg = config_vigente()
            guardado = agendar_turno(
                repositorio(), cliente_google(), cfg, **_clienta_del_formulario(f),
                empleada_id=int(f.get("empleada") or 0),
                inicio=datetime.combine(fecha, hora, tzinfo=cfg.zona_horaria),
                duracion_min=int(f.get("dur") or 0), ahora=ahora(), confirmado=f.get("confirmar") == "1",
                servicio=" ".join((f.get("servicio") or "").split()) or None,
            )
        except AvisosAlAgendar as exc:
            return mostrar_agenda(fecha, seleccion=seleccion, avisos=exc.avisos), 409
        except (NoSePuedeAgendar, ValueError) as exc:
            flash(str(exc), "error")
            return mostrar_agenda(fecha, seleccion=seleccion), 422
        t = guardado.turno
        empleada = next((e.nombre for e in config_vigente().empleadas if e.id == t.empleada_id), "")
        nombre, despues = _quien(t, f)
        flash(f"Turno agendado: {nombre or guardado.titulo} con {empleada}, "
              f"{_fecha_larga(fecha, ahora().date()).lower()} de {texto_hora(t.inicio.time())} a {texto_hora(t.fin.time())}."
              f"{despues}", "exito")
        return redirect(url_for("agenda", fecha=fecha.isoformat(), resaltar=t.id, _anchor="vista-dia"))

    # ================================================================ Verificación (RF16)
    def volver_a_la_agenda() -> str:
        """Vuelve a la Agenda como estaba (fecha y lo elegido en el formulario), en el panel."""
        destino = request.form.get("volver") or ""
        if _es_ruta_interna(destino) and urlsplit(destino).path == url_for("agenda"):
            return destino
        return url_for("agenda", _anchor="panel-verif")

    def cliente_google() -> ClienteCalendar | None:
        return cliente_de(fabrica_cliente)

    def _que_turno(g) -> str:  # noqa: ANN001
        return f"turno del {_cuando(g.turno.inicio, g.turno.fin)}"

    _EN_SOLO_LECTURA = (" Como está en solo lectura, el Calendar no se toca: el sistema lo recuerda para el Pase al"
                        " local.")

    def _extras(r) -> str:  # noqa: ANN001
        texto = " El turno seguido también quedó a su nombre." if r.seguidos else ""
        texto += f" En el Calendar ahora dice «{r.turno.titulo}»." if r.titulo_cambiado else ""
        texto += " Se guardó el teléfono del turno en su ficha." if r.telefono_guardado else ""
        return texto + (_EN_SOLO_LECTURA if r.solo_lectura else "")

    @app.post("/verificacion/<int:verificacion_id>/clienta")
    def verificacion_clienta(verificacion_id: int):  # noqa: ANN202
        try:
            r = vincular_clienta(repositorio(), cliente_google(), config_vigente(), verificacion_id=verificacion_id,
                                 clienta_id=request.form.get("clienta_id", type=int) or 0, ahora=ahora(),
                                 observacion=request.form.get("observacion"),
                                 reemplazar_telefono=request.form.get("reemplazar_telefono") == "1")
        except NoSePuedeResolver as exc:
            flash(str(exc), "verif-error")
            return redirect(volver_a_la_agenda())
        flash(f"Listo: el {_que_turno(r.turno)} quedó a nombre de {r.clienta.nombre_completo}.{_extras(r)}", "verif-exito")
        return redirect(volver_a_la_agenda())

    @app.post("/verificacion/<int:verificacion_id>/clienta-nueva")
    def verificacion_clienta_nueva(verificacion_id: int):  # noqa: ANN202
        f = request.form
        datos = {"nombre": f.get("nombre", ""), "apellido": f.get("apellido", ""), "telefono": f.get("telefono", ""),
                 "observacion": f.get("observacion", "")}
        pais = f.get("pais", "AR") if f.get("pais", "AR") in PREFIJOS else "AR"
        try:
            r = agregar_clienta(repositorio(), cliente_google(), config_vigente(), verificacion_id=verificacion_id,
                                pais=pais, ahora=ahora(), **datos)
        except DatosClientaInvalidosError as exc:
            # La Agenda como estaba, con el formulario abierto, lo escrito y qué corregir.
            destino = urlsplit(volver_a_la_agenda())
            args = dict(parse_qsl(destino.query))
            duplicada = exc.clienta_con_mismo_telefono
            error = {"id": verificacion_id, "panel": "nueva", "datos": {**datos, "pais": pais}, "errores": exc.errores,
                     "duplicada": {"id": duplicada.id, "nombre": duplicada.nombre_completo} if duplicada else None}
            return mostrar_agenda(fecha_pedida(args.get("fecha")), seleccion=_seleccion(args), error_verif=error), 422
        except NoSePuedeResolver as exc:
            flash(str(exc), "verif-error")
            return redirect(volver_a_la_agenda())
        flash(f"Se agregó a {r.clienta.nombre_completo} y el {_que_turno(r.turno)} quedó a su nombre.{_extras(r)}",
              "verif-exito")
        return redirect(volver_a_la_agenda())

    @app.post("/verificacion/<int:verificacion_id>/dejar")
    def verificacion_dejar(verificacion_id: int):  # noqa: ANN202
        try:
            solo_lectura = config_vigente().modo_solo_lectura
            g = dejar_asi(repositorio(), verificacion_id=verificacion_id, ahora=ahora(), solo_lectura=solo_lectura)
        except NoSePuedeResolver as exc:
            flash(str(exc), "verif-error")
            return redirect(volver_a_la_agenda())
        flash(f"Listo: «{g.titulo}» ({_cuando(g.turno.inicio, g.turno.fin)}) queda como turno, sin cargar a la clienta."
              + (" El sistema lo recuerda para el Pase al local." if solo_lectura else ""), "verif-exito")
        return redirect(volver_a_la_agenda())

    @app.post("/verificacion/<int:verificacion_id>/bloqueo")
    def verificacion_bloqueo(verificacion_id: int):  # noqa: ANN202
        f = request.form
        datos = {k: f.get(k, "") for k in ("empleada", "fecha", "fecha_hasta", "desde", "hasta", "motivo")}
        datos["todo_el_dia"] = f.get("todo_el_dia") == "1"

        def dia(texto: str) -> date | None:
            try:
                return date.fromisoformat(texto)
            except ValueError:
                return None

        try:
            r = pasar_a_bloqueo(repositorio(), cliente_google(), config_vigente(), verificacion_id=verificacion_id,
                                empleada=datos["empleada"], todo_el_dia=datos["todo_el_dia"], fecha=dia(datos["fecha"]),
                                fecha_hasta=dia(datos["fecha_hasta"]), desde=leer_hora(datos["desde"]),
                                hasta=leer_hora(datos["hasta"]), motivo=datos["motivo"], ahora=ahora())
        except DatosBloqueoInvalidosError as exc:
            destino = urlsplit(volver_a_la_agenda())
            args = dict(parse_qsl(destino.query))
            error = {"id": verificacion_id, "panel": "bloqueo", "datos": datos, "errores": exc.errores}
            return mostrar_agenda(fecha_pedida(args.get("fecha")), seleccion=_seleccion(args), error_verif=error), 422
        except NoSePuedeResolver as exc:
            flash(str(exc), "verif-error")
            return redirect(volver_a_la_agenda())
        texto = f"Listo: quedó el bloqueo «{r.titulo}» ({r.descripcion}) y se sacó el turno."
        if r.turnos_debajo:
            texto += (f" Ojo: en ese rato hay {r.turnos_debajo} turno{'s' if r.turnos_debajo > 1 else ''} de clientas: "
                      "no se borran y quedan en Verificación para pasarlos a otra o cambiarlos.")
        flash(texto, "verif-exito")
        return redirect(volver_a_la_agenda())

    @app.post("/verificacion/<int:verificacion_id>/empleada")
    def verificacion_empleada(verificacion_id: int):  # noqa: ANN202
        """«Es de Juli» / «Pasar a Nico»: el turno queda con esa empleada a la misma hora."""
        empleada_id = request.form.get("empleada_id", type=int) or 0
        cfg, repo = config_vigente(), repositorio()
        try:
            r = elegir_empleada(repo, cliente_google(), cfg, verificacion_id=verificacion_id, empleada_id=empleada_id,
                                ahora=ahora())
        except AvisosAlAgendar as exc:
            # Hay algo para avisar (por ejemplo, no trabaja a esa hora): se confirma cambiando el turno.
            v = next(x for x in repo.verificaciones() if x.id == verificacion_id)
            editando = turno_para_editar(repo, cfg, v.turno_ids[0], ahora())
            seleccion = {**_seleccion_del_turno(editando), "empleada": str(empleada_id), "manual": "1"}
            return mostrar_agenda(editando.fecha, seleccion=seleccion, avisos=exc.avisos, editando=editando), 409
        except NoSePuedeAgendar as exc:
            flash(str(exc), "verif-error")
            return redirect(volver_a_la_agenda())
        if r.sin_cambios:
            flash("Listo: el turno ya estaba así.", "verif-exito")
        else:
            empleada = next((e.nombre for e in cfg.empleadas if e.id == r.despues.turno.empleada_id), "")
            flash(f"Listo: el {_que_turno(r.despues)} quedó con {empleada}. En el Calendar dice «{r.despues.titulo}».",
                  "verif-exito")
        return redirect(volver_a_la_agenda())

    @app.post("/verificacion/<int:verificacion_id>/dejar-turnos")
    def verificacion_dejar_turnos(verificacion_id: int):  # noqa: ANN202
        try:
            dejar_asi_los_turnos(repositorio(), verificacion_id=verificacion_id)
        except NoSePuedeAgendar as exc:
            flash(str(exc), "verif-error")
            return redirect(volver_a_la_agenda())
        flash("Listo: los turnos quedan como están.", "verif-exito")
        return redirect(volver_a_la_agenda())

    @app.post("/verificacion/<int:verificacion_id>/cancelar")
    def verificacion_cancelar(verificacion_id: int):  # noqa: ANN202
        try:
            g = cancelar_del_pendiente(repositorio(), cliente_google(), verificacion_id=verificacion_id,
                                       turno_id=request.form.get("turno_id", type=int) or 0, ahora=ahora())
        except NoSePuedeAgendar as exc:
            flash(str(exc), "verif-error")
            return redirect(volver_a_la_agenda())
        flash(f"Listo: se canceló «{g.titulo}» ({_cuando(g.turno.inicio, g.turno.fin)}). Se borró del Calendar.",
              "verif-exito")
        return redirect(volver_a_la_agenda())

    @app.post("/verificacion/<int:verificacion_id>/ignorar")
    def verificacion_ignorar(verificacion_id: int):  # noqa: ANN202
        try:
            solo_lectura = config_vigente().modo_solo_lectura
            g = ignorar_turno(repositorio(), verificacion_id=verificacion_id, ahora=ahora(), solo_lectura=solo_lectura)
        except NoSePuedeResolver as exc:
            flash(str(exc), "verif-error")
            return redirect(volver_a_la_agenda())
        flash(f"Listo: «{g.titulo}» ({_cuando(g.turno.inicio, g.turno.fin)}) quedó ignorado: ya no ocupa el horario."
              + (" El sistema lo recuerda para el Pase al local." if solo_lectura else ""), "verif-exito")
        return redirect(volver_a_la_agenda())

    @app.post("/verificacion/<int:verificacion_id>/libre-si")
    def verificacion_libre_si(verificacion_id: int):  # noqa: ANN202
        """«Sí, está libre»: el «Turno libre» puesto a mano fuera de horario queda."""
        try:
            g = confirmar_libre(repositorio(), verificacion_id=verificacion_id)
        except NoSePuedeResolver as exc:
            flash(str(exc), "verif-error")
            return redirect(volver_a_la_agenda())
        cuando = f" ({_cuando(g.bloque.inicio, g.bloque.fin)})" if g else ""
        flash(f"Listo: el LIBRE{cuando} queda, y se puede agendar ahí.", "verif-exito")
        return redirect(volver_a_la_agenda())

    @app.post("/verificacion/<int:verificacion_id>/libre-borrar")
    def verificacion_libre_borrar(verificacion_id: int):  # noqa: ANN202
        """«Borrar»: ese día u horario la empleada no va a estar."""
        try:
            g = borrar_libre(repositorio(), cliente_google(), verificacion_id=verificacion_id, ahora=ahora())
        except NoSePuedeResolver as exc:
            flash(str(exc), "verif-error")
            return redirect(volver_a_la_agenda())
        cuando = f" ({_cuando(g.bloque.inicio, g.bloque.fin)})" if g else ""
        flash(f"Listo: se borró el LIBRE{cuando} del Calendar.", "verif-exito")
        return redirect(volver_a_la_agenda())

    @app.post("/clientas/rapida")
    def clienta_rapida():  # noqa: ANN202
        """Alta rápida desde la Agenda (+ Nueva clienta), sin perder lo elegido (RF1)."""
        try:
            nueva = guardar_clienta(conexion(), nombre=request.form.get("nombre", ""),
                                    apellido=request.form.get("apellido", ""),
                                    telefono=request.form.get("telefono", ""), pais="AR")
        except DatosClientaInvalidosError as exc:
            duplicada = exc.clienta_con_mismo_telefono
            return jsonify({"errores": exc.errores, "duplicada": {
                "id": duplicada.id, "nombre": duplicada.nombre_completo} if duplicada else None}), 422
        return jsonify({"id": nueva.id, "nombre": nueva.nombre_completo,
                        "telefono": formatear_telefono_visual(nueva.telefono) if nueva.telefono else ""})

    # ================================================================ importar clientas del Calendar (Etapa 5)
    def _dia_corto(d: date | None) -> str:
        return f"{_DIAS_SEMANA[d.weekday()]} {d.day}/{d.month}" if d else ""

    def _fila_importar(c: Candidata) -> dict:
        if c.sin_turnos:  # de la lista de contactos, sin turnos: va aparte
            return {"nombre": c.nombre, "apellido": c.apellido, "telefono": c.telefono, "elegida": c.elegida,
                    "clienta_id": "", "nota": c.nota, "ejemplo": "", "contacto": True,
                    "info": f"En contactos: «{c.en_contactos}»" if c.en_contactos else ""}
        partes = [f"{c.turnos} turno{'s' if c.turnos != 1 else ''}"]
        if c.ultimo:
            partes.append(f"vino el {_dia_corto(c.ultimo)}")
        if c.proximo:
            partes.append(f"viene el {_dia_corto(c.proximo)}")
        if c.origen:
            partes.append("teléfono del turno" if c.origen == "turno" else "teléfono de la lista de contactos")
        return {"nombre": c.nombre, "apellido": c.apellido, "telefono": c.telefono, "elegida": c.elegida,
                "clienta_id": c.clienta_id or "", "nota": c.nota, "info": ", ".join(partes), "ejemplo": c.ejemplo,
                "contacto": False}

    def _resumen_importar(b: Busqueda) -> str:
        nuevas = sum(1 for c in b.candidatas if not c.clienta_id)
        completar = len(b.candidatas) - nuevas
        texto = (f"Leí {b.turnos_leidos} turno{'s' if b.turnos_leidos != 1 else ''} del {_dia_corto(b.desde)} al "
                 f"{_dia_corto(b.hasta)}: {nuevas} clienta{'s' if nuevas != 1 else ''} que no {'están' if nuevas != 1 else 'está'} "
                 "en la lista")
        if completar:
            texto += f" y {completar} que ya {'están' if completar != 1 else 'está'} pero sin teléfono"
        if b.ya_estaban:
            texto += ". Otra ya estaba en la lista." if b.ya_estaban == 1 else f". Otras {b.ya_estaban} ya estaban en la lista."
        else:
            texto += "."
        if b.contactos:
            texto += f" La lista de contactos tiene {b.contactos}."
        if b.sin_turnos:
            texto += " Los que tienen teléfono y no están en los turnos ni en la lista van abajo, sin tildar."
        if b.sin_turnos_afuera:
            texto += (f" Son muchos: van los primeros {len(b.sin_turnos)} por nombre ({b.sin_turnos_afuera} no"
                      " entraron; después de agregar, buscá de nuevo).")
        return texto

    def _mostrar_importar(**datos):  # noqa: ANN202
        cfg = config_vigente()
        datos.setdefault("errores", {})
        for i, fila in enumerate(datos.get("filas") or []):
            fila["i"] = i  # el número de fila del formulario (las de los turnos y después los contactos)
        return render_template("clientas_importar.html", pestana_activa="clientas", meses=MESES_ATRAS,
                               opciones_meses=range(1, MAX_MESES_ATRAS + 1),
                               hasta_cuando=texto_semanas(cfg.semanas_libre_adelante), **datos)

    @app.route("/clientas/importar", methods=["GET", "POST"])
    def importar_clientas():  # noqa: ANN202
        """Paso 1: elegir desde cuándo y, si hay, la lista de contactos. Paso 2: revisar lo encontrado."""
        if request.method == "GET":
            return _mostrar_importar(paso="buscar")
        meses = request.form.get("meses", type=int)
        futuras = request.form.get("futuras") == "1"
        if meses is None or not 1 <= meses <= MAX_MESES_ATRAS:
            return _mostrar_importar(paso="buscar", error="Elegí desde hace cuántos meses."), 422
        contactos = []
        archivo = request.files.get("contactos")
        if archivo is not None and archivo.filename:
            try:
                contactos = leer_contactos(archivo.filename, archivo.read())
            except ArchivoDeContactosError as exc:
                return _mostrar_importar(paso="buscar", error=str(exc)), 422
        try:
            cliente = cliente_google()
            if cliente is None:
                raise NoSePuedeAgendar("No hay conexión con Google Calendar configurada.")
            with _Google("no se pudieron leer los turnos"):
                busqueda = buscar_en_calendar(repositorio(), cliente, config_vigente(), ahora=ahora(),
                                              meses_atras=meses, futuras=futuras, contactos=contactos)
        except NoSePuedeAgendar as exc:
            return _mostrar_importar(paso="buscar", error=str(exc)), 503
        return _mostrar_importar(paso="revisar", resumen=_resumen_importar(busqueda),
                                 filas=[_fila_importar(c) for c in (*busqueda.candidatas, *busqueda.sin_turnos)])

    @app.post("/clientas/importar/guardar")
    def importar_clientas_guardar():  # noqa: ANN202
        f = request.form
        filas, elegidas = [], {}
        for i in range(min(f.get("total", type=int) or 0, MAX_FILAS_IMPORTAR)):
            fila = {k: f.get(f"f{i}-{k}", "") for k in ("nombre", "apellido", "telefono", "clienta_id", "nota", "info",
                                                         "ejemplo")}
            fila["elegida"] = f.get(f"f{i}-elegida") == "1"
            fila["contacto"] = f.get(f"f{i}-contacto") == "1"
            filas.append(fila)
            if fila["elegida"]:
                cid = str(fila["clienta_id"])
                elegidas[i] = Fila(fila["nombre"], fila["apellido"], fila["telefono"], int(cid) if cid.isdigit() else None)
        resumen = f.get("resumen", "")
        if not elegidas:
            return _mostrar_importar(paso="revisar", resumen=resumen, filas=filas,
                                     error="No elegiste ninguna clienta."), 422
        try:
            nuevas, telefonos = guardar_importacion(conexion(), elegidas)
        except ImportacionInvalidaError as exc:
            return _mostrar_importar(paso="revisar", resumen=resumen, filas=filas, errores=exc.errores,
                                     error="Hay filas para corregir (en rojo). Todavía no se agregó ninguna."), 422
        pedir_sincronizacion(repositorio(), ahora())  # sus turnos quedan a su nombre y se cierran los pendientes
        texto = f"Listo: se agregaron {nuevas} clienta{'s' if nuevas != 1 else ''}"
        if telefonos:
            texto += f" y se completó el teléfono de {telefonos}"
        flash(texto + ". Sus próximos turnos quedan a su nombre en la próxima pasada de la sincronización"
              " (si el título trae algo más, como «manos», se confirma en Verificación).", "exito")
        return redirect(url_for("lista_clientas"))

    # ================================================================ Recordatorios (RF21)
    def fila_de_recordatorio(r: Recordatorio, cfg: ConfigSistema, fondos: dict[int, str], hoy: date,
                             en: str = ABRIR_EN_APP) -> dict:
        nombres = {e.id: e.nombre for e in cfg.empleadas}
        mensaje = mensaje_para(r, cfg.mensaje_recordatorio, hoy)
        return {
            "clienta_id": r.clienta.id, "nombre": r.clienta.nombre_completo, "nombre_corto": r.nombre, "hora": r.hora,
            "clave_hora": r.clave_hora, "telefono": formatear_telefono_visual(r.clienta.telefono),
            "mensaje": mensaje, "link": link_para(r, mensaje, en=en), "avisado_para": r.avisado_para,
            "enviado": _dia_y_hora(r.enviado, hoy) if r.enviado else None,
            "turnos": [{
                "desde": texto_hora(t.turno.inicio.time()), "hasta": texto_hora(t.turno.fin.time()),
                "empleada": nombres.get(t.turno.empleada_id, ""), "servicio": t.turno.servicio or "",
                "fondo": fondos.get(t.turno.empleada_id, COLOR_DESCONOCIDO),
            } for t in r.turnos],
        }

    @app.get("/recordatorios")
    def recordatorios():  # noqa: ANN202
        """Los turnos de un día (mañana, si no se elige otro), un mensaje por clienta (RF21)."""
        cfg, repo, hoy = config_vigente(), repositorio(), ahora().date()
        manana = hoy + timedelta(days=1)
        fecha = max(_fecha(request.args.get("fecha")) or manana, hoy)
        dia = recordatorios_del_dia(repo, fecha)
        fondos = _fondos_de_empleadas(cfg)
        nombres = {e.id: e.nombre for e in cfg.empleadas}
        whatsapp_en = _whatsapp_de_esta_compu()
        filas = [fila_de_recordatorio(r, cfg, fondos, hoy, whatsapp_en) for r in dia.recordatorios]
        sin_clienta = [{
            "desde": texto_hora(t.turno.inicio.time()), "hasta": texto_hora(t.turno.fin.time()), "titulo": t.titulo,
            "empleada": nombres.get(t.turno.empleada_id, ""), "fondo": fondos.get(t.turno.empleada_id, COLOR_DESCONOCIDO),
        } for t in dia.sin_clienta]
        proximo = cerrado = None
        if not filas and not sin_clienta:
            proximo = proximo_dia_con_turnos(repo, fecha + timedelta(days=1))
            cerrado = motivo_cerrado(cfg, fecha)
        return render_template(
            "recordatorios.html", pestana_activa="recordatorios", fecha=fecha.isoformat(),
            fecha_texto=_fecha_larga(fecha, hoy), es_manana=fecha == manana, manana=manana.isoformat(),
            anterior=(fecha - timedelta(days=1)).isoformat() if fecha > hoy else None,
            siguiente=(fecha + timedelta(days=1)).isoformat(), filas=filas, enviados=dia.enviados,
            sin_clienta=sin_clienta, proximo=proximo.isoformat() if proximo else None, cerrado=cerrado,
            proximo_texto=f"{DIAS_LARGOS[proximo.weekday()]} {proximo.day}/{proximo.month}" if proximo else None,
            volver=url_for("recordatorios", fecha=fecha.isoformat()), whatsapp_en=whatsapp_en,
        )

    @app.post("/recordatorios/whatsapp")
    def elegir_whatsapp():  # noqa: ANN202
        """En esta compu, los botones abren la app de WhatsApp (lo de siempre) o WhatsApp Web (si no tiene la app).
        Se guarda en el navegador: cada compu (y el celular) elige lo suyo."""
        volver = request.form.get("volver", "")
        respuesta = redirect(volver if _es_ruta_interna(volver) else url_for("recordatorios"))
        if request.form.get("en") == ABRIR_EN_WEB:
            respuesta.set_cookie(COOKIE_WHATSAPP, ABRIR_EN_WEB, max_age=DURACION_COOKIE_WHATSAPP, httponly=True,
                                 samesite="Lax")
            flash("Listo: en esta compu los recordatorios se abren en WhatsApp Web.", "exito")
        else:
            respuesta.delete_cookie(COOKIE_WHATSAPP, httponly=True, samesite="Lax")
            flash("Listo: en esta compu los recordatorios se abren en la app de WhatsApp.", "exito")
        return respuesta

    def _recordatorio_pedido() -> tuple[int, date]:
        clienta_id = request.form.get("clienta_id", type=int)
        fecha = _fecha(request.form.get("fecha"))
        if clienta_id is None or fecha is None:
            abort(400)
        try:
            obtener_clienta(conexion(), clienta_id)
        except ClientaNoEncontradaError:
            abort(404)
        return clienta_id, fecha

    def _volver_al_recordatorio(clienta_id: int, fecha: date, **datos: object):  # noqa: ANN202
        """Desde la pantalla (con JavaScript) responde los datos; sin JavaScript vuelve a la lista."""
        if request.accept_mimetypes.best == "application/json":
            return jsonify(datos)
        return redirect(url_for("recordatorios", fecha=fecha.isoformat(), _anchor=f"recordatorio-{clienta_id}"))

    @app.post("/recordatorios/enviado")
    def marcar_recordatorio():  # noqa: ANN202
        """Al abrir el WhatsApp (o con «Ya se lo mandé»): queda anotado con la hora de su primer turno."""
        clienta_id, fecha = _recordatorio_pedido()
        momento = ahora()
        try:
            enviado = marcar_enviado(repositorio(), clienta_id=clienta_id, fecha=fecha,
                                     hora=request.form.get("hora", ""), ahora=momento)
        except ValueError:
            abort(400)
        return _volver_al_recordatorio(clienta_id, fecha, enviado=_dia_y_hora(enviado, momento.date()))

    @app.post("/recordatorios/pendiente")
    def desmarcar_recordatorio():  # noqa: ANN202
        clienta_id, fecha = _recordatorio_pedido()
        desmarcar(repositorio(), clienta_id=clienta_id, fecha=fecha)
        return _volver_al_recordatorio(clienta_id, fecha, enviado=None)

    # ================================================================ Invitar a volver (Clientas)
    def fila_para_volver(r: ParaVolver, cfg: ConfigSistema, hoy: date, en: str) -> dict:
        mensaje = armar_mensaje_volver(cfg.mensaje_volver, nombre=r.nombre, descuento=cfg.descuento_volver)
        numero, unidad = _hace_cuanto(r.ultimo, hoy)
        telefono = r.clienta.telefono
        return {
            "clienta_id": r.clienta.id, "nombre": r.clienta.nombre_completo,
            "telefono": formatear_telefono_visual(telefono), "ultimo": r.ultimo.isoformat(),
            "ultimo_texto": _dia_en_texto(r.ultimo, hoy), "hace": numero, "hace_unidad": unidad, "mensaje": mensaje,
            "link": generar_link_whatsapp(telefono, mensaje, en=en) if telefono else None,
            "enviada": _dia_y_hora(r.enviada, hoy) if r.enviada else None,
        }

    def mostrar_volver(*, descuento_escrito: str | None = None, mensaje_escrito: str | None = None,
                       errores: dict[str, str] | None = None):  # noqa: ANN202
        cfg, repo, momento = config_vigente(), repositorio(), ahora()
        hoy = momento.date()
        en = _whatsapp_de_esta_compu()
        lista = para_volver(repo, momento)
        filas = [fila_para_volver(r, cfg, hoy, en) for r in lista if r.ignorada is None]
        ignoradas = [fila_para_volver(r, cfg, hoy, en) for r in lista if r.ignorada is not None]
        descuento = cfg.descuento_volver if descuento_escrito is None else descuento_escrito
        mensaje = cfg.mensaje_volver if mensaje_escrito is None else mensaje_escrito
        return render_template(
            "clientas_volver.html", pestana_activa="clientas", filas=filas, ignoradas=ignoradas,
            enviadas=sum(1 for f in filas if f["enviada"]), descuento=descuento,
            descuento_guardado=cfg.descuento_volver,
            mensaje=mensaje, mensaje_original=MENSAJE_VOLVER, mensaje_cambiado=cfg.mensaje_volver != MENSAJE_VOLVER,
            vista_mensaje=armar_mensaje_volver(mensaje, nombre=EJEMPLO_MENSAJE["nombre"], descuento=descuento),
            ejemplo_nombre=EJEMPLO_MENSAJE["nombre"], max_mensaje=MAX_MENSAJE_RECORDATORIO,
            max_descuento=MAX_DESCUENTO, errores=errores or {}, whatsapp_en=en, volver=url_for("clientas_volver"),
        )

    @app.get("/clientas/volver")
    def clientas_volver():  # noqa: ANN202
        """Las que hace más de un mes que no vienen y no tienen turno: mandarles el descuento o ignorarlas."""
        return mostrar_volver()

    def _invitacion_pedida(*, con_ultimo: bool = True) -> tuple[int, date]:
        clienta_id = request.form.get("clienta_id", type=int)
        ultimo = _fecha(request.form.get("ultimo"))
        if clienta_id is None or (con_ultimo and ultimo is None):
            abort(400)
        try:
            obtener_clienta(conexion(), clienta_id)
        except ClientaNoEncontradaError:
            abort(404)
        return clienta_id, ultimo or date.min

    def _responder_invitacion(clienta_id: int, **datos: object):  # noqa: ANN202
        """Desde la pantalla (con JavaScript) responde los datos; sin JavaScript vuelve a la lista."""
        if request.accept_mimetypes.best == "application/json":
            return jsonify(datos)
        return redirect(url_for("clientas_volver", _anchor=f"volver-{clienta_id}"))

    @app.post("/clientas/volver/enviada")
    def marcar_volver():  # noqa: ANN202
        """Al abrir el WhatsApp (o con «Ya se lo mandé»): queda anotado para su último turno."""
        clienta_id, ultimo = _invitacion_pedida()
        momento = ahora()
        cuando = anotar(repositorio(), clienta_id=clienta_id, ultimo=ultimo, estado="enviada", ahora=momento,
                        descuento=config_actual().descuento_volver)
        return _responder_invitacion(clienta_id, enviado=_dia_y_hora(cuando, momento.date()))

    @app.post("/clientas/volver/pendiente")
    def desmarcar_volver():  # noqa: ANN202
        """«Desmarcar» una enviada o «Volver a mostrar» una ignorada."""
        clienta_id, _ = _invitacion_pedida(con_ultimo=False)
        desmarcar_invitacion(repositorio(), clienta_id=clienta_id)
        if request.form.get("de") == "ignoradas":
            flash(f"Listo: {obtener_clienta(conexion(), clienta_id).nombre_completo} volvió a la lista.", "exito")
        return _responder_invitacion(clienta_id, enviado=None)

    @app.post("/clientas/volver/ignorar")
    def ignorar_volver():  # noqa: ANN202
        """Por esta vez: si después viene y pasa otro mes sin volver, aparece de nuevo."""
        clienta_id, ultimo = _invitacion_pedida()
        anotar(repositorio(), clienta_id=clienta_id, ultimo=ultimo, estado="ignorada", ahora=ahora())
        flash(f"Listo: {obtener_clienta(conexion(), clienta_id).nombre_completo} no aparece más por ahora. Si vuelve "
              "a venir y pasa otro mes sin turno, aparece de nuevo.", "exito")
        return redirect(url_for("clientas_volver"))

    @app.post("/clientas/volver/mensaje")
    def guardar_volver():  # noqa: ANN202
        cfg = config_actual()
        descuento_escrito, mensaje_escrito = request.form.get("descuento", ""), request.form.get("mensaje", "")
        errores: dict[str, str] = {}
        descuento = mensaje = ""
        try:
            descuento = leer_descuento(descuento_escrito)
        except DescuentoInvalidoError as exc:
            errores["descuento"] = str(exc)
        try:
            original = request.form.get("accion") == "original"
            mensaje = MENSAJE_VOLVER if original else leer_mensaje_volver(mensaje_escrito)
        except MensajeInvalidoError as exc:
            errores["mensaje"] = str(exc)
        if errores:
            return mostrar_volver(descuento_escrito=descuento_escrito, mensaje_escrito=mensaje_escrito,
                                  errores=errores), 422
        if (descuento, mensaje) == (cfg.descuento_volver, cfg.mensaje_volver):
            flash("Ya estaba así: no cambió nada.", "exito")
        else:
            guardar_config(replace(cfg, descuento_volver=descuento, mensaje_volver=mensaje), ruta_config)
            de_siempre = mensaje == MENSAJE_VOLVER != cfg.mensaje_volver
            flash(f"Listo: se guardó. El descuento es {descuento}."
                  + (" El mensaje volvió a ser el de siempre." if de_siempre else ""), "exito")
        return redirect(url_for("clientas_volver"))

    # ================================================================ Cumpleaños (Clientas)
    def fila_de_cumple(c: Cumple, cfg: ConfigSistema, hoy: date, en: str) -> dict:
        mensaje = armar_mensaje_cumple(cfg.mensaje_cumple, nombre=c.nombre, regalo=cfg.regalo_cumple)
        telefono = c.clienta.telefono
        return {
            "clienta_id": c.clienta.id, "nombre": c.clienta.nombre_completo, "anio": c.fecha.year,
            "telefono": formatear_telefono_visual(telefono), "edad": c.edad, "dia": c.fecha.day,
            "mes": MESES[c.fecha.month - 1][:3], "cuando": _dia_en_texto(c.fecha, hoy), "mensaje": mensaje,
            "link": generar_link_whatsapp(telefono, mensaje, en=en) if telefono else None,
            "saludada": _dia_y_hora(c.saludada, hoy) if c.saludada else None, "es_ayer": c.fecha < hoy,
        }

    def mostrar_cumples(*, regalo_escrito: str | None = None, mensaje_escrito: str | None = None,
                        errores: dict[str, str] | None = None):  # noqa: ANN202
        cfg, momento = config_vigente(), ahora()
        hoy = momento.date()
        en = _whatsapp_de_esta_compu()
        c = cumpleanios(repositorio(), hoy)
        de_hoy = [fila_de_cumple(x, cfg, hoy, en) for x in c.hoy + c.ayer]
        regalo = cfg.regalo_cumple if regalo_escrito is None else regalo_escrito
        mensaje = cfg.mensaje_cumple if mensaje_escrito is None else mensaje_escrito
        return render_template(
            "clientas_cumples.html", pestana_activa="clientas", filas=de_hoy, hoy_iso=hoy.isoformat(),
            saludadas=sum(1 for f in de_hoy if f["saludada"]),
            proximos=[fila_de_cumple(x, cfg, hoy, en) for x in c.proximos], sin_cargar=c.sin_cargar,
            regalo=regalo, regalo_guardado=cfg.regalo_cumple, mensaje=mensaje, mensaje_original=MENSAJE_CUMPLE,
            mensaje_cambiado=cfg.mensaje_cumple != MENSAJE_CUMPLE,
            vista_mensaje=armar_mensaje_cumple(mensaje, nombre=EJEMPLO_MENSAJE["nombre"], regalo=regalo),
            ejemplo_nombre=EJEMPLO_MENSAJE["nombre"], max_mensaje=MAX_MENSAJE_RECORDATORIO, max_regalo=MAX_REGALO,
            errores=errores or {}, whatsapp_en=en, volver=url_for("cumples"),
        )

    @app.get("/clientas/cumples")
    def cumples():  # noqa: ANN202
        """Las que cumplen hoy (y las de ayer sin saludar), para saludarlas con el regalo, y los próximos."""
        return mostrar_cumples()

    def _saludo_pedido() -> tuple[int, int]:
        clienta_id = request.form.get("clienta_id", type=int)
        anio = request.form.get("anio", type=int)
        if clienta_id is None or anio is None:
            abort(400)
        try:
            obtener_clienta(conexion(), clienta_id)
        except ClientaNoEncontradaError:
            abort(404)
        return clienta_id, anio

    def _responder_saludo(clienta_id: int, **datos: object):  # noqa: ANN202
        if request.accept_mimetypes.best == "application/json":
            return jsonify(datos)
        return redirect(url_for("cumples", _anchor=f"cumple-{clienta_id}"))

    @app.post("/clientas/cumples/saludada")
    def marcar_cumple():  # noqa: ANN202
        """Al abrir el WhatsApp (o con «Ya se lo mandé»): queda anotado por ese año."""
        clienta_id, anio = _saludo_pedido()
        momento = ahora()
        enviado = marcar_saludo(repositorio(), clienta_id=clienta_id, anio=anio, ahora=momento)
        return _responder_saludo(clienta_id, enviado=_dia_y_hora(enviado, momento.date()))

    @app.post("/clientas/cumples/pendiente")
    def desmarcar_cumple():  # noqa: ANN202
        clienta_id, anio = _saludo_pedido()
        desmarcar_saludo(repositorio(), clienta_id=clienta_id, anio=anio)
        return _responder_saludo(clienta_id, enviado=None)

    @app.post("/clientas/cumples/mensaje")
    def guardar_cumples():  # noqa: ANN202
        cfg = config_actual()
        regalo_escrito, mensaje_escrito = request.form.get("regalo", ""), request.form.get("mensaje", "")
        errores: dict[str, str] = {}
        regalo = mensaje = ""
        try:
            regalo = leer_regalo(regalo_escrito)
        except RegaloInvalidoError as exc:
            errores["regalo"] = str(exc)
        try:
            original = request.form.get("accion") == "original"
            mensaje = MENSAJE_CUMPLE if original else leer_mensaje_cumple(mensaje_escrito)
        except MensajeInvalidoError as exc:
            errores["mensaje"] = str(exc)
        if errores:
            return mostrar_cumples(regalo_escrito=regalo_escrito, mensaje_escrito=mensaje_escrito,
                                   errores=errores), 422
        if (regalo, mensaje) == (cfg.regalo_cumple, cfg.mensaje_cumple):
            flash("Ya estaba así: no cambió nada.", "exito")
        else:
            guardar_config(replace(cfg, regalo_cumple=regalo, mensaje_cumple=mensaje), ruta_config)
            de_siempre = mensaje == MENSAJE_CUMPLE != cfg.mensaje_cumple
            flash(f"Listo: se guardó. El regalo es {regalo}."
                  + (" El mensaje volvió a ser el de siempre." if de_siempre else ""), "exito")
        return redirect(url_for("cumples"))

    # ================================================================ Nosotras (RF7)
    def repositorio() -> Repositorio:
        return Repositorio(conexion(), config.zona_horaria)

    def ahora() -> datetime:
        return datetime.now(config.zona_horaria).replace(microsecond=0)

    def config_actual() -> ConfigSistema:
        if ruta_config is None:
            abort(404)
        try:
            return cargar_config(ruta_config)
        except ConfigError as exc:
            abort(500, description=f"config.json tiene un error: {exc}")

    def buscar_empleada(empleada_id: int) -> tuple[ConfigSistema, Empleada]:
        cfg = config_actual()
        empleada = next((e for e in cfg.empleadas if e.id == empleada_id), None)
        if empleada is None:
            abort(404)
        return cfg, empleada

    def avisar_por_mail(asunto: str, cambio: str) -> str:
        """Lo cambiado en Avanzados va por mail al mail del calendario: se manda ya y, si no sale, lo reintenta
        la sincronización. Devuelve qué agregar al mensaje en pantalla."""
        repo, momento = repositorio(), ahora()
        correo_id = encolar(repo, asunto, cuerpo_del_mail(cambio, momento), momento, reservado=RESERVA_CORREO)
        r = mandar_pendientes(repo, config_vigente(), fabrica_correo, momento, solo=[correo_id])
        if r.enviados:
            return f" Te mandé un mail a {r.para} con el cambio."
        return f" El mail con el cambio todavía no salió: {r.error}" if r.error else ""

    def avisar_y_sincronizar(cfg: ConfigSistema) -> None:
        pedir_sincronizacion(repositorio(), ahora())
        if cfg.modo_solo_lectura:
            flash("El sistema está en modo solo lectura (config.json): los LIBRE del Calendar se van a "
                  "actualizar recién cuando se desactive.", "aviso")

    def filas_del_horario(cfg: ConfigSistema, escrito: dict | None = None) -> tuple[list[dict], bool]:
        """Una fila por día para el formulario del horario del local (lo guardado o lo sugerido)."""
        sin_cargar = cfg.horario_local is None
        horario = horario_sugerido(cfg) if sin_cargar else cfg.horario_local
        filas = []
        for i, nombre in enumerate(DIAS):
            h = horario.get(i)
            if escrito is not None:
                abre, cierra, ultimo, no_abre = escrito[i]
            else:
                abre, cierra, ultimo = (texto_hora(h.abre), texto_hora(h.cierra), texto_hora(h.ultimo_turno)) if h else ("", "", "")
                no_abre = h is None
            filas.append({"i": i, "nombre": nombre, "corto": DIAS_CORTOS[i], "abre": abre or "", "cierra": cierra or "",
                          "ultimo": ultimo or "", "no_abre": no_abre})
        return filas, sin_cargar

    def _fondos_de_empleadas(cfg: ConfigSistema) -> dict[int, str]:
        colores, _ = colores_disponibles(repositorio(), leer_colores, ahora())
        por_id = {c.id: c for c in colores}
        return {e.id: _fondo_seguro(por_id[e.color_id].fondo) if e.color_id in por_id else COLOR_DESCONOCIDO
                for e in cfg.empleadas}

    def _cambios_de(cfg: ConfigSistema, e: Empleada, hoy: date) -> list[dict]:
        """Lo que viene distinto en su horario: otro horario un día, uno nuevo desde una fecha, días sin trabajar."""
        cambios = []
        for c in e.al_dia(hoy).cambios_de_horario:  # los que vienen y los que corren por un tiempo
            if c.desde > hoy:
                titulo = (f"Del {dia_corto(c.desde)} al {dia_corto(c.hasta)}" if c.hasta
                          else f"Desde el {dia_corto(c.desde)}")
                nota = "después vuelve el de antes" if c.hasta else "hasta nuevo aviso"
                semana = resumen_semana(c.horarios_por_dia)
            else:  # ya empezó: es el de arriba, hasta esa fecha
                titulo, nota, semana = f"Hasta el {dia_corto(c.hasta)}", "el de arriba; después vuelve el de antes", None
            cambios.append({
                "orden": (c.desde, 0), "tipo": "desde", "titulo": titulo, "nota": nota, "semana": semana,
                "editar": url_for("cambiar_horario", empleada_id=e.id, desde=c.desde.isoformat()),
                "quitar": url_for("quitar_cambio_de_horario_ruta", empleada_id=e.id, fecha=c.desde.isoformat()),
            })
        for d in e.dias_especiales:
            if d.fecha >= hoy:
                cambios.append({
                    "orden": (d.fecha, 1), "tipo": "dia", "titulo": _mayuscula(dia_corto(d.fecha)),
                    "texto": texto_franjas(d.franjas), "motivo": d.motivo,
                    "editar": url_for("cambiar_horario", empleada_id=e.id, dia=d.fecha.isoformat()),
                    "quitar": url_for("quitar_dia_especial_ruta", empleada_id=e.id, fecha=d.fecha.isoformat()),
                })
        for d in cfg.dias_cerrados:
            if d.empleada_id == e.id and d.hasta >= hoy:
                cambios.append({
                    "orden": (d.desde, 2), "tipo": "libre", "titulo": f"No trabaja {describir_dias(d.desde, d.hasta)}",
                    "motivo": d.motivo, "empezo": d.desde < hoy,
                    "quitar": url_for("quitar_dia_cerrado", dia_id=d.id, volver="empleadas"),
                })
        return sorted(cambios, key=lambda c: c["orden"])

    def mostrar_nosotras():  # noqa: ANN202
        cfg = config_actual()
        repo = repositorio()
        hoy = ahora().date()
        colores, _ = colores_disponibles(repo, leer_colores, ahora())
        por_id = {c.id: c for c in colores}
        empleadas = []
        for e in cfg.empleadas:
            de_sus_turnos = colores_de_sus_turnos(repo, e)
            otro_color = None
            if de_sus_turnos and de_sus_turnos[0][0] != e.color_id:
                sugerido = por_id.get(de_sus_turnos[0][0])
                otro_color = (sugerido and nombre_de_color(sugerido)) or "otro color"
            empleadas.append({
                "empleada": e,
                "fondo": _fondo_seguro(por_id[e.color_id].fondo) if e.color_id in por_id else COLOR_DESCONOCIDO,
                "horario": resumen_horario(e, hoy),
                "bloque": BLOQUES.get(e.bloque_habitual_min, f"{e.bloque_habitual_min} min"),
                "otro_color": otro_color,
                "cambios": _cambios_de(cfg, e, hoy),
            })
        return render_template("nosotras.html", pestana_activa="nosotras", subpestana="empleadas", empleadas=empleadas,
                               resaltar=request.args.get("resaltar", type=int),
                               de_ejemplo=empleadas_de_ejemplo(cfg.empleadas),
                               falta_horario_local=cfg.horario_local is None)

    def mostrar_avanzados(*, escrito: dict | None = None, errores: dict | None = None,
                          cerrado_escrito: dict | None = None, errores_cerrado: dict | None = None,
                          bloqueo_escrito: dict | None = None, errores_bloqueo: dict | None = None,
                          mensaje_escrito: str | None = None, error_mensaje: str | None = None):  # noqa: ANN202
        cfg = config_actual()
        filas, sin_cargar = filas_del_horario(cfg, escrito)
        hoy = ahora().date()
        fondos = _fondos_de_empleadas(cfg)
        nombres = {e.id: e.nombre for e in cfg.empleadas}
        cerrados = [{
            "id": d.id, "cuando": describir_dias(d.desde, d.hasta), "motivo": d.motivo, "feriado": d.feriado,
            "desde": d.desde, "dia_corto": _DIAS_CHICOS[d.desde.weekday()], "dia_num": d.desde.day,
            "empezo": d.desde < hoy, "de_una": d.empleada_id is not None,
            "quien": "Todo el local" if d.empleada_id is None else nombres.get(d.empleada_id, "Empleada borrada"),
            "fondo": fondos.get(d.empleada_id) if d.empleada_id is not None else None,
        } for d in cfg.dias_cerrados if d.hasta >= hoy]
        quienes = [{"valor": "local", "nombre": "Todo el local", "fondo": None}] + [
            {"valor": str(e.id), "nombre": e.nombre, "fondo": fondos[e.id]} for e in cfg.empleadas]
        pendientes = sin_mandar(repositorio())
        manana = hoy + timedelta(days=1)
        momento = ahora()
        bloqueos_horas = [{
            "id": b.bloqueo.id, "titulo": b.titulo,
            "quien": nombres.get(b.bloqueo.empleada_id, "Empleada borrada") if b.bloqueo.empleada_id is not None
            else "Todo el local",
            "fondo": fondos.get(b.bloqueo.empleada_id) if b.bloqueo.empleada_id is not None else None,
            "cuando": describir_horas(b.bloqueo.inicio, b.bloqueo.fin, cfg.zona_horaria),
            "dia": b.bloqueo.inicio.astimezone(cfg.zona_horaria).date(),
            "dia_corto": _DIAS_CHICOS[b.bloqueo.inicio.astimezone(cfg.zona_horaria).weekday()],
            "dia_num": b.bloqueo.inicio.astimezone(cfg.zona_horaria).day,
            "empezo": b.bloqueo.inicio <= momento, "con_evento": bool(b.bloqueo.evento_google_id),
        } for b in repositorio().bloqueos_entre(momento, momento + timedelta(days=400))
            if es_bloqueo_de_horas(b.bloqueo, cfg.zona_horaria)]
        sin_trabajar = sorted(
            [dict(c, tipo="dia", orden=(c["desde"], 0)) for c in cerrados]
            + [dict(h, tipo="horas", orden=(h["dia"], 1)) for h in bloqueos_horas], key=lambda x: x["orden"])
        if bloqueo_escrito:
            sin = {"cuanto": "horas", "quien": bloqueo_escrito.get("quien", ""), "desde": bloqueo_escrito.get("fecha", ""),
                   "hasta": "", "hora_desde": bloqueo_escrito.get("desde", ""), "hora_hasta": bloqueo_escrito.get("hasta", ""),
                   "motivo": bloqueo_escrito.get("motivo", ""), "tipo": ""}
            errores_sin = {("desde" if k == "fecha" else k): v for k, v in (errores_bloqueo or {}).items()}
        else:
            sin = dict({"cuanto": "dia", "hora_desde": "", "hora_hasta": ""}, **(cerrado_escrito or {}))
            errores_sin = dict(errores_cerrado or {})
        return render_template("nosotras_avanzados.html", pestana_activa="nosotras", subpestana="avanzados",
                               mensaje=cfg.mensaje_recordatorio if mensaje_escrito is None else mensaje_escrito,
                               mensaje_original=MENSAJE_RECORDATORIO, error_mensaje=error_mensaje,
                               max_mensaje=MAX_MENSAJE_RECORDATORIO,
                               mensaje_cambiado=cfg.mensaje_recordatorio != MENSAJE_RECORDATORIO,
                               ejemplo=dict(EJEMPLO_MENSAJE, dia=texto_del_dia(manana, hoy)),
                               vista_mensaje=armar_mensaje(cfg.mensaje_recordatorio if mensaje_escrito is None
                                                           else mensaje_escrito, fecha=manana, hoy=hoy,
                                                           **EJEMPLO_MENSAJE),
                               horario=filas, horario_sin_cargar=sin_cargar, errores_horario=errores or {},
                               dias_cerrados=cerrados, hoy=hoy.isoformat(), quienes=quienes,
                               mail_para=mail_del_calendario(cfg), mails_sin_mandar=len(pendientes),
                               error_mail=next((c.ultimo_error for c in reversed(pendientes) if c.ultimo_error), None),
                               sin_trabajar=sin_trabajar, sin=sin, errores_sin=errores_sin,
                               resumen_por_mail=cfg.resumen_por_mail, resumen_con_clave=bool(cfg.clave_resumen))

    @app.get("/nosotras")
    def lista_empleadas():  # noqa: ANN202
        return mostrar_nosotras()

    @app.get("/nosotras/avanzados")
    def nosotras_avanzados():  # noqa: ANN202
        return mostrar_avanzados()

    # ================================================================ Resumen (Nosotras → Avanzados, con contraseña)
    def resumen_abierto(cfg: ConfigSistema) -> bool:
        """Se abrió con su contraseña hace menos de 20 minutos (y no se cambió la contraseña desde entonces)."""
        hasta = session.get("resumen_hasta")
        return (bool(cfg.clave_resumen) and session.get("resumen_clave") == _huella(cfg.clave_resumen)
                and isinstance(hasta, (int, float)) and ahora().timestamp() < hasta)

    def abrir_resumen(cfg: ConfigSistema) -> None:
        session["resumen_clave"] = _huella(cfg.clave_resumen)
        session["resumen_hasta"] = (ahora() + ABIERTO_RESUMEN).timestamp()

    def pantalla_resumen(modo: str, status: int = 200, **datos: Any):  # noqa: ANN202
        return render_template("nosotras_resumen.html", pestana_activa="nosotras", subpestana="avanzados", modo=modo,
                               min_clave=MIN_CLAVE_RESUMEN, **datos), status

    def periodo_pedido() -> res.Periodo:
        tipo = "mes" if request.values.get("ver") == "mes" else "semana"
        try:
            fecha = date.fromisoformat(request.values.get("fecha", ""))
        except ValueError:
            fecha = ahora().date()
        return res.periodo(tipo, fecha)

    def primer_dia_con_datos(cfg: ConfigSistema) -> date:
        fila = conexion().execute("SELECT MIN(inicio) FROM turnos WHERE estado = 'activo'").fetchone()
        primero = datetime.fromisoformat(fila[0]).astimezone(cfg.zona_horaria).date() if fila and fila[0] else None
        return min(cfg.fecha_implementacion, primero) if primero else cfg.fecha_implementacion

    def destino_del_resumen(cfg: ConfigSistema) -> str | None:
        return cfg.mail_resumen or mail_del_calendario(cfg)

    def estado_del_mail_semanal(cfg: ConfigSistema, hoy: date) -> dict[str, str] | None:
        """Cómo salió el último resumen automático (o por qué no)."""
        mandado = res.leer_mandado(repositorio())
        if not mandado or mandado.get("primera_vez"):
            return None
        sabado = date.fromisoformat(mandado["sabado"])
        if mandado.get("error"):
            return {"tipo": "error", "texto": f"El del sábado {sabado.day}/{sabado.month} no se pudo armar. "
                                              "Mandalo a mano con el botón de arriba."}
        if "correo" not in mandado:
            return None
        try:
            c = obtener_correo(repositorio(), int(mandado["correo"]))
        except (TypeError, ValueError, KeyError):  # se borró de la base: no se muestra nada
            return None
        if c.enviado is not None:
            return {"tipo": "ok", "texto": f"El último salió {res.cuando(c.enviado, hoy)} a {c.para}."}
        return {"tipo": "error", "texto": f"El del sábado {sabado.day}/{sabado.month} todavía no salió."
                                          + (f" {c.ultimo_error}" if c.ultimo_error else " Se reintenta solo.")}

    def mostrar_resumen(*, errores_opciones: dict | None = None, escrito: dict | None = None,
                        errores_clave: dict | None = None):  # noqa: ANN202
        cfg = config_actual()
        abrir_resumen(cfg)  # cada vez que se usa, 20 minutos más
        p = periodo_pedido()
        momento = ahora()
        hoy = momento.date()
        repo = repositorio()
        colores_disponibles(repo, leer_colores, momento)  # los colores de la agenda, al día
        r = res.armar_resumen(repo, cfg, p, momento)
        serie = res.tendencia(repo, cfg, p, momento)
        anterior, siguiente = p.anterior(), p.siguiente()
        maximo_empleada = max((e.turnos for e in r.por_empleada), default=0) or 1
        maximo_serie = max((x.turnos for x in serie), default=0) or 1
        desde_h = min((f.desde.hour for d in r.dias for f in d.franjas), default=9)
        hasta_h = max((f.hasta.hour + (1 if f.hasta.minute else 0) for d in r.dias for f in d.franjas), default=19)
        while hasta_h - desde_h < 6:
            desde_h, hasta_h = max(0, desde_h - 1), min(24, hasta_h + 1)

        def pos(t) -> float:  # noqa: ANN001 - % del ancho de la franja horaria
            return round(100 * ((t.hour + t.minute / 60) - desde_h) / (hasta_h - desde_h), 2)

        dias = [{"titulo": f"{res.DIAS_CORTOS[d.fecha.weekday()].capitalize()} {d.fecha.day}/{d.fecha.month}",
                 "turnos": d.turnos, "franjas": [{
                     "empleada": f.empleada, "texto": f"{res.hora(f.desde)} a {res.hora(f.hasta)}",
                     "color": r.color(f.empleada),
                     "turnos": f.turnos, "izq": pos(f.desde), "ancho": max(pos(f.hasta) - pos(f.desde), 1.5)}
                     for f in d.franjas]} for d in r.dias]
        horas_escala = [{"hora": h, "izq": round(100 * (h - desde_h) / (hasta_h - desde_h), 2)}
                        for h in range(desde_h, hasta_h + 1, 1 if hasta_h - desde_h <= 8 else 2)]
        opciones = escrito or {"por_mail": cfg.resumen_por_mail, "mail": cfg.mail_resumen}
        return pantalla_resumen(
            "ver", 422 if (errores_opciones or errores_clave) else 200, r=r, p=p, serie=serie,
            anterior=anterior if anterior.hasta >= primer_dia_con_datos(cfg) else None,
            siguiente=siguiente if siguiente.desde <= hoy else None,
            hoy_periodo=res.periodo(p.tipo, hoy), maximo_empleada=maximo_empleada, maximo_serie=maximo_serie,
            dias=dias, horas_escala=horas_escala,
            destino=destino_del_resumen(cfg), por_mail=cfg.resumen_por_mail, opciones=opciones,
            mail_calendario=mail_del_calendario(cfg), fecha_cambio=min(p.hasta, hoy).isoformat(),
            errores_opciones=errores_opciones or {}, errores_clave=errores_clave or {},
            mail_semanal=estado_del_mail_semanal(cfg, hoy), max_mail=MAX_MAIL_RESUMEN)

    @app.get("/nosotras/resumen")
    def ver_resumen():  # noqa: ANN202
        cfg = config_actual()
        if not cfg.clave_resumen:
            return pantalla_resumen("crear")
        if not resumen_abierto(cfg):
            return pantalla_resumen("entrar")
        return mostrar_resumen()

    @app.post("/nosotras/resumen/crear")
    def crear_clave_resumen():  # noqa: ANN202
        cfg = config_actual()
        if cfg.clave_resumen:  # ya tiene: se cambia desde adentro, con la de antes
            return redirect(url_for("ver_resumen"))
        clave, repetida = request.form.get("clave", ""), request.form.get("repetir", "")
        error = _problema_de_clave(clave, repetida, cfg)
        if error:
            return pantalla_resumen("crear", 422, errores=error)
        cfg = replace(cfg, clave_resumen=generate_password_hash(clave, method="pbkdf2:sha256"))
        guardar_config(cfg, ruta_config)
        abrir_resumen(cfg)
        flash("Listo: quedó guardada la contraseña del resumen. Pedila cada vez que entres acá.", "exito")
        return redirect(url_for("ver_resumen"))

    @app.post("/nosotras/resumen/entrar")
    def entrar_resumen():  # noqa: ANN202
        cfg = config_actual()
        if not cfg.clave_resumen:
            return redirect(url_for("ver_resumen"))
        if not _clave_correcta(cfg.clave_resumen, request.form.get("clave", "")):
            return pantalla_resumen("entrar", 401, error="Contraseña incorrecta.")
        abrir_resumen(cfg)
        return redirect(url_for("ver_resumen"))

    @app.post("/nosotras/resumen/cerrar")
    def cerrar_resumen():  # noqa: ANN202
        session.pop("resumen_hasta", None)
        session.pop("resumen_clave", None)
        flash("Listo: el resumen quedó cerrado. Para verlo de nuevo hay que poner la contraseña.", "exito")
        return redirect(url_for("nosotras_avanzados"))

    def resumen_cerrado():  # noqa: ANN202
        """Si no está abierto, a poner la contraseña (y None si está abierto)."""
        cfg = config_actual()
        if resumen_abierto(cfg):
            return None
        if request.method == "POST":
            flash("Pasaron 20 minutos: volvé a poner la contraseña del resumen.", "aviso")
        return redirect(url_for("ver_resumen"))

    @app.get("/nosotras/resumen/pdf")
    def pdf_resumen():  # noqa: ANN202
        if (cerrado := resumen_cerrado()) is not None:
            return cerrado
        cfg, p, momento = config_actual(), periodo_pedido(), ahora()
        repo = repositorio()
        colores_disponibles(repo, leer_colores, momento)
        pdf = armar_pdf(res.armar_resumen(repo, cfg, p, momento), res.tendencia(repo, cfg, p, momento))
        return send_file(io.BytesIO(pdf), mimetype="application/pdf", download_name=res.nombre_del_pdf(p),
                         as_attachment=False, max_age=0)

    @app.post("/nosotras/resumen/mandar")
    def mandar_resumen():  # noqa: ANN202
        if (cerrado := resumen_cerrado()) is not None:
            return cerrado
        cfg, p, momento = config_actual(), periodo_pedido(), ahora()
        repo = repositorio()
        colores_disponibles(repo, leer_colores, momento)
        correo_id = res.encolar_resumen(repo, cfg, p, momento, reservado=RESERVA_CORREO, automatico=False)
        r = mandar_pendientes(repo, config_vigente(), fabrica_correo, momento, solo=[correo_id])
        volver = redirect(url_for("ver_resumen", ver=p.tipo, fecha=p.desde.isoformat()))
        if r.enviados:
            flash(f"Listo: te mandé el resumen a {r.para}, con el PDF.", "exito")
        else:
            flash(f"El mail todavía no salió: {r.error or 'se reintenta solo.'}", "aviso")
        return volver

    @app.post("/nosotras/resumen/opciones")
    def opciones_resumen():  # noqa: ANN202
        if (cerrado := resumen_cerrado()) is not None:
            return cerrado
        cfg = config_actual()
        por_mail = request.form.get("por_mail") == "1"
        mail = " ".join(request.form.get("mail", "").split())
        if mail and (len(mail) > MAX_MAIL_RESUMEN or not es_mail(mail)):
            return mostrar_resumen(errores_opciones={"mail": "Revisá el mail (por ejemplo, alguien@gmail.com)."},
                                   escrito={"por_mail": por_mail, "mail": mail})
        if (por_mail, mail) == (cfg.resumen_por_mail, cfg.mail_resumen):
            flash("Ya estaba así: no cambió nada.", "exito")
        else:
            guardar_config(replace(cfg, resumen_por_mail=por_mail, mail_resumen=mail), ruta_config)
            destino = mail or mail_del_calendario(cfg) or "la cuenta de Google del sistema"
            flash(f"Listo: cada sábado llega a {destino}." if por_mail
                  else "Listo: el resumen ya no llega por mail (se sigue viendo acá).", "exito")
        return redirect(url_for("ver_resumen", _anchor="mail-resumen"))

    @app.post("/nosotras/resumen/clave")
    def cambiar_clave_resumen():  # noqa: ANN202
        if (cerrado := resumen_cerrado()) is not None:
            return cerrado
        cfg = config_actual()
        f = request.form
        if not _clave_correcta(cfg.clave_resumen, f.get("actual", "")):
            return mostrar_resumen(errores_clave={"actual": "No es la contraseña de ahora."})
        error = _problema_de_clave(f.get("clave", ""), f.get("repetir", ""), cfg)
        if error:
            return mostrar_resumen(errores_clave=error)
        cfg = replace(cfg, clave_resumen=generate_password_hash(f.get("clave", ""), method="pbkdf2:sha256"))
        guardar_config(cfg, ruta_config)
        abrir_resumen(cfg)
        flash("Listo: cambió la contraseña del resumen.", "exito")
        return redirect(url_for("ver_resumen"))

    @app.post("/nosotras/horario")
    def guardar_horario_local():  # noqa: ANN202
        f = request.form
        escrito = {i: (f.get(f"abre_{i}"), f.get(f"cierra_{i}"), f.get(f"ultimo_{i}"), f.get(f"no_abre_{i}") == "1")
                   for i in range(7)}
        try:
            horario = leer_horario_local(escrito)
        except DatosLocalInvalidosError as exc:
            return mostrar_avanzados(escrito=escrito, errores=exc.errores), 422
        antes = cargar_config(ruta_config).horario_local
        cfg = replace(cargar_config(ruta_config), horario_local=horario)
        guardar_config(cfg, ruta_config)
        texto = "Listo: quedó guardado el horario del local. Fuera de ese horario se agenda como sobreturno."
        momento = ahora()
        fuera = turnos_fuera_del_horario(repositorio(), cfg, momento, momento + timedelta(weeks=26))
        ojo = ""
        if fuera:
            g = fuera[0]
            ojo = (f" Ojo: hay {len(fuera)} turno{'s' if len(fuera) > 1 else ''} ya agendado{'s' if len(fuera) > 1 else ''} "
                   f"fuera de ese horario (por ejemplo «{g.titulo}», {_cuando(g.turno.inicio, g.turno.fin)}): no se tocan.")
        cambios = cambios_del_horario_local(antes, horario)
        if cambios:  # si se guardó igual que estaba, no hace falta el mail
            titulo = "Se guardó el horario del local:" if antes is None else "Cambió el horario del local:"
            ojo += avisar_por_mail("Turnos: " + ("se guardó" if antes is None else "cambió") + " el horario del local",
                                   "\n".join([titulo, *cambios]) + ("\n\n" + ojo.strip() if ojo else ""))
        flash(texto + ojo, "exito")
        avisar_y_sincronizar(cfg)  # los LIBRE se acomodan al horario nuevo
        return redirect(url_for("nosotras_avanzados", _anchor="horario-local"))

    # ---------------------------------------------------------------- mensaje de los recordatorios (RF21)
    @app.post("/nosotras/mensaje-recordatorio")
    def guardar_mensaje_recordatorio():  # noqa: ANN202
        cfg = config_actual()
        escrito = request.form.get("mensaje", "")
        try:
            texto = MENSAJE_RECORDATORIO if request.form.get("accion") == "original" else leer_mensaje(escrito)
        except MensajeInvalidoError as exc:
            return mostrar_avanzados(mensaje_escrito=escrito, error_mensaje=str(exc)), 422
        volver = redirect(url_for("nosotras_avanzados", _anchor="mensaje-recordatorio"))
        antes = cfg.mensaje_recordatorio
        if texto == antes:
            flash("El mensaje ya estaba así: no cambió nada.", "seccion-exito")
            return volver
        guardar_config(replace(cfg, mensaje_recordatorio=texto), ruta_config)
        hoy = ahora().date()
        ejemplo = armar_mensaje(texto, fecha=hoy + timedelta(days=1), hoy=hoy, **EJEMPLO_MENSAJE)
        aviso = avisar_por_mail(
            "Turnos: cambió el mensaje de los recordatorios",
            f"Cambió el mensaje de los recordatorios por WhatsApp.\n\nAntes:\n{antes}\n\nAhora:\n{texto}\n\n"
            f"Por ejemplo, a {EJEMPLO_MENSAJE['nombre']} le llega:\n{ejemplo}",
        )
        original = " Volvió a ser el de siempre." if texto == MENSAJE_RECORDATORIO else ""
        flash("Listo: se guardó el mensaje de los recordatorios." + original + aviso, "seccion-exito")
        return volver

    # ---------------------------------------------------------------- feriados y días sin trabajar
    def agregar_dias_sin_trabajar(quienes: list[Empleada | None], *, desde: date, hasta: date, motivo: str,
                                  feriado: bool) -> tuple[list[DiaCerrado], str | None]:
        """Crea en el Calendar el evento de todo el día del local (None) o de cada una, y lo guarda en config.json.

        Si el Calendar falla a mitad de camino, queda guardado lo que sí se creó y se devuelve el error.
        """
        creados: list[DiaCerrado] = []
        error = None
        try:
            cliente = cliente_google()
            if cliente is None:
                raise NoSePuedeAgendar("No hay conexión con Google Calendar configurada.")
            for emp in quienes:
                titulo = titulo_dia_cerrado(feriado, motivo, emp)
                with _Google("no se agregó"):
                    evento = cliente.crear_evento_dia_completo(titulo, desde, hasta,
                                                               color_id=emp.color_id if emp else None)
                creados.append(DiaCerrado(id=nuevo_id_evento()[:10], desde=desde, hasta=hasta, motivo=motivo,
                                          feriado=feriado and emp is None, evento_google_id=evento.id,
                                          empleada_id=emp.id if emp else None))
        except NoSePuedeAgendar as exc:
            error = str(exc)
        if creados:
            cfg = cargar_config(ruta_config)
            cfg = replace(cfg, dias_cerrados=tuple(sorted((*cfg.dias_cerrados, *creados), key=lambda d: (d.desde, d.hasta))))
            guardar_config(cfg, ruta_config)
            # Si alguna tenía otro horario cargado esos días, ya no corre: no trabaja.
            sacar_dias_especiales(ruta_config, repositorio(), empleada_ids=[d.empleada_id for d in creados if d.empleada_id],
                                  desde=desde, hasta=hasta, ahora=ahora())
            avisar_y_sincronizar(cfg)
        return creados, error

    def texto_dias_sin_trabajar(quienes: list[Empleada], desde: date, hasta: date, motivo: str) -> str:
        """«Listo: Juli no trabaja el jue 24/12. En el Calendar aparece «NO DISPONIBLE - Navidad - Juli».» y sus turnos."""
        tz = config_vigente().zona_horaria
        momento = ahora()
        en_el_rango = [g for g in repositorio().turnos_entre(datetime.combine(desde, datetime.min.time(), tzinfo=tz),
                                                             datetime.combine(hasta + timedelta(days=1), datetime.min.time(), tzinfo=tz))
                       if g.turno.fin > momento]
        dias = describir_dias(desde, hasta)
        if len(quienes) == 1:
            texto = (f"Listo: {quienes[0].nombre} no trabaja {dias}. En el Calendar aparece "
                     f"«{titulo_dia_cerrado(False, motivo, quienes[0])}».")
        else:
            texto = f"Listo: {_juntar(e.nombre for e in quienes)} no trabajan {dias}. En el Calendar aparece «NO DISPONIBLE» de cada una."
        suyos = [g for g in en_el_rango if any(g.turno.afecta_a_empleada(e.id) for e in quienes)]
        if suyos:
            n = len(suyos)
            texto += (f" Ojo: {'ese día' if desde == hasta else 'esos días'} ya hay {n} turno{'s' if n > 1 else ''} "
                      f"suyo{'s' if n > 1 else ''}: no se borra{'n' if n > 1 else ''} y queda{'n' if n > 1 else ''} en Verificación.")
        return texto

    @app.post("/nosotras/cerrados")
    def agregar_dia_cerrado():  # noqa: ANN202
        return _cargar_dia_cerrado(request.form)

    @app.post("/nosotras/sin-trabajar")
    def agregar_sin_trabajar():  # noqa: ANN202
        """El formulario único de Avanzados: «Todo el día» o «Unas horas» (mismo camino que las dos rutas de antes)."""
        f = request.form
        if f.get("cuanto") == "horas":
            return _cargar_bloqueo_horas({"quien": f.get("quien", ""), "fecha": f.get("desde", ""),
                                          "desde": f.get("hora_desde", ""), "hasta": f.get("hora_hasta", ""),
                                          "motivo": f.get("motivo", "")})
        return _cargar_dia_cerrado(f)

    def _cargar_dia_cerrado(f):  # noqa: ANN001, ANN202
        escrito = {k: f.get(k, "") for k in ("desde", "hasta", "motivo", "tipo", "quien")}
        cfg = cargar_config(ruta_config)
        quien = next((e for e in cfg.empleadas if str(e.id) == escrito["quien"]), None)
        if quien is None and escrito["quien"] not in ("local", ""):
            return mostrar_avanzados(cerrado_escrito=escrito, errores_cerrado={"quien": "Elegí quién no trabaja."}), 422
        try:
            desde, hasta, motivo = leer_dia_cerrado(desde=_fecha(escrito["desde"]), hasta=_fecha(escrito["hasta"]),
                                                    motivo=escrito["motivo"], hoy=ahora().date(),
                                                    existentes=cfg.dias_cerrados, empleada=quien,
                                                    empleadas=cfg.empleadas)
        except DatosLocalInvalidosError as exc:
            return mostrar_avanzados(cerrado_escrito=escrito, errores_cerrado=exc.errores), 422
        feriado = quien is None and escrito["tipo"] != "cerrado"
        creados, error = agregar_dias_sin_trabajar([quien], desde=desde, hasta=hasta, motivo=motivo, feriado=feriado)
        if error:
            flash(error, "error")
            return redirect(url_for("nosotras_avanzados"))
        entre_parentesis = f" ({motivo})" if motivo else ""
        if quien is not None:
            texto = texto_dias_sin_trabajar([quien], desde, hasta, motivo)
            asunto = f"Turnos: {quien.nombre} no trabaja {describir_dias(desde, hasta)}{entre_parentesis}"
        else:
            tz = cfg.zona_horaria
            ya = repositorio().turnos_entre(datetime.combine(desde, datetime.min.time(), tzinfo=tz),
                                            datetime.combine(hasta + timedelta(days=1), datetime.min.time(), tzinfo=tz))
            texto = (f"Listo: {describir_dias(desde, hasta)} el local no trabaja. En el Calendar aparece "
                     f"«{titulo_dia_cerrado(feriado, motivo)}».")
            if ya:
                texto += (f" Ojo: {'ese día' if desde == hasta else 'esos días'} ya hay {len(ya)} turno{'s' if len(ya) > 1 else ''}: "
                          "no se borran y quedan en Verificación.")
            asunto = f"Turnos: el local no trabaja {describir_dias(desde, hasta)}{entre_parentesis}"
        flash(texto + avisar_por_mail(asunto, _para_el_mail(texto)), "exito")
        return redirect(url_for("nosotras_avanzados"))

    @app.post("/nosotras/cerrados/<dia_id>/quitar")
    def quitar_dia_cerrado(dia_id: str):  # noqa: ANN202
        """Saca un feriado o día sin trabajar. Si ya empezó, lo acorta hasta ayer: lo que pasó no se borra (RNF9)."""
        cfg = cargar_config(ruta_config)
        d = next((x for x in cfg.dias_cerrados if x.id == dia_id), None)
        if request.args.get("volver") == "empleadas" and d is not None and d.empleada_id is not None:
            volver = url_for("lista_empleadas", resaltar=d.empleada_id, _anchor=f"empleada-{d.empleada_id}")
        elif request.args.get("volver") == "empleadas":
            volver = url_for("lista_empleadas")
        else:
            volver = url_for("nosotras_avanzados")
        if d is None:
            flash("Ese día ya no estaba cargado.", "error")
            return redirect(volver)
        hoy = ahora().date()
        ayer = hoy - timedelta(days=1)
        ya_empezo = d.desde < hoy
        if d.evento_google_id:
            try:
                cliente = cliente_google()
                if cliente is None:
                    raise NoSePuedeAgendar("No hay conexión con Google Calendar configurada.")
                with _Google("no se quitó"):
                    if ya_empezo:
                        cliente.cambiar_dias(d.evento_google_id, d.desde, ayer)
                    else:
                        cliente.borrar_evento(d.evento_google_id)
            except NoSePuedeAgendar as exc:
                flash(str(exc), "error")
                return redirect(volver)
        motivo = f" ({d.motivo})" if d.motivo else ""
        emp = next((e for e in cfg.empleadas if e.id == d.empleada_id), None) if d.empleada_id is not None else None
        if ya_empezo:
            cfg = replace(cfg, dias_cerrados=tuple(replace(x, hasta=ayer) if x.id == dia_id else x
                                                   for x in cfg.dias_cerrados))
            quien = f"{emp.nombre} vuelve" if emp else "el local vuelve"
            texto = (f"Listo: desde hoy {quien} a trabajar{motivo}. Lo que ya pasó "
                     f"({describir_dias(d.desde, ayer)}) queda en el Calendar como estaba.")
        else:
            cfg = replace(cfg, dias_cerrados=tuple(x for x in cfg.dias_cerrados if x.id != dia_id))
            if emp is not None:
                texto = f"Listo: {emp.nombre} vuelve a trabajar {describir_dias(d.desde, d.hasta)}{motivo}."
            else:
                texto = f"Listo: se sacó {describir_dias(d.desde, d.hasta)}{motivo}. Esos días vuelven a tener turnos."
        guardar_config(cfg, ruta_config)
        if request.args.get("volver") != "empleadas":  # desde Avanzados: va por mail (desde Empleadas, no)
            quien = emp.nombre if emp else "el local"
            texto += avisar_por_mail(f"Turnos: se sacó un día sin trabajar ({quien}, {describir_dias(d.desde, d.hasta)})",
                                     _para_el_mail(texto))
        flash(texto, "exito")
        avisar_y_sincronizar(cfg)
        return redirect(volver)

    # ---------------------------------------------------------------- pase al local (Etapa 7)
    trabajo_pase = TrabajoPase()
    app.extensions["trabajo_pase"] = trabajo_pase

    def mostrar_pase(*, plan: str | None = None, error_plan: str | None = None, status: int = 200):  # noqa: ANN202
        cfg = config_actual()
        repo, momento = repositorio(), ahora()
        sync = estado_actual(repo, momento)
        aviso = presentar_aviso_de_sesion(sync, momento)
        sesion_ok = sync.error != AVISO_SESION and (aviso is None or aviso["tipo"] == "por_vencer")
        estado = estado_del_pase(
            repo, cfg, momento, sesion_ok=sesion_ok, clientas=len(listar_clientas(conexion())),
            pendientes=len(repo.verificaciones()), resumen_pasada=repo.leer_estado(CLAVE_RESUMEN) or None,
            hoja_creada=estado_de_la_hoja(repo, listar_clientas(conexion())) is not None)
        hoy = momento.date()
        return render_template(
            "nosotras_pase.html", pestana_activa="nosotras", subpestana="pase", estado=estado, plan=plan,
            error_plan=error_plan, avance=trabajo_pase.avance(), hoy=hoy.isoformat(),
            hasta=(hoy + timedelta(days=30)).isoformat(),
            fecha_en_config=cfg.fecha_implementacion.isoformat(),
            fecha_fijada=estado.fecha_fijada.isoformat() if estado.fecha_fijada else None,
            puede_escribir_desde_aca=fabrica_cliente_escritura is not None), status

    @app.get("/nosotras/pase")
    def nosotras_pase():  # noqa: ANN202
        return mostrar_pase()

    @app.post("/nosotras/pase/plan")
    def pase_ver_plan():  # noqa: ANN202
        """Muestra qué haría la migración (solo lee el Calendar)."""
        cfg = config_actual()
        try:
            cliente = cliente_google()
            if cliente is None:
                raise NoSePuedeAgendar("No hay conexión con Google Calendar configurada.")
            with _Google("no se pudo leer el Calendar"):
                plan = planificar(cliente, cfg, ahora())
        except NoSePuedeAgendar as exc:
            return mostrar_pase(error_plan=str(exc), status=502)
        return mostrar_pase(plan=texto_del_plan(plan, cfg) if (plan.series or plan.sin_empleada)
                            else "No hay LIBRE repetidos para migrar: solo se van a crear los LIBRE sueltos.")

    @app.post("/nosotras/pase/fecha")
    def pase_fijar_fecha():  # noqa: ANN202
        if request.form.get("confirmo") != "1":
            flash("Marcá que entendés qué se reinicia antes de fijar la fecha.", "error")
            return redirect(url_for("nosotras_pase", _anchor="paso-fecha"))
        try:
            r = fijar_fecha_de_implementacion(repositorio(), ruta_config, ruta, _fecha(request.form.get("fecha")), ahora)
        except PaseError as exc:
            flash(str(exc), "error")
            return redirect(url_for("nosotras_pase", _anchor="paso-fecha"))
        borrados = sum(r.borrados.values())
        flash(f"Listo: el sistema se usa desde el {r.fecha.day}/{r.fecha.month}. Antes se guardó una copia de la base "
              f"({r.copia.name}, en la carpeta copias de datos) y se reiniciaron {borrados} registros de lo que había "
              "anotado mirando el Calendar; las clientas y las empleadas siguen. En unos segundos la sincronización "
              "lo vuelve a leer.", "exito")
        return redirect(url_for("nosotras_pase", _anchor="paso-migrar"))

    @app.post("/nosotras/pase/migrar")
    def pase_migrar():  # noqa: ANN202
        if fabrica_cliente_escritura is None:
            flash("Esta pantalla no tiene cómo escribir en Google Calendar.", "error")
            return redirect(url_for("nosotras_pase"))
        if request.form.get("confirmo") != "1":
            flash("Marcá que revisaste el plan antes de migrar.", "error")
            return redirect(url_for("nosotras_pase", _anchor="paso-migrar"))

        def trabajo(anotar: Callable[[str], None]) -> None:
            conn = conectar(ruta)  # el hilo usa su propia conexión
            try:
                migrar_y_habilitar_escritura(Repositorio(conn, config.zona_horaria), ruta_config,
                                             fabrica_cliente_escritura, ahora, anotar)
            finally:
                conn.close()

        if not trabajo_pase.empezar(trabajo):
            flash("Ya hay una migración andando.", "aviso")
        return redirect(url_for("nosotras_pase", _anchor="paso-migrar"))

    # ---------------------------------------------------------------- bloqueos de unas horas
    def _leer_bloqueo(cfg, quien, *, fecha, desde, hasta, motivo):  # noqa: ANN001, ANN202
        return leer_bloqueo_horas(fecha=_fecha(fecha), desde=leer_hora(desde), hasta=leer_hora(hasta), motivo=motivo,
                                  ahora=ahora(), tz=cfg.zona_horaria, empleada=quien, empleadas=cfg.empleadas)

    def _crear_bloqueo(cfg, quien, inicio, fin, motivo) -> tuple[str, str]:  # noqa: ANN001
        """Lo crea en el Calendar. Devuelve (texto para la pantalla, asunto del mail). Si Google falla, NoSePuedeAgendar."""
        titulo = titulo_bloqueo_horas(motivo, quien)
        cliente = cliente_google()
        if cliente is None:
            raise NoSePuedeAgendar("No hay conexión con Google Calendar configurada.")
        with _Google("no se agregó el bloqueo"):
            cliente.crear_evento(titulo, inicio, fin, color_id=quien.color_id if quien else None)
        tz = cfg.zona_horaria
        debajo = [g for g in repositorio().turnos_entre(inicio, fin)
                  if g.turno.fin > ahora() and (quien is None or g.turno.afecta_a_empleada(quien.id))]
        de_quien = quien.nombre if quien else "El local"
        texto = f"Listo: {de_quien} no está {describir_horas(inicio, fin, tz)}. En el Calendar aparece «{titulo}»."
        if debajo:
            n = len(debajo)
            texto += (f" Ojo: en ese horario ya hay {n} turno{'s' if n > 1 else ''}: no se borra{'n' if n > 1 else ''} "
                      f"y queda{'n' if n > 1 else ''} en Verificación.")
        entre_parentesis = f" ({motivo})" if motivo else ""
        return texto, f"Turnos: {de_quien} no está {describir_horas(inicio, fin, tz)}{entre_parentesis}"

    @app.post("/nosotras/bloqueos-horas")
    def agregar_bloqueo_horas():  # noqa: ANN202
        return _cargar_bloqueo_horas(request.form)

    def _cargar_bloqueo_horas(f):  # noqa: ANN001, ANN202
        """«Médico de 15 a 17»: crea en el Calendar «NO DISPONIBLE - motivo - Juli» (o «CERRADO - motivo») con
        horario. La sincronización lo reconoce y saca los LIBRE de ese rato; los turnos que queden debajo no se
        borran: van a Verificación."""
        escrito = {k: f.get(k, "") for k in ("quien", "fecha", "desde", "hasta", "motivo")}
        cfg = cargar_config(ruta_config)
        quien = next((e for e in cfg.empleadas if str(e.id) == escrito["quien"]), None)
        if quien is None and escrito["quien"] not in ("local", ""):
            return mostrar_avanzados(bloqueo_escrito=escrito, errores_bloqueo={"quien": "Elegí quién no está."}), 422
        try:
            inicio, fin, motivo = _leer_bloqueo(cfg, quien, fecha=escrito["fecha"], desde=escrito["desde"],
                                                hasta=escrito["hasta"], motivo=escrito["motivo"])
        except DatosLocalInvalidosError as exc:
            return mostrar_avanzados(bloqueo_escrito=escrito, errores_bloqueo=exc.errores), 422
        try:
            texto, asunto = _crear_bloqueo(cfg, quien, inicio, fin, motivo)
        except NoSePuedeAgendar as exc:
            flash(str(exc), "error")
            return redirect(url_for("nosotras_avanzados", _anchor="dias-cerrados"))
        flash(texto + avisar_por_mail(asunto, _para_el_mail(texto)), "exito")
        avisar_y_sincronizar(cfg)
        return redirect(url_for("nosotras_avanzados", _anchor="dias-cerrados"))

    @app.post("/nosotras/bloqueos-horas/<int:bloqueo_id>/quitar")
    def quitar_bloqueo_horas(bloqueo_id: int):  # noqa: ANN202
        """Saca un bloqueo de unas horas del Calendar. Si ya empezó no se borra (RNF9)."""
        volver = url_for("nosotras_avanzados", _anchor="dias-cerrados")
        cfg = cargar_config(ruta_config)
        b = repositorio().obtener_bloqueo(bloqueo_id)
        if b is None or not b.bloqueo.evento_google_id:
            flash("Ese bloqueo ya no estaba.", "error")
            return redirect(volver)
        if b.bloqueo.inicio <= ahora():
            flash("Ese bloqueo ya empezó, y lo que ya pasó no se borra del Calendar.", "error")
            return redirect(volver)
        try:
            cliente = cliente_google()
            if cliente is None:
                raise NoSePuedeAgendar("No hay conexión con Google Calendar configurada.")
            with _Google("no se quitó el bloqueo"):
                cliente.borrar_evento(b.bloqueo.evento_google_id)
        except NoSePuedeAgendar as exc:
            flash(str(exc), "error")
            return redirect(volver)
        cuando = describir_horas(b.bloqueo.inicio, b.bloqueo.fin, cfg.zona_horaria)
        texto = f"Listo: se sacó «{b.titulo}» ({cuando}). Ese rato vuelve a tener LIBRE."
        flash(texto + avisar_por_mail(f"Turnos: se sacó un bloqueo ({b.titulo}, {cuando})", _para_el_mail(texto)), "exito")
        avisar_y_sincronizar(cfg)
        return redirect(volver)

    # ---------------------------------------------------------------- cambiar el horario por fecha
    def _datos_cambiar_horario(empleada: Empleada, hoy: date) -> dict:
        """Lo que trae el formulario al abrirse: uno ya cargado para cambiarlo (?dia= o ?desde=), o uno nuevo."""
        datos = {"modo": "dia", "fecha": "", "ese_dia": "trabaja", "franjas": [("", "")], "hasta": "", "motivo": "",
                 "bloq_desde": "", "bloq_hasta": "",
                 "tambien": set(), "desde": "", "dias": _dias_del_formulario(empleada.horario_semanal(hoy)),
                 "cambio_fin": "aviso", "cambio_hasta": "", "original_dia": "", "original_desde": ""}
        especial = empleada.dia_especial(_fecha(request.args.get("dia", "")) or date.min)
        cambio = next((c for c in empleada.cambios_de_horario
                       if c.desde.isoformat() == request.args.get("desde")), None)
        if especial is not None:
            datos.update(modo="dia", fecha=especial.fecha.isoformat(), motivo=especial.motivo,
                         franjas=[(texto_hora(f.inicio), texto_hora(f.fin)) for f in especial.franjas],
                         original_dia=especial.fecha.isoformat())
        elif cambio is not None:
            datos.update(modo="desde", desde=cambio.desde.isoformat(), dias=_dias_del_formulario(cambio.horarios_por_dia),
                         cambio_fin="fecha" if cambio.hasta else "aviso",
                         cambio_hasta=cambio.hasta.isoformat() if cambio.hasta else "",
                         original_desde=cambio.desde.isoformat())
        elif request.args.get("modo") == "desde":
            datos["modo"] = "desde"
        return datos

    def _dias_del_formulario(semana) -> dict:  # noqa: ANN001
        dias = {d: {"activo": False, "franjas": [("", "")]} for d in range(7)}
        for d, franjas in semana.items():
            dias[d] = {"activo": bool(franjas), "franjas": [
                (texto_hora(f.inicio), texto_hora(f.fin)) for f in franjas] or [("", "")]}
        return dias

    def mostrar_cambiar_horario(cfg: ConfigSistema, empleada: Empleada, datos: dict, errores: dict | None = None):  # noqa: ANN202
        hoy = ahora().date()
        return render_template("empleada_horario.html", pestana_activa="nosotras", empleada=empleada, datos=datos,
                               errores=errores or {}, dias=DIAS, hoy=hoy.isoformat(),
                               ahora_rige=resumen_horario(empleada, hoy),
                               otras=[e for e in cfg.empleadas if e.id != empleada.id])

    @app.route("/nosotras/<int:empleada_id>/horario", methods=["GET", "POST"])
    def cambiar_horario(empleada_id: int):  # noqa: ANN202
        """Otro horario un día (o que no trabaja), o un horario nuevo desde una fecha."""
        cfg, empleada = buscar_empleada(empleada_id)
        hoy = ahora().date()
        if request.method == "GET":
            return mostrar_cambiar_horario(cfg, empleada, _datos_cambiar_horario(empleada, hoy))
        f = request.form
        dias, horarios = {}, {}
        for d in range(7):
            pares = [(a, b) for a, b in zip_longest(f.getlist(f"desde_{d}"), f.getlist(f"hasta_{d}"), fillvalue="")]
            activo = bool(f.get(f"dia_{d}"))
            dias[d] = {"activo": activo, "franjas": [p for p in pares if p[0].strip() or p[1].strip()] or [("", "")]}
            if activo:
                horarios[d] = pares
        franjas = [(a, b) for a, b in zip_longest(f.getlist("franja_desde"), f.getlist("franja_hasta"), fillvalue="")]
        datos = {"modo": "desde" if f.get("modo") == "desde" else "dia", "fecha": f.get("fecha", ""),
                 "ese_dia": f.get("ese_dia") if f.get("ese_dia") in ("no", "horas") else "trabaja",
                 "bloq_desde": f.get("bloq_desde", ""), "bloq_hasta": f.get("bloq_hasta", ""),
                 "franjas": [p for p in franjas if p[0].strip() or p[1].strip()] or [("", "")],
                 "hasta": f.get("hasta", ""), "motivo": f.get("motivo", ""), "tambien": set(f.getlist("tambien")),
                 "desde": f.get("desde", ""), "dias": dias,
                 "cambio_fin": "fecha" if f.get("cambio_fin") == "fecha" else "aviso", "cambio_hasta": f.get("cambio_hasta", ""),
                 "original_dia": f.get("original_dia", ""), "original_desde": f.get("original_desde", "")}
        momento = ahora()
        if datos["modo"] == "desde":
            hasta = _fecha(datos["cambio_hasta"]) if datos["cambio_fin"] == "fecha" else None
            if datos["cambio_fin"] == "fecha" and hasta is None:
                return mostrar_cambiar_horario(cfg, empleada, datos, {
                    "cambio_hasta": "Elegí hasta qué día, o «Hasta nuevo aviso»."}), 422
            try:
                r = guardar_cambio_de_horario(ruta_config, repositorio(), empleada_id=empleada_id,
                                              desde=_fecha(datos["desde"]), horarios=horarios, ahora=momento,
                                              hasta=hasta, original=_fecha(datos["original_desde"]))
            except DatosHorarioInvalidosError as exc:
                return mostrar_cambiar_horario(cfg, empleada, datos, exc.errores), 422
            desde = _fecha(datos["desde"])
            assert desde is not None
            cuando = "hoy" if desde == hoy else f"el {dia_corto(desde)}"
            if hasta is not None:
                texto = (f"Listo: {empleada.nombre} tiene otro horario desde {cuando} hasta el {dia_corto(hasta)}; "
                         "después vuelve el de antes.")
            else:
                texto = f"Listo: desde {cuando} {empleada.nombre} tiene el horario nuevo, hasta nuevo aviso."
                if desde > hoy:
                    texto += " Hasta entonces sigue el de ahora."
            flash(texto + _aviso_fuera(r.fuera, "desde esa fecha"), "exito")
        else:
            elegidas = [empleada] + [e for e in cfg.empleadas if e.id != empleada_id and str(e.id) in datos["tambien"]]
            fecha = _fecha(datos["fecha"])
            if datos["ese_dia"] == "horas":
                # «No está unas horas»: un bloqueo con horario en el Calendar, para ella (y las que se marquen).
                leidos = []
                for e in elegidas:
                    try:
                        leidos.append((e, *_leer_bloqueo(cfg, e, fecha=datos["fecha"], desde=datos["bloq_desde"],
                                                         hasta=datos["bloq_hasta"], motivo=datos["motivo"])))
                    except DatosLocalInvalidosError as exc:
                        quien = "" if e.id == empleada_id else f"{e.nombre}: "
                        return mostrar_cambiar_horario(cfg, empleada, datos,
                                                       {k: quien + v for k, v in exc.errores.items()}), 422
                hechos, fallo = [], None
                for e, inicio, fin, limpio in leidos:
                    try:
                        texto, asunto = _crear_bloqueo(cfg, e, inicio, fin, limpio)
                    except NoSePuedeAgendar as exc:
                        fallo = str(exc)
                        break
                    hechos.append(e)
                    flash(texto, "exito")
                if fallo:
                    flash(fallo, "error")
                    if not hechos:
                        return mostrar_cambiar_horario(cfg, empleada, datos), 503
                avisar_y_sincronizar(cfg)
                return redirect(url_for("lista_empleadas", resaltar=empleada_id, _anchor=f"empleada-{empleada_id}"))
            if datos["ese_dia"] == "no":
                errores: dict[str, str] = {}
                if fecha is None:
                    errores["fecha"] = "Elegí el día."
                limpio = ""
                hasta = fecha
                for e in elegidas if not errores else []:
                    try:
                        fecha, hasta, limpio = leer_dia_cerrado(desde=fecha, hasta=_fecha(datos["hasta"]),
                                                                motivo=datos["motivo"], hoy=hoy,
                                                                existentes=cfg.dias_cerrados, empleada=e,
                                                                empleadas=cfg.empleadas)
                    except DatosLocalInvalidosError as exc:
                        quien = "" if e.id == empleada_id else f"{e.nombre}: "
                        errores = {("fecha" if k == "desde" else k): quien + v for k, v in exc.errores.items()}
                        break
                if errores:
                    return mostrar_cambiar_horario(cfg, empleada, datos, errores), 422
                assert fecha is not None and hasta is not None
                creados, error = agregar_dias_sin_trabajar(list(elegidas), desde=fecha, hasta=hasta, motivo=limpio,
                                                           feriado=False)
                if error and not creados:
                    flash(error, "error")
                    return mostrar_cambiar_horario(cfg, empleada, datos), 503
                hechas = [e for e in elegidas if any(d.empleada_id == e.id for d in creados)]
                flash(texto_dias_sin_trabajar(hechas, fecha, hasta, limpio), "exito")
                if error:
                    flash(f"No se pudo cargar a {_juntar(e.nombre for e in elegidas if e not in hechas)}: {error}", "error")
                original = _fecha(datos["original_dia"])
                if original is not None and next((e for e in config_vigente().empleadas if e.id == empleada_id),
                                                 empleada).dia_especial(original) is not None:
                    quitar_dia_especial(ruta_config, repositorio(), empleada_id=empleada_id, fecha=original, ahora=momento)
                    avisar_y_sincronizar(config_vigente())
                # La sincronización ya se pidió al cargar los días sin trabajar.
                return redirect(url_for("lista_empleadas", resaltar=empleada_id, _anchor=f"empleada-{empleada_id}"))
            else:
                try:
                    r = guardar_dia_especial(ruta_config, repositorio(), empleada_ids=[e.id for e in elegidas],
                                             fecha=fecha, franjas=franjas, motivo=datos["motivo"], ahora=momento,
                                             original=_fecha(datos["original_dia"]))
                except DatosHorarioInvalidosError as exc:
                    return mostrar_cambiar_horario(cfg, empleada, datos, exc.errores), 422
                assert fecha is not None
                nueva = r.empleadas[0]
                horario = horario_en_palabras(nueva, fecha)
                verbo = "trabaja" if len(elegidas) == 1 else "trabajan"
                flash(f"Listo: el {dia_corto(fecha)} {_juntar(e.nombre for e in elegidas)} {verbo} {horario}."
                      + _aviso_fuera(r.fuera, "ese día"), "exito")
        avisar_y_sincronizar(config_vigente())
        return redirect(url_for("lista_empleadas", resaltar=empleada_id, _anchor=f"empleada-{empleada_id}"))

    @app.post("/nosotras/<int:empleada_id>/horario/dia/<fecha>/quitar")
    def quitar_dia_especial_ruta(empleada_id: int, fecha: str):  # noqa: ANN202
        _, empleada = buscar_empleada(empleada_id)
        dia = _fecha(fecha)
        try:
            if dia is None:
                raise DatosHorarioInvalidosError({"general": "Ese día ya no tenía otro horario."})
            r = quitar_dia_especial(ruta_config, repositorio(), empleada_id=empleada_id, fecha=dia, ahora=ahora())
        except DatosHorarioInvalidosError as exc:
            flash(" ".join(exc.errores.values()), "error")
        else:
            flash(f"Listo: el {dia_corto(dia)} {empleada.nombre} vuelve a su horario de siempre."
                  + _aviso_fuera(r.fuera, "ese día"), "exito")
            avisar_y_sincronizar(config_vigente())
        return redirect(url_for("lista_empleadas", resaltar=empleada_id, _anchor=f"empleada-{empleada_id}"))

    @app.post("/nosotras/<int:empleada_id>/horario/desde/<fecha>/quitar")
    def quitar_cambio_de_horario_ruta(empleada_id: int, fecha: str):  # noqa: ANN202
        _, empleada = buscar_empleada(empleada_id)
        desde = _fecha(fecha)
        try:
            if desde is None:
                raise DatosHorarioInvalidosError({"general": "Ese cambio de horario ya no estaba."})
            r = quitar_cambio_de_horario(ruta_config, repositorio(), empleada_id=empleada_id, desde=desde, ahora=ahora())
        except DatosHorarioInvalidosError as exc:
            flash(" ".join(exc.errores.values()), "error")
        else:
            flash(f"Listo: se sacó el horario desde el {dia_corto(desde)}: {empleada.nombre} sigue con el de ahora."
                  + _aviso_fuera(r.fuera, "desde esa fecha"), "exito")
            avisar_y_sincronizar(config_vigente())
        return redirect(url_for("lista_empleadas", resaltar=empleada_id, _anchor=f"empleada-{empleada_id}"))

    def formulario_empleada(empleada_id: int | None):  # noqa: ANN202
        if empleada_id is None:
            cfg, empleada = config_actual(), None
        else:
            cfg, empleada = buscar_empleada(empleada_id)

        if request.method == "GET":
            # El horario que rige hoy: los cambios por fecha que vienen se cambian aparte («Cambiar horario»).
            dias = _dias_del_formulario(empleada.horario_semanal(ahora().date()) if empleada is not None else {})
            datos = {
                "nombre": empleada.nombre if empleada else "",
                "color": empleada.color_id if empleada else "",
                "bloque": str(empleada.bloque_habitual_min) if empleada else "60",
                "dias": dias,
            }
            return mostrar_formulario_empleada(cfg, empleada, datos)

        dias = {}
        horarios: dict[int, list[tuple[str, str]]] = {}
        for d in range(7):
            pares = [(desde, hasta) for desde, hasta in zip_longest(
                request.form.getlist(f"desde_{d}"), request.form.getlist(f"hasta_{d}"), fillvalue="")]
            activo = bool(request.form.get(f"dia_{d}"))
            dias[d] = {"activo": activo, "franjas": [p for p in pares if p[0].strip() or p[1].strip()] or [("", "")]}
            if activo:
                horarios[d] = pares
        datos = {
            "nombre": request.form.get("nombre", ""),
            "color": request.form.get("color", ""),
            "bloque": request.form.get("bloque", ""),
            "dias": dias,
        }
        try:
            guardada = guardar_empleada(ruta_config, repositorio(), empleada_id=empleada_id, nombre=datos["nombre"],
                                        color=datos["color"], bloque=datos["bloque"], horarios=horarios, ahora=ahora())
        except DatosEmpleadaInvalidosError as exc:
            return mostrar_formulario_empleada(cfg, empleada, datos, exc.errores), 422

        if empleada is None:
            flash(f"Se agregó a {guardada.nombre}.", "exito")
        else:
            flash(f"Se guardaron los cambios de {guardada.nombre}.", "exito")
            if empleada.nombre != guardada.nombre:
                flash(f"En sus turnos de acá en adelante, el sistema cambia «{empleada.nombre}» por "
                      f"«{guardada.nombre}» en el título del Calendar.", "aviso")
        avisar_y_sincronizar(cfg)
        return redirect(url_for("lista_empleadas", resaltar=guardada.id, _anchor=f"empleada-{guardada.id}"))

    def mostrar_formulario_empleada(cfg, empleada, datos, errores=None):  # noqa: ANN001, ANN202
        repo = repositorio()
        colores, al_dia = colores_disponibles(repo, leer_colores, ahora())
        empleada_id = empleada.id if empleada else None
        duenas = {e.color_id: e.nombre for e in cfg.empleadas if e.id != empleada_id}
        en_turnos = colores_con_turnos_de_otras(repo, empleada_id, ahora())
        opciones = []
        for c in sorted(colores, key=lambda c: _orden_de_color(c.fondo)):
            ocupado = None
            if c.id in duenas:
                ocupado = f"de {duenas[c.id]}"
            elif c.id in en_turnos:
                ocupado = f"turnos de {en_turnos[c.id][0]}"
            opciones.append({"id": c.id, "fondo": _fondo_seguro(c.fondo), "nombre": nombre_de_color(c), "ocupado": ocupado})
        de_sus_turnos = colores_de_sus_turnos(repo, empleada) if empleada is not None else []
        sugerido = de_sus_turnos[0] if de_sus_turnos else None
        for opcion in opciones:
            opcion["de_sus_turnos"] = sugerido is not None and opcion["id"] == sugerido[0]
        conocidos = {c.id for c in colores}
        if datos["color"] and datos["color"] not in conocidos:
            # Su color actual no está entre los del calendario (por ejemplo, un colorId clásico).
            opciones.insert(0, {"id": datos["color"], "fondo": COLOR_DESCONOCIDO, "nombre": "Color actual", "ocupado": None})
        bloques = dict(BLOQUES)
        if empleada is not None and empleada.bloque_habitual_min not in bloques:
            bloques[empleada.bloque_habitual_min] = f"{empleada.bloque_habitual_min} min"
        hoy = ahora().date()
        return render_template(
            "empleada_form.html",
            pestana_activa="nosotras",
            empleada=empleada,
            proximos=[c for c in _cambios_de(cfg, empleada, hoy) if c["tipo"] != "libre"] if empleada else [],
            datos=datos,
            errores=errores or {},
            colores=opciones,
            sugerido=None if sugerido is None else {
                "id": sugerido[0], "cantidad": sugerido[1],
                "nombre": next((o["nombre"] for o in opciones if o["id"] == sugerido[0]), None),
            },
            colores_al_dia=al_dia and bool(colores),
            sin_colores=not colores,
            bloques=bloques,
            dias=DIAS,
        )

    @app.route("/nosotras/nueva", methods=["GET", "POST"])
    def nueva_empleada():  # noqa: ANN202
        return formulario_empleada(None)

    @app.route("/nosotras/<int:empleada_id>/editar", methods=["GET", "POST"])
    def editar_empleada(empleada_id: int):  # noqa: ANN202
        return formulario_empleada(empleada_id)

    def sacar_dias_de_la_borrada(empleada: Empleada) -> None:
        """Sus días sin trabajar: salen de config.json y del Calendar los que vienen (lo que ya pasó queda, RNF9)."""
        cfg = cargar_config(ruta_config)
        suyos = [d for d in cfg.dias_cerrados if d.empleada_id == empleada.id]
        if not suyos:
            return
        guardar_config(replace(cfg, dias_cerrados=tuple(d for d in cfg.dias_cerrados if d.empleada_id != empleada.id)),
                       ruta_config)
        hoy = ahora().date()
        que_vienen = [d for d in suyos if d.hasta >= hoy and d.evento_google_id]
        try:
            cliente = cliente_google()
            if que_vienen and cliente is None:
                raise NoSePuedeAgendar("No hay conexión con Google Calendar configurada.")
            for d in que_vienen:
                with _Google("no se sacó"):
                    if d.desde < hoy:
                        cliente.cambiar_dias(d.evento_google_id, d.desde, hoy - timedelta(days=1))
                    else:
                        cliente.borrar_evento(d.evento_google_id)
        except NoSePuedeAgendar:
            flash(f"No se pudieron sacar del Calendar sus días sin trabajar («NO DISPONIBLE - … - {empleada.nombre}»): "
                  "borralos a mano.", "aviso")

    @app.route("/nosotras/<int:empleada_id>/borrar", methods=["GET", "POST"])
    def borrar_empleada_pantalla(empleada_id: int):  # noqa: ANN202
        cfg, empleada = buscar_empleada(empleada_id)
        repo = repositorio()
        if request.method == "POST":
            try:
                turnos = borrar_empleada(ruta_config, repo, empleada_id, ahora())
            except BajaNoPermitidaError as exc:
                flash(str(exc), "error")
                return redirect(url_for("lista_empleadas"))
            sacar_dias_de_la_borrada(empleada)
            if turnos:
                cantidad = len(turnos)
                flash(f"Se borró a {empleada.nombre}. Sus {cantidad} turnos desde hoy no se borraron: quedaron "
                      "para pasarlos a otra empleada." if cantidad != 1 else
                      f"Se borró a {empleada.nombre}. Su turno desde hoy no se borró: quedó para pasarlo a otra empleada.",
                      "exito")
            else:
                flash(f"Se borró a {empleada.nombre}.", "exito")
            avisar_y_sincronizar(cfg)
            return redirect(url_for("lista_empleadas"))
        turnos = [{"cuando": _cuando(g.turno.inicio, g.turno.fin), "titulo": g.titulo}
                  for g in turnos_desde(repo, cfg, empleada_id, ahora())]
        return render_template("empleada_borrar.html", pestana_activa="nosotras", empleada=empleada,
                               turnos=turnos, ultima=len(cfg.empleadas) == 1)

    return app
