"""Mails del sistema, con Gmail y la misma sesión de Google que el Calendar.

Cuando se cambia algo en Nosotras → Avanzados (feriados y días sin trabajar, horario del local), el sistema
manda un mail al mail del calendario con el cambio. Lo que se cambia en Empleadas no manda mail. Cada sábado
también sale el resumen de la semana, con el PDF adjunto (``turnos.resumen``).

Los mails quedan en la base (tabla ``correos``): se mandan enseguida y, si no se puede (sin internet, falta
el permiso de Gmail), la sincronización los reintenta sola, cada vez más espaciado. Para mandar hace falta
el permiso «enviar correo» (``gmail.send``) al iniciar sesión con Google y Gmail API habilitada en el proyecto
de Google Cloud.
"""

from __future__ import annotations

import base64
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Protocol

from turnos.config import ConfigError, cargar_config
from turnos.modelos import ConfigSistema
from turnos.repositorio import Repositorio, a_texto, de_texto
from turnos.sesion_google import (
    SCOPE_GMAIL_ENVIAR,
    SesionRequeridaError,
    SinConexionError,
    cargar_credenciales,
    rutas_credenciales,
)

POR_PASADA = 5  # mails que se intentan por vez (si se juntaron muchos sin internet)
ESPERA_MAXIMA = timedelta(hours=6)
FALTA_PERMISO = ("Falta darle permiso al sistema para mandar mails: tocá «Iniciar sesión con Google» arriba "
                 "(o corré «py -m turnos.cli_google login») y aceptá todos los permisos.")
FALTA_GMAIL_API = ("Falta habilitar Gmail API en Google Cloud (APIs y servicios → Biblioteca → Gmail API → "
                   "Habilitar). Se reintenta solo.")
SIN_INTERNET = "Sin conexión a internet: se reintenta solo."


Adjunto = tuple[str, bytes]  # (nombre del archivo, contenido): por ahora, solo PDF


class Enviador(Protocol):
    def enviar(self, para: str, asunto: str, cuerpo: str) -> None: ...  # con adjunto: adjunto=(nombre, datos)

    def mi_mail(self) -> str: ...


class EnviadorGmail:
    """Manda mails desde la cuenta con la que se inició sesión (Gmail API, users.messages.send)."""

    def __init__(self, servicio: Any) -> None:
        self._servicio = servicio

    def enviar(self, para: str, asunto: str, cuerpo: str, adjunto: Adjunto | None = None) -> None:
        mensaje = armar_mensaje(para, asunto, cuerpo, adjunto)
        self._servicio.users().messages().send(userId="me", body={"raw": mensaje}).execute()

    def mi_mail(self) -> str:
        return str(self._servicio.users().getProfile(userId="me").execute()["emailAddress"])


def armar_mensaje(para: str, asunto: str, cuerpo: str, adjunto: Adjunto | None = None) -> str:
    """El mail en el formato que pide Gmail (MIME en base64 para URL), con tildes y ñ, y el PDF si hay."""
    mensaje = EmailMessage()
    mensaje["To"] = para
    mensaje["Subject"] = asunto
    mensaje.set_content(cuerpo)
    if adjunto is not None:
        nombre, datos = adjunto
        mensaje.add_attachment(datos, maintype="application", subtype="pdf", filename=nombre)
    return base64.urlsafe_b64encode(mensaje.as_bytes()).decode("ascii")


def crear_enviador(config: ConfigSistema, base: str | Path = ".") -> EnviadorGmail:
    """Con el token guardado. SesionRequeridaError si falta el permiso de Gmail (hay que volver a iniciar sesión)."""
    import google_auth_httplib2
    import httplib2
    from googleapiclient.discovery import build

    try:
        credenciales = cargar_credenciales(rutas_credenciales(config, base).token, scopes=(SCOPE_GMAIL_ENVIAR,))
    except SesionRequeridaError as exc:
        raise SesionRequeridaError(FALTA_PERMISO) from exc
    http = google_auth_httplib2.AuthorizedHttp(credenciales, http=httplib2.Http(timeout=20))
    return EnviadorGmail(build("gmail", "v1", http=http, cache_discovery=False, static_discovery=True))


