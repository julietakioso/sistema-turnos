"""Alta, edición y baja de empleadas desde la pestaña Nosotras (RF7, v1.4).

``config.json`` sigue siendo la fuente de verdad de las empleadas (RNF2): cada cambio se valida,
se guarda de forma atómica y se copia a la tabla ``empleadas``. La sincronización toma la config
nueva en la pasada siguiente y recalcula los ``LIBRE``.

- **Alta:** nombre único (sin distinguir mayúsculas ni tildes), un color de Google que no tenga
  otra empleada, duración habitual y al menos un día con horario. Su número interno nunca repite
  el de una empleada borrada, porque sus turnos viejos la siguen nombrando.
- **Cambio de nombre:** el nombre anterior se sigue reconociendo en los títulos, y la sincronización
  los pasa al nombre nuevo (si no, quedaría pegado al nombre de la clienta).
- **Cambio de color:** el color anterior se sigue reconociendo como suyo, para que los turnos ya
  cargados con ese color no queden sin empleada; la sincronización los pasa al color nuevo.
  Un color que todavía está en turnos futuros de otra empleada no se puede elegir: si no, esos
  turnos pasarían a ser de la empleada nueva.
- **Baja:** nunca borra turnos. Sus turnos desde ahora pasan a verificación para pasarlos a otra
  empleada, sus ``LIBRE`` futuros los borra la sincronización y su color queda libre.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from collections.abc import Mapping
from datetime import date, datetime, time, timedelta
from pathlib import Path

from turnos.config import ConfigError, cargar_config, guardar_config
from turnos.modelos import (
    ConfigSistema,
    Empleada,
    EstadoTurno,
    FranjaHoraria,
    MotivoVerificacion,
    clave_de_nombre,
    empleada_por_nombre,
)
from turnos.repositorio import Repositorio, TurnoGuardado, a_texto, de_texto
from turnos.sincronizacion import firma_baja
from turnos.titulos import normalizar_texto_busqueda

DIAS = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")
DIAS_CORTOS = ("Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom")
BLOQUES = {60: "1h", 90: "1h30", 120: "2h"}
HORIZONTE_TURNOS = timedelta(days=800)
_HORA = re.compile(r"^\s*(\d{1,2})(?:[:.]?(\d{2}))?\s*$")

# Nombres que muestra Google Calendar para la paleta clásica (colors.get).
NOMBRES_COLORES_CLASICOS = {
    "1": "Lavanda", "2": "Salvia", "3": "Uva", "4": "Flamenco", "5": "Banana", "6": "Mandarina",
    "7": "Pavo real", "8": "Grafito", "9": "Arándano", "10": "Albahaca", "11": "Tomate",
}
# Los 24 colores de Google Calendar (etiquetas que vienen sin nombre), por su color.
NOMBRES_POR_COLOR = {
    "#d50000": "Tomate", "#e67c73": "Flamenco", "#f4511e": "Mandarina", "#f6bf26": "Banana",
    "#33b679": "Salvia", "#0b8043": "Albahaca", "#039be5": "Pavo real", "#3f51b5": "Arándano",
    "#7986cb": "Lavanda", "#8e24aa": "Uva", "#616161": "Grafito", "#d81b60": "Flor de cerezo",
    "#ef6c00": "Calabaza", "#c0ca33": "Aguacate", "#009688": "Eucalipto", "#4285f4": "Cobalto",
    "#9e69af": "Amatista", "#a79b8e": "Abedul", "#ad1457": "Radicchio", "#e4c441": "Cidra",
    "#7cb342": "Pistacho", "#b39ddb": "Glicina", "#f09300": "Mango", "#795548": "Cacao",
}
# Paleta clásica (colorId) con los tonos que muestra hoy Google Calendar.
HEX_CLASICOS = {
    "1": "#7986cb", "2": "#33b679", "3": "#8e24aa", "4": "#e67c73", "5": "#f6bf26", "6": "#f4511e",
    "7": "#039be5", "8": "#616161", "9": "#3f51b5", "10": "#0b8043", "11": "#d50000",
}
CLAVE_COLORES = "colores_google"
COLORES_VIGENTES = timedelta(hours=6)


class DatosEmpleadaInvalidosError(ValueError):
    def __init__(self, errores: dict[str, str]) -> None:
        super().__init__("Revisá los datos marcados.")
        self.errores = errores


class BajaNoPermitidaError(ValueError):
    pass


# ==================================================================== horarios
def leer_hora(texto: str | None) -> time | None:
    """'9', '9:30', '09:30' o '0930' → hora. None si no es una hora válida."""
    coincide = _HORA.match(texto or "")
    if not coincide:
        return None
    horas, minutos = int(coincide.group(1)), int(coincide.group(2) or 0)
    if horas > 23 or minutos > 59:
        return None
    return time(horas, minutos)


def texto_hora(valor: time) -> str:
    return f"{valor.hour}:{valor.minute:02d}"


def resumen_horario(empleada: Empleada, fecha: date | None = None) -> list[tuple[str, str]]:
    """[('Lun', '9:00–13:00 y 15:00–19:00'), ...] para mostrar en la lista: el que rige ``fecha`` (si no, el habitual)."""
    return resumen_semana(empleada.horario_semanal(fecha) if fecha else empleada.horarios_por_dia)


def resumen_semana(horarios: Mapping[int, tuple[FranjaHoraria, ...]]) -> list[tuple[str, str]]:
    return [
        (DIAS_CORTOS[dia], texto_franjas(franjas))
        for dia, franjas in sorted(horarios.items())
        if franjas
    ]


def texto_franjas(franjas: tuple[FranjaHoraria, ...]) -> str:
    """«9:00–13:00 y 15:00–19:00»."""
    return " y ".join(f"{texto_hora(f.inicio)}–{texto_hora(f.fin)}" for f in franjas)


def _leer_horarios(horarios: dict[int, list[tuple[str, str]]], errores: dict[str, str]) -> dict[int, tuple[FranjaHoraria, ...]]:
    resultado: dict[int, tuple[FranjaHoraria, ...]] = {}
    for dia, pares in sorted(horarios.items()):
        franjas: list[FranjaHoraria] = []
        problema = None
        for desde_txt, hasta_txt in pares:
            if not (desde_txt or "").strip() and not (hasta_txt or "").strip():
                continue
            desde, hasta = leer_hora(desde_txt), leer_hora(hasta_txt)
            if desde is None or hasta is None:
                problema = "Completá las dos horas de cada franja, así: 9:00 a 13:00."
            elif desde.minute % 15 or hasta.minute % 15:
                problema = "Usá horarios en punto, y cuarto, y media o menos cuarto."
            elif desde >= hasta:
                problema = f"La franja {texto_hora(desde)} a {texto_hora(hasta)} termina antes de empezar."
            else:
                franjas.append(FranjaHoraria(desde, hasta))
            if problema:
                break
        if problema is None and not franjas:
            problema = "Cargá el horario de este día o destildalo."
        franjas.sort(key=lambda f: f.inicio)
        for anterior, actual in zip(franjas, franjas[1:]):
            if problema is None and actual.inicio < anterior.fin:
                problema = (f"Las franjas {texto_hora(anterior.inicio)}–{texto_hora(anterior.fin)} y "
                            f"{texto_hora(actual.inicio)}–{texto_hora(actual.fin)} se pisan.")
        if problema:
            errores[f"dia_{dia}"] = problema
        else:
            resultado[dia] = tuple(franjas)
    return resultado


# ==================================================================== colores de Google
@dataclass(frozen=True)
class OpcionColor:
    id: str
    fondo: str
    nombre: str | None = None


def colores_de_google(cliente) -> list[OpcionColor]:  # noqa: ANN001
    """Colores para elegir: las etiquetas del calendario (los 24 de Google) o, si no tiene, la paleta clásica."""
    etiquetas = cliente.obtener_etiquetas_color()
    if etiquetas:
        return [OpcionColor(e.id, e.fondo, e.nombre) for e in etiquetas if e.id]
    return [OpcionColor(c.id, c.fondo, NOMBRES_COLORES_CLASICOS.get(c.id))
            for c in cliente.obtener_paleta_colores().values()]


def nombre_de_color(opcion: OpcionColor) -> str | None:
    """El nombre que le puso Google o, si la etiqueta no tiene, el del color estándar."""
    return opcion.nombre or NOMBRES_POR_COLOR.get((opcion.fondo or "").lower())


def colores_guardados(repo: Repositorio) -> tuple[list[OpcionColor], datetime | None]:
    try:
        datos = json.loads(repo.leer_estado(CLAVE_COLORES) or "{}")
        colores = [OpcionColor(str(c["id"]), str(c.get("fondo") or ""), c.get("nombre")) for c in datos.get("colores", [])]
        return colores, de_texto(datos["leidos"], repo.tz) if datos.get("leidos") else None
    except (ValueError, KeyError, TypeError):
        return [], None


def guardar_colores(repo: Repositorio, colores: list[OpcionColor], ahora: datetime) -> None:
    repo.guardar_estado(CLAVE_COLORES, json.dumps(
        {"leidos": a_texto(ahora), "colores": [{"id": c.id, "fondo": c.fondo, "nombre": c.nombre} for c in colores]},
        ensure_ascii=False,
    ))
    repo.commit()


def colores_disponibles(repo: Repositorio, leer: Callable[[], list[OpcionColor]] | None,
                        ahora: datetime) -> tuple[list[OpcionColor], bool]:
    """Colores de Google con copia local: se releen cada tanto y, sin conexión, se usa la copia.

    Devuelve los colores y si están al día (False si no se pudieron leer y se usó la copia).
    """
    guardados, leidos = colores_guardados(repo)
    if leer is None or (guardados and leidos is not None and ahora - leidos < COLORES_VIGENTES):
        return guardados, True
    try:
        nuevos = leer()
    except Exception:  # sin conexión, sesión vencida, etc.: sirve la copia
        return guardados, False
    if nuevos:
        guardar_colores(repo, nuevos, ahora)
        return nuevos, True
    return guardados, False


# ==================================================================== alta, edición y baja
def proximo_id(config: ConfigSistema, repo: Repositorio) -> int:
    en_base = repo.conexion.execute("SELECT MAX(id) FROM empleadas").fetchone()[0] or 0
    return max([en_base, *(e.id for e in config.empleadas)]) + 1


def nombres_guardados(repo: Repositorio) -> dict[int, str]:
    """Nombres de todas las empleadas que pasaron por el sistema, también las borradas."""
    return {f["id"]: f["nombre"] for f in repo.conexion.execute("SELECT id, nombre FROM empleadas")}


def colores_de_sus_turnos(repo: Repositorio, empleada: Empleada) -> list[tuple[str, int]]:
    """Colores de los turnos del Calendar que terminan con su nombre («… - Juli»), del más usado al menos.

    El nombre se mira solo después del último guion y sin distinguir mayúsculas ni tildes, así
    «Julieta Martínez - Juli» cuenta para Juli pero «Julieta Martínez» no.
    """
    nombres = {clave_de_nombre(n) for n in (empleada.nombre, *empleada.nombres_anteriores)}
    cuenta: Counter[str] = Counter()
    for fila in repo.conexion.execute("SELECT titulo, color FROM turnos WHERE color IS NOT NULL"):
        partes = [p for p in re.split(r"\s*[-–—]\s*", fila["titulo"] or "") if p.strip()]
        if len(partes) >= 2 and clave_de_nombre(partes[-1]) in nombres:
            cuenta[fila["color"]] += 1
    return cuenta.most_common()


def colores_con_turnos_de_otras(repo: Repositorio, empleada_id: int | None, ahora: datetime) -> dict[str, tuple[str, int]]:
    """Color → (nombre, cantidad) de turnos futuros que lo llevan y son de otra empleada.

    Ese color no se puede dar a otra: la sincronización tomaría esos turnos como de ella.
    """
    nombres = nombres_guardados(repo)
    resultado: dict[str, tuple[str, int]] = {}
    for g in repo.turnos_entre(ahora, ahora + HORIZONTE_TURNOS):
        t = g.turno
        if t.inicio < ahora or not g.color or t.empleada_id is None or t.empleada_id == empleada_id:
            continue
        nombre, cantidad = resultado.get(g.color, (nombres.get(t.empleada_id, "otra empleada"), 0))
        resultado[g.color] = (nombre, cantidad + 1)
    return resultado


def guardar_empleada(
    ruta_config: str | Path,
    repo: Repositorio,
    *,
    nombre: str,
    color: str,
    bloque: str | int,
    horarios: dict[int, list[tuple[str, str]]],
    empleada_id: int | None = None,
    ahora: datetime | None = None,
) -> Empleada:
    """Agrega una empleada nueva o guarda los cambios de una existente (``empleada_id``)."""
    config = cargar_config(ruta_config)
    ahora = ahora or datetime.now(config.zona_horaria)
    existente = None
    if empleada_id is not None:
        existente = next((e for e in config.empleadas if e.id == empleada_id), None)
        if existente is None:
            raise KeyError(f"No existe la empleada {empleada_id}.")

    errores: dict[str, str] = {}
    nombre_limpio = " ".join((nombre or "").split())
    if not nombre_limpio:
        errores["nombre"] = "Falta el nombre."
    elif re.search(r"[-–—]", nombre_limpio):
        errores["nombre"] = "Sin guiones: en el Calendar el guion separa a la clienta de la empleada."
    else:
        igual = next((e for e in config.empleadas if e.id != empleada_id
                      and normalizar_texto_busqueda(e.nombre) == normalizar_texto_busqueda(nombre_limpio)), None)
        if igual is not None:
            errores["nombre"] = f"Ya hay una empleada que se llama {igual.nombre}."
    color = (color or "").strip()
    if not color:
        errores["color"] = "Elegí un color."
    else:
        duena = next((e for e in config.empleadas if e.id != empleada_id and e.color_id == color), None)
        en_turnos = colores_con_turnos_de_otras(repo, empleada_id, ahora).get(color)
        if duena is not None:
            errores["color"] = f"Ese color ya es de {duena.nombre}."
        elif en_turnos is not None:
            nombre_otra, cantidad = en_turnos
            errores["color"] = (f"Ese color todavía está en {cantidad} turno{'s' if cantidad != 1 else ''} de "
                                f"{nombre_otra} desde hoy: si lo usa otra, pasarían a ser de ella. "
                                "Se libera cuando esos turnos tengan otro color.")
    try:
        bloque_min = int(bloque)
    except (TypeError, ValueError):
        bloque_min = 0
    actual = existente.bloque_habitual_min if existente else None
    if bloque_min not in BLOQUES and bloque_min != actual:
        errores["bloque"] = "Elegí 1h, 1h30 o 2h."
    horarios_ok = _leer_horarios(horarios, errores)
    if not horarios_ok and not any(k.startswith("dia_") for k in errores):
        errores["horarios"] = "Marcá al menos un día y cargá su horario."
    if errores:
        raise DatosEmpleadaInvalidosError(errores)

    anteriores = list(existente.colores_anteriores) if existente else []
    if existente is not None and existente.color_id != color:
        anteriores.append(existente.color_id)
    nombres_viejos = list(existente.nombres_anteriores) if existente else []
    if existente is not None and clave_de_nombre(existente.nombre) != clave_de_nombre(nombre_limpio):
        nombres_viejos.append(existente.nombre)  # los títulos que lo dicen se pasan al nombre nuevo
    # El horario del formulario es el de hoy en adelante; los cambios por fecha que vienen se conservan.
    hoy = ahora.astimezone(config.zona_horaria).date()
    al_dia = existente.al_dia(hoy) if existente else None
    nueva = Empleada(
        id=existente.id if existente else proximo_id(config, repo),
        nombre=nombre_limpio,
        color_id=color,
        bloque_habitual_min=bloque_min,
        horarios_por_dia=horarios_ok,
        colores_anteriores=tuple(anteriores),
        nombres_anteriores=tuple(nombres_viejos),
        cambios_de_horario=al_dia.cambios_de_horario if al_dia else (),
        dias_especiales=al_dia.dias_especiales if al_dia else (),
    )
    empleadas = [
        nueva if e.id == nueva.id else replace(
            e,
            colores_anteriores=tuple(c for c in e.colores_anteriores if c != color),
            nombres_anteriores=tuple(n for n in e.nombres_anteriores
                                     if clave_de_nombre(n) != clave_de_nombre(nombre_limpio)),
        )
        for e in config.empleadas
    ]
    if existente is None:
        empleadas.append(nueva)
    actualizada = replace(config, empleadas=tuple(empleadas))
    if existente is not None and _es_la_de_sin_color(config, existente.id):
        actualizada = replace(actualizada, sin_color_de=nueva.nombre)  # si le cambian el nombre, sigue siendo ella
    _guardar(actualizada, ruta_config, repo)
    return nueva


def _es_la_de_sin_color(config: ConfigSistema, empleada_id: int) -> bool:
    """Es la empleada de «sin_color_de» (los turnos sin color se leen como de ella)."""
    emp = empleada_por_nombre(config.sin_color_de, config.empleadas) if config.sin_color_de else None
    return emp is not None and emp.id == empleada_id


def turnos_desde(repo: Repositorio, config: ConfigSistema, empleada_id: int, ahora: datetime) -> list[TurnoGuardado]:
    """Turnos activos de la empleada que todavía no empezaron (desde la fecha de implementación)."""
    return [
        g for g in repo.turnos_entre(ahora, ahora + HORIZONTE_TURNOS)
        if g.turno.empleada_id == empleada_id and g.turno.inicio >= ahora
        and g.turno.inicio.date() >= config.fecha_implementacion
    ]


def borrar_empleada(ruta_config: str | Path, repo: Repositorio, empleada_id: int,
                    ahora: datetime | None = None) -> list[TurnoGuardado]:
    """Saca a la empleada de la config. Devuelve sus turnos desde ahora, que quedan para verificar."""
    config = cargar_config(ruta_config)
    ahora = ahora or datetime.now(config.zona_horaria)
    if not any(e.id == empleada_id for e in config.empleadas):
        raise KeyError(f"No existe la empleada {empleada_id}.")
    if len(config.empleadas) == 1:
        raise BajaNoPermitidaError("Tiene que quedar al menos una empleada.")
    sin_ella = replace(config, empleadas=tuple(e for e in config.empleadas if e.id != empleada_id))
    if _es_la_de_sin_color(config, empleada_id):
        sin_ella = replace(sin_ella, sin_color_de="", sin_color_hasta=None)  # el pasaje era de ella: no queda
    _guardar(sin_ella, ruta_config, repo)
    turnos = turnos_desde(repo, config, empleada_id, ahora)
    for g in turnos:
        if g.turno.estado == EstadoTurno.ACTIVO and not repo.existe_firma(firma_baja(g.turno)):
            repo.crear_verificacion(MotivoVerificacion.EMPLEADA_DE_BAJA, ahora, turno_ids=[g.turno.id],
                                    titulo_original=g.titulo, firma=firma_baja(g.turno))
    repo.commit()
    return turnos


def _guardar(config: ConfigSistema, ruta_config: str | Path, repo: Repositorio) -> None:
    try:
        guardar_config(config, ruta_config)
    except ConfigError as exc:
        raise DatosEmpleadaInvalidosError({"general": f"No se pudo guardar: {exc}"}) from exc
    repo.sincronizar_empleadas(config.empleadas)
    repo.commit()
