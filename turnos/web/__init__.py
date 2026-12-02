"""Pantalla web local del sistema de turnos (Etapa 4). Por ahora tiene la pestaña Clientas.

Corre solo en la PC (127.0.0.1) y pide la contraseña simple de ``config.json`` (RNF5).
Todos los formularios llevan un token propio para que otra página abierta en el navegador
no pueda mandar cambios en nombre de la usuaria.
"""

from __future__ import annotations

import hmac
import os
import secrets
import sqlite3
from datetime import datetime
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
from turnos.modelos import ConfigSistema
from turnos.proceso_sync import AVISO_SESION, AVISO_SIN_CONEXION, EstadoSync, estado_actual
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


def crear_app(
    config: ConfigSistema,
    ruta_base_datos: str | Path,
    *,
    clave_secreta: str | None = None,
) -> Flask:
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
    app.jinja_env.globals.update(
        pestanas=PESTANAS,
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

    return app