def fabrica_desde_config(config: ConfigSistema, base: Path,
                         ruta_config: str | Path | None = None) -> Callable[[], EnviadorGmail]:
    """Crea el enviador; con ``ruta_config`` relee la config cada vez (por si cambió el calendario)."""
    def crear() -> EnviadorGmail:
        actual = config
        if ruta_config is not None:
            try:
                actual = cargar_config(ruta_config)
            except ConfigError:
                pass
        return crear_enviador(actual, base)

    return crear


def mail_del_calendario(config: ConfigSistema) -> str | None:
    """El mail del calendario si se sabe sin preguntarle a Google (el ID de un calendario personal es el Gmail)."""
    cal = config.calendario_id.strip()
    if "@" in cal and not cal.endswith("calendar.google.com"):
        return cal
    return None


# ==================================================================== cola en la base
@dataclass(frozen=True)
class Correo:
    id: int
    creado: datetime
    asunto: str
    cuerpo: str
    enviado: datetime | None
    para: str | None
    intentos: int
    ultimo_error: str | None
    adjunto_nombre: str | None = None
    adjunto: bytes | None = None
    destino: str | None = None  # a quién va (vacío: al mail del calendario)


@dataclass(frozen=True)
class ResultadoCorreos:
    enviados: list[Correo]
    para: str | None  # a quién se mandaron
    error: str | None  # por qué no se pudo (quedan para reintentar)


def _correo(repo: Repositorio, f: Any) -> Correo:
    return Correo(f["id"], de_texto(f["creado"], repo.tz), f["asunto"], f["cuerpo"],
                  de_texto(f["enviado"], repo.tz) if f["enviado"] else None, f["para"], f["intentos"], f["ultimo_error"],
                  f["adjunto_nombre"], f["adjunto"], f["destino"])


def encolar(repo: Repositorio, asunto: str, cuerpo: str, ahora: datetime, *,
            reservado: timedelta = timedelta(0), adjunto: Adjunto | None = None, para: str | None = None) -> int:
    """Deja el mail para mandar. ``reservado``: quien lo encola lo manda ya; la sincronización no lo toca hasta
    que pase ese tiempo (así no sale dos veces). ``para``: otro mail que no sea el del calendario."""
    cursor = repo.conexion.execute(
        "INSERT INTO correos (creado, asunto, cuerpo, proximo_intento, adjunto_nombre, adjunto, destino) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (a_texto(ahora), asunto, cuerpo, a_texto(ahora + reservado) if reservado else None,
         adjunto[0] if adjunto else None, adjunto[1] if adjunto else None, (para or "").strip() or None))
    repo.commit()
    return int(cursor.lastrowid)


def sin_mandar(repo: Repositorio) -> list[Correo]:
    filas = repo.conexion.execute("SELECT * FROM correos WHERE enviado IS NULL ORDER BY id")
    return [_correo(repo, f) for f in filas]


def obtener(repo: Repositorio, correo_id: int) -> Correo:
    return _correo(repo, repo.conexion.execute("SELECT * FROM correos WHERE id = ?", (correo_id,)).fetchone())


def _por_que(exc: BaseException) -> str:
    """El motivo en palabras, con lo que hay que hacer si hace falta."""
    texto = str(exc)
    if isinstance(exc, SesionRequeridaError):
        return FALTA_PERMISO
    if isinstance(exc, (SinConexionError, OSError, TimeoutError)) or type(exc).__name__ == "ServerNotFoundError":
        return SIN_INTERNET
    if any(s in texto for s in ("accessNotConfigured", "SERVICE_DISABLED", "has not been used", "is disabled")):
        return FALTA_GMAIL_API
    if "insufficient" in texto.lower() and "scope" in texto.lower():
        return FALTA_PERMISO
    return f"Google no lo mandó: {texto[:200]}"


