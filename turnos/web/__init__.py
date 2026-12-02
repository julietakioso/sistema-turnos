"""Pantalla web local del sistema de turnos (Etapa 4). Por ahora tiene las pestañas Clientas y Nosotras.

Corre solo en la PC (127.0.0.1) y pide la contraseña simple de ``config.json`` (RNF5).
Todos los formularios llevan un token propio para que otra página abierta en el navegador
no pueda mandar cambios en nombre de la usuaria.
"""

from __future__ import annotations

import colorsys
import hmac
import os
import re
import secrets
import sqlite3
from collections.abc import Callable
from datetime import datetime
from itertools import zip_longest
from pathlib import Path

from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for

from turnos.base_datos import conectar
from turnos.clientas import (
    ClientaNoEncontradaError,
    DatosClientaInvalidosError,
    guardar_clienta,
    homonimas,
    listar_clientas,
    obtener_clienta,
)
from turnos.config import ConfigError, cargar_config, empleadas_de_ejemplo
from turnos.empleadas import (
    BLOQUES,
    DIAS,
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
    texto_hora,
    turnos_desde,
)
from turnos.modelos import ConfigSistema, Empleada
from turnos.proceso_sync import AVISO_SESION, AVISO_SIN_CONEXION, EstadoSync, estado_actual, pedir_sincronizacion
from turnos.repositorio import Repositorio
from turnos.telefonos import (
    PAISES_TELEFONO,
    formatear_telefono_visual,
    prefijo_telefono,
    separar_telefono_para_formulario,
)
from turnos.titulos import normalizar_texto_busqueda

PESTANAS: tuple[tuple[str, str], ...] = (
    ("agenda", "Agenda"),
    ("recordatorios", "Recordatorios"),
    ("clientas", "Clientas"),
    ("nosotras", "Nosotras"),
)
PREFIJOS = {region: prefijo_telefono(region) for region, _ in PAISES_TELEFONO}
COLOR_DESCONOCIDO = "#b4b0bf"
_COLOR_HEX = re.compile(r"^#[0-9a-fA-F]{3,8}$")
_DIAS_SEMANA = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")
NOMBRE_ARCHIVO_CLAVE = ".clave_sesion"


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


def _es_ruta_interna(destino: str | None) -> bool:
    return bool(destino) and destino.startswith("/") and not destino.startswith("//") and "\\" not in destino


def presentar_estado_sync(estado: EstadoSync) -> dict[str, str]:
    """Aviso de la barra superior sobre la sincronización con el Calendar (RNF4)."""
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


def _cuando(inicio: datetime, fin: datetime) -> str:
    return f"{_DIAS_SEMANA[inicio.weekday()]} {inicio.day}/{inicio.month} {texto_hora(inicio.time())}–{texto_hora(fin.time())}"


def crear_app(
    config: ConfigSistema,
    ruta_base_datos: str | Path,
    *,
    clave_secreta: str | None = None,
    ruta_config: str | Path | None = None,
    leer_colores: Callable[[], list[OpcionColor]] | None = None,
) -> Flask:
    """Arma la pantalla. Con ``ruta_config`` se habilita Nosotras (alta, edición y baja de empleadas);
    ``leer_colores`` trae los colores del calendario de Google para elegir el de cada empleada."""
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
    pestanas_activas = {"clientas": "lista_clientas"}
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
            datos["estado_sync"] = presentar_estado_sync(estado_actual(Repositorio(conexion(), config.zona_horaria), ahora))
        return datos

    @app.before_request
    def proteger():  # noqa: ANN202
        if request.endpoint == "static":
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
                return redirect(siguiente if _es_ruta_interna(siguiente) else url_for("lista_clientas"))
            error = "Contraseña incorrecta."
        return render_template("ingresar.html", error=error), (401 if error else 200)

    @app.post("/salir")
    def salir():  # noqa: ANN202
        session.clear()
        return redirect(url_for("ingresar"))

    @app.get("/")
    def inicio():  # noqa: ANN202
        return redirect(url_for("lista_clientas"))

    @app.get("/clientas")
    def lista_clientas():  # noqa: ANN202
        busqueda = request.args.get("q", "")
        return render_template(
            "clientas.html",
            pestana_activa="clientas",
            clientas=listar_clientas(conexion(), busqueda),
            busqueda=busqueda,
            resaltar=request.args.get("resaltar", type=int),
        )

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
            datos = {
                "nombre": clienta.nombre if clienta else "",
                "apellido": clienta.apellido if clienta else "",
                "telefono": numero,
                "pais": pais,
            }
            return _mostrar_formulario(clienta, datos)

        pais = request.form.get("pais", "AR")
        datos = {
            "nombre": request.form.get("nombre", ""),
            "apellido": request.form.get("apellido", ""),
            "telefono": request.form.get("telefono", ""),
            "pais": pais if pais in PREFIJOS else "AR",
        }
        try:
            guardada = guardar_clienta(conn, clienta_id=clienta_id, **datos)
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
        return redirect(url_for("lista_clientas", resaltar=guardada.id, _anchor=f"clienta-{guardada.id}"))

    def _mostrar_formulario(clienta, datos, errores=None, duplicada=None):  # noqa: ANN001, ANN202
        return render_template(
            "clienta_form.html",
            pestana_activa="clientas",
            clienta=clienta,
            datos=datos,
            errores=errores or {},
            duplicada=duplicada,
            paises=PAISES_TELEFONO,
            prefijos=PREFIJOS,
        )

    @app.route("/clientas/nueva", methods=["GET", "POST"])
    def nueva_clienta():  # noqa: ANN202
        return formulario(None)

    @app.route("/clientas/<int:clienta_id>/editar", methods=["GET", "POST"])
    def editar_clienta(clienta_id: int):  # noqa: ANN202
        return formulario(clienta_id)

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

    def avisar_y_sincronizar(cfg: ConfigSistema) -> None:
        pedir_sincronizacion(repositorio(), ahora())
        if cfg.modo_solo_lectura:
            flash("El sistema está en modo solo lectura (config.json): los LIBRE del Calendar se van a "
                  "actualizar recién cuando se desactive.", "aviso")

    @app.get("/nosotras")
    def lista_empleadas():  # noqa: ANN202
        cfg = config_actual()
        repo = repositorio()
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
                "horario": resumen_horario(e),
                "bloque": BLOQUES.get(e.bloque_habitual_min, f"{e.bloque_habitual_min} min"),
                "otro_color": otro_color,
            })
        return render_template("nosotras.html", pestana_activa="nosotras", empleadas=empleadas,
                               resaltar=request.args.get("resaltar", type=int),
                               de_ejemplo=empleadas_de_ejemplo(cfg.empleadas))

    def formulario_empleada(empleada_id: int | None):  # noqa: ANN202
        if empleada_id is None:
            cfg, empleada = config_actual(), None
        else:
            cfg, empleada = buscar_empleada(empleada_id)

        if request.method == "GET":
            dias = {d: {"activo": False, "franjas": [("", "")]} for d in range(7)}
            if empleada is not None:
                for d, franjas in empleada.horarios_por_dia.items():
                    dias[d] = {"activo": bool(franjas), "franjas": [
                        (texto_hora(f.inicio), texto_hora(f.fin)) for f in franjas] or [("", "")]}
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
        return render_template(
            "empleada_form.html",
            pestana_activa="nosotras",
            empleada=empleada,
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