def mandar_pendientes(repo: Repositorio, config: ConfigSistema, fabrica: Callable[[], Enviador] | None,
                      ahora: datetime, *, solo: Sequence[int] | None = None) -> ResultadoCorreos:
    """Manda los mails que faltan y ya toca intentar. Si no se puede, quedan para después, cada vez más espaciado.

    ``solo``: estos, ya (recién encolados desde la pantalla).
    """
    if solo is not None:
        pendientes = [c for c in sin_mandar(repo) if c.id in solo]
    else:
        listos = {f["id"] for f in repo.conexion.execute(
            "SELECT id FROM correos WHERE enviado IS NULL AND (proximo_intento IS NULL OR proximo_intento <= ?)",
            (a_texto(ahora),))}
        pendientes = [c for c in sin_mandar(repo) if c.id in listos]
    pendientes = pendientes[:POR_PASADA]
    if not pendientes:
        return ResultadoCorreos([], None, None)
    if fabrica is None:
        return ResultadoCorreos([], None, "El sistema no tiene conexión con Google configurada.")
    enviados: list[Correo] = []
    para = None
    try:
        enviador = fabrica()
        del_calendario = mail_del_calendario(config) or (None if all(c.destino for c in pendientes)
                                                         else enviador.mi_mail())
        for c in pendientes:
            para = c.destino or del_calendario
            if c.adjunto is not None:
                enviador.enviar(para, c.asunto, c.cuerpo, adjunto=(c.adjunto_nombre or "adjunto.pdf", c.adjunto))
            else:
                enviador.enviar(para, c.asunto, c.cuerpo)
            # El PDF ya salió: no hace falta guardarlo (se puede volver a armar desde el resumen).
            repo.conexion.execute("UPDATE correos SET enviado = ?, para = ?, ultimo_error = NULL, adjunto = NULL "
                                  "WHERE id = ?", (a_texto(ahora), para, c.id))
            repo.commit()
            enviados.append(obtener(repo, c.id))
    except Exception as exc:  # noqa: BLE001 - un mail que no sale no puede frenar nada
        motivo = _por_que(exc)
        for c in pendientes:
            if any(e.id == c.id for e in enviados):
                continue
            intentos = c.intentos + 1
            espera = min(timedelta(minutes=2 ** min(intentos, 10)), ESPERA_MAXIMA)
            repo.conexion.execute(
                "UPDATE correos SET intentos = ?, ultimo_error = ?, proximo_intento = ? WHERE id = ?",
                (intentos, motivo, a_texto(ahora + espera), c.id))
        repo.commit()
        return ResultadoCorreos(enviados, para, motivo)
    return ResultadoCorreos(enviados, para, None)


# ==================================================================== textos
PIE = ("Este mail lo manda el sistema de turnos cuando se cambia algo en Nosotras → Avanzados (feriados, días sin "
       "trabajar u horario del local). Lo que se cambia en Empleadas no manda mail.")
_DIAS_CORTOS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")
_DIAS = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")


def cuerpo_del_mail(cambio: str, ahora: datetime) -> str:
    cuando = f"{_DIAS_CORTOS[ahora.weekday()]} {ahora.day}/{ahora.month}/{ahora.year} a las {ahora:%H:%M}"
    return f"Hola,\n\nSe cambió algo en el sistema de turnos (Nosotras → Avanzados), el {cuando}:\n\n{cambio}\n\n—\n{PIE}\n"


def _hora(h) -> str:  # noqa: ANN001
    return f"{h.hour}:{h.minute:02d}"


def _dia_del_local(h) -> str:  # noqa: ANN001
    if h is None:
        return "no abre"
    return f"de {_hora(h.abre)} a {_hora(h.cierra)}, último turno {_hora(h.ultimo_turno)}"


def cambios_del_horario_local(antes, despues) -> list[str]:  # noqa: ANN001
    """Renglones con lo que cambió del horario del local («- Sábado: antes no abre; ahora de 9:00 a 13:00, …»).

    Si antes no estaba guardado, todos los días. Si no cambió nada, ninguno.
    """
    if antes is None:
        return [f"- {_DIAS[d]}: {_dia_del_local(despues.get(d))}." for d in range(7)]
    return [f"- {_DIAS[d]}: antes {_dia_del_local(antes.get(d))}; ahora {_dia_del_local(despues.get(d))}."
            for d in range(7) if antes.get(d) != despues.get(d)]
