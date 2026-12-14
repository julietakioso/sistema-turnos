"""Lectura y escritura de la copia local de turnos, LIBRE, bloqueos y verificaciones (Etapa 3).

La sincronización compara lo que hay en el Calendar contra esta copia para saber qué cambió
(RF10). Por eso, además de los datos del turno, se guarda el último título y color vistos en el
Calendar: si coinciden, el evento no cambió (y así se ignoran los cambios propios, RF12).
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from turnos.clientas import listar_clientas
from turnos.modelos import (
    Bloqueo,
    BloqueLibre,
    Clienta,
    Empleada,
    EstadoTurno,
    EstadoVerificacion,
    MotivoVerificacion,
    Turno,
)

ORIGEN_CALENDAR = "calendar"  # cargado o editado a mano en Google Calendar
ORIGEN_SISTEMA = "sistema"  # agendado o confirmado desde el sistema
# Propiedades privadas que el sistema deja en los eventos de los turnos que agenda (extendedProperties).
PROP_ORIGEN = "origen"
PROP_CLIENTA = "clienta_id"
PROP_GRUPO = "grupo_id"
# LIBRE armado por el sistema (no «origen»: si alguien lo ocupa escribiendo un nombre, el turno es de a mano).
PROP_LIBRE = "libre_del_sistema"
RESTO_DE_LIBRE_EXTRA = "resto"  # valor de PROP_LIBRE en el pedazo que queda de un LIBRE puesto a mano fuera de horario


def a_texto(momento: datetime) -> str:
    """Fecha y hora en UTC (ISO 8601), para guardar y comparar como texto."""
    if momento.tzinfo is None:
        raise ValueError("La fecha no tiene zona horaria.")
    return momento.astimezone(timezone.utc).isoformat(timespec="seconds")


def de_texto(texto: str, tz: ZoneInfo) -> datetime:
    return datetime.fromisoformat(texto).astimezone(tz)


@dataclass(frozen=True)
class TurnoGuardado:
    turno: Turno
    titulo: str
    color: str | None
    origen: str


@dataclass(frozen=True)
class LibreGuardado:
    bloque: BloqueLibre
    titulo: str
    color: str | None
    # Lo arma el sistema (lo creó, o estaba en su horario y lo mantiene); si no, se puso a mano fuera de horario.
    del_sistema: bool = False


@dataclass(frozen=True)
class BloqueoGuardado:
    bloqueo: Bloqueo
    titulo: str
    color: str | None


@dataclass(frozen=True)
class VerificacionGuardada:
    id: int
    motivo: MotivoVerificacion
    estado: EstadoVerificacion
    titulo_original: str
    turno_ids: tuple[int, ...]
    clienta_sugerida_id: int | None
    firma: str | None
    creada: datetime


CLAVE_LIBERADOS = "liberados_en_curso"  # ratos de turnos ya empezados que se movieron (LIBRE al instante)
# Lo que se eligió en Verificación en solo lectura (ver decisiones_solo_lectura en base_datos.py).
DECISION_CLIENTA = "clienta"  # el turno es de esta clienta
DECISION_DEJAR = "dejar"  # «Dejar así»: una clienta que no se carga
DECISION_IGNORAR = "ignorar"  # no ocupa a nadie


@dataclass(frozen=True)
class DecisionSoloLectura:
    titulo: str  # el del evento cuando se decidió
    tipo: str
    clienta_id: int | None = None
    servicio: str | None = None


class Repositorio:
    """Acceso a la base local. No hace commit: lo decide quien la usa (una sincronización entera
    o cada escritura en el Calendar), para que un corte deje la base en un estado coherente."""

    def __init__(self, conexion: sqlite3.Connection, tz: ZoneInfo) -> None:
        self.conexion = conexion
        self.tz = tz

    def commit(self) -> None:
        self.conexion.commit()

    # ---------------------------------------------------------------- empleadas
    def sincronizar_empleadas(self, empleadas: Sequence[Empleada]) -> None:
        """Copia las empleadas de config.json (fuente de verdad, RNF2) a la tabla EMPLEADAS.

        No borra a las que ya no están, porque sus turnos viejos las siguen nombrando; solo les
        libera el color para que otra pueda usarlo.
        """
        c = self.conexion
        ids = {e.id for e in empleadas}
        # Colores temporales primero: así dos empleadas pueden intercambiar colores sin chocar.
        for fila in c.execute("SELECT id FROM empleadas").fetchall():
            c.execute("UPDATE empleadas SET color_id = ? WHERE id = ?", (f"~{fila['id']}", fila["id"]))
        for e in empleadas:
            c.execute(
                """INSERT INTO empleadas (id, nombre, color_id, bloque_habitual_min) VALUES (?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET nombre = excluded.nombre, color_id = excluded.color_id,
                   bloque_habitual_min = excluded.bloque_habitual_min""",
                (e.id, e.nombre, e.color_id, e.bloque_habitual_min),
            )
        for fila in c.execute("SELECT id FROM empleadas").fetchall():
            if fila["id"] not in ids:
                c.execute("UPDATE empleadas SET color_id = ? WHERE id = ?", (f"~baja-{fila['id']}", fila["id"]))

    def nombres_de_empleadas(self) -> dict[int, str]:
        """Todas las que tuvieron turnos, también las que se borraron en Nosotras."""
        return {f["id"]: f["nombre"] for f in self.conexion.execute("SELECT id, nombre FROM empleadas")}

    def clientas(self) -> list[Clienta]:
        return listar_clientas(self.conexion)

    # ---------------------------------------------------------------- turnos
    def _turno(self, fila: sqlite3.Row) -> TurnoGuardado:
        turno = Turno(
            inicio=de_texto(fila["inicio"], self.tz),
            fin=de_texto(fila["fin"], self.tz),
            id=fila["id"],
            clienta_id=fila["clienta_id"],
            empleada_id=fila["empleada_id"],
            evento_google_id=fila["evento_google_id"],
            servicio=fila["servicio"],
            estado=EstadoTurno(fila["estado"]),
            grupo_id=fila["grupo_id"],
            empleada_conflicto_id=fila["empleada_conflicto_id"],
        )
        return TurnoGuardado(turno=turno, titulo=fila["titulo"], color=fila["color"], origen=fila["origen"])

    def obtener_turno(self, turno_id: int) -> TurnoGuardado:
        fila = self.conexion.execute("SELECT * FROM turnos WHERE id = ?", (turno_id,)).fetchone()
        if fila is None:
            raise KeyError(f"No existe el turno {turno_id}.")
        return self._turno(fila)

    def turnos_con_evento(self) -> dict[str, TurnoGuardado]:
        """Turnos vigentes (activos o ignorados) que siguen ligados a un evento del Calendar."""
        filas = self.conexion.execute(
            "SELECT * FROM turnos WHERE evento_google_id IS NOT NULL AND estado != 'cancelado'"
        )
        return {f["evento_google_id"]: self._turno(f) for f in filas}

    def turnos_entre(
        self, desde: datetime, hasta: datetime, estados: Iterable[EstadoTurno] = (EstadoTurno.ACTIVO,)
    ) -> list[TurnoGuardado]:
        """Turnos que se superponen con [desde, hasta), en orden de inicio."""
        estados = [e.value for e in estados]
        marcas = ",".join("?" * len(estados))
        filas = self.conexion.execute(
            f"SELECT * FROM turnos WHERE inicio < ? AND fin > ? AND estado IN ({marcas}) ORDER BY inicio, id",
            (a_texto(hasta), a_texto(desde), *estados),
        )
        return [self._turno(f) for f in filas]

    def insertar_turno(self, turno: Turno, titulo: str, color: str | None, origen: str) -> TurnoGuardado:
        cursor = self.conexion.execute(
            """INSERT INTO turnos (clienta_id, empleada_id, empleada_conflicto_id, evento_google_id, inicio, fin,
                                   servicio, estado, grupo_id, titulo, color, origen)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (turno.clienta_id, turno.empleada_id, turno.empleada_conflicto_id, turno.evento_google_id,
             a_texto(turno.inicio), a_texto(turno.fin), turno.servicio, turno.estado.value, turno.grupo_id,
             titulo, color, origen),
        )
        return self.obtener_turno(cursor.lastrowid)

    def actualizar_turno(self, turno: Turno, titulo: str, color: str | None, origen: str) -> TurnoGuardado:
        if turno.id is None:
            raise ValueError("El turno no tiene id.")
        self.conexion.execute(
            """UPDATE turnos SET clienta_id = ?, empleada_id = ?, empleada_conflicto_id = ?, evento_google_id = ?,
                   inicio = ?, fin = ?, servicio = ?, estado = ?, grupo_id = ?, titulo = ?, color = ?, origen = ?
               WHERE id = ?""",
            (turno.clienta_id, turno.empleada_id, turno.empleada_conflicto_id, turno.evento_google_id,
             a_texto(turno.inicio), a_texto(turno.fin), turno.servicio, turno.estado.value, turno.grupo_id,
             titulo, color, origen, turno.id),
        )
        return self.obtener_turno(turno.id)

    def cambiar_evento_de_turno(self, evento_viejo: str, evento_nuevo: str) -> None:
        """El turno pasa a estar ligado a otro evento (migración de LIBRE repetidos, RF8)."""
        self.conexion.execute(
            "UPDATE turnos SET evento_google_id = ? WHERE evento_google_id = ?", (evento_nuevo, evento_viejo)
        )

    def turnos_del_grupo(self, grupo_id: str) -> list[TurnoGuardado]:
        """Turnos activos de un turno seguido con dos empleadas (RF6)."""
        filas = self.conexion.execute(
            "SELECT * FROM turnos WHERE grupo_id = ? AND estado = 'activo' ORDER BY inicio, id", (grupo_id,)
        )
        return [self._turno(f) for f in filas]

    def cancelar_turno(self, turno_id: int) -> None:
        """Cancela el turno y lo suelta del evento (RF10): así el ID puede volver a usarse."""
        self.conexion.execute(
            "UPDATE turnos SET estado = 'cancelado', evento_google_id = NULL WHERE id = ?", (turno_id,)
        )

    # ---------------------------------------------------------------- LIBRE
    def _libre(self, fila: sqlite3.Row) -> LibreGuardado:
        bloque = BloqueLibre(
            empleada_id=fila["empleada_id"],
            inicio=de_texto(fila["inicio"], self.tz),
            fin=de_texto(fila["fin"], self.tz),
            id=fila["id"],
            evento_google_id=fila["evento_google_id"],
        )
        return LibreGuardado(bloque=bloque, titulo=fila["titulo"], color=fila["color"],
                             del_sistema=bool(fila["del_sistema"]))

    def libres_con_evento(self) -> dict[str, LibreGuardado]:
        filas = self.conexion.execute("SELECT * FROM bloques_libres WHERE evento_google_id IS NOT NULL")
        return {f["evento_google_id"]: self._libre(f) for f in filas}

    def libres_entre(self, desde: datetime, hasta: datetime, empleada_id: int | None = None) -> list[LibreGuardado]:
        consulta = "SELECT * FROM bloques_libres WHERE inicio < ? AND fin > ?"
        parametros: list[object] = [a_texto(hasta), a_texto(desde)]
        if empleada_id is not None:
            consulta += " AND empleada_id = ?"
            parametros.append(empleada_id)
        filas = self.conexion.execute(consulta + " ORDER BY inicio, id", parametros)
        return [self._libre(f) for f in filas]

    def insertar_libre(self, bloque: BloqueLibre, titulo: str = "LIBRE", color: str | None = None,
                       del_sistema: bool = False) -> LibreGuardado:
        cursor = self.conexion.execute(
            "INSERT INTO bloques_libres (empleada_id, evento_google_id, inicio, fin, titulo, color, del_sistema) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (bloque.empleada_id, bloque.evento_google_id, a_texto(bloque.inicio), a_texto(bloque.fin), titulo, color,
             int(del_sistema)),
        )
        fila = self.conexion.execute("SELECT * FROM bloques_libres WHERE id = ?", (cursor.lastrowid,)).fetchone()
        return self._libre(fila)

    def marcar_libre_del_sistema(self, libre_id: int) -> None:
        self.conexion.execute("UPDATE bloques_libres SET del_sistema = 1 WHERE id = ?", (libre_id,))

    def actualizar_libre(self, libre_id: int, *, empleada_id: int, inicio: datetime, fin: datetime,
                         titulo: str, color: str | None) -> None:
        self.conexion.execute(
            "UPDATE bloques_libres SET empleada_id = ?, inicio = ?, fin = ?, titulo = ?, color = ? WHERE id = ?",
            (empleada_id, a_texto(inicio), a_texto(fin), titulo, color, libre_id),
        )

    def borrar_libre(self, libre_id: int) -> None:
        self.conexion.execute("DELETE FROM bloques_libres WHERE id = ?", (libre_id,))

    # ---------------------------------------------------------------- bloqueos
    def _bloqueo(self, fila: sqlite3.Row) -> BloqueoGuardado:
        bloqueo = Bloqueo(
            inicio=de_texto(fila["inicio"], self.tz),
            fin=de_texto(fila["fin"], self.tz),
            empleada_id=fila["empleada_id"],
            id=fila["id"],
            evento_google_id=fila["evento_google_id"],
            motivo=fila["motivo"],
        )
        return BloqueoGuardado(bloqueo=bloqueo, titulo=fila["titulo"], color=fila["color"])

    def obtener_bloqueo(self, bloqueo_id: int) -> BloqueoGuardado | None:
        fila = self.conexion.execute("SELECT * FROM bloqueos WHERE id = ?", (bloqueo_id,)).fetchone()
        return None if fila is None else self._bloqueo(fila)

    def bloqueos_con_evento(self) -> dict[str, BloqueoGuardado]:
        filas = self.conexion.execute("SELECT * FROM bloqueos WHERE evento_google_id IS NOT NULL")
        return {f["evento_google_id"]: self._bloqueo(f) for f in filas}

    def bloqueos_entre(self, desde: datetime, hasta: datetime) -> list[BloqueoGuardado]:
        filas = self.conexion.execute(
            "SELECT * FROM bloqueos WHERE inicio < ? AND fin > ? ORDER BY inicio, id", (a_texto(hasta), a_texto(desde))
        )
        return [self._bloqueo(f) for f in filas]

    def insertar_bloqueo(self, bloqueo: Bloqueo, titulo: str = "", color: str | None = None) -> BloqueoGuardado:
        cursor = self.conexion.execute(
            "INSERT INTO bloqueos (empleada_id, evento_google_id, inicio, fin, motivo, titulo, color) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (bloqueo.empleada_id, bloqueo.evento_google_id, a_texto(bloqueo.inicio), a_texto(bloqueo.fin),
             bloqueo.motivo, titulo, color),
        )
        fila = self.conexion.execute("SELECT * FROM bloqueos WHERE id = ?", (cursor.lastrowid,)).fetchone()
        return self._bloqueo(fila)

    def actualizar_bloqueo(self, bloqueo: Bloqueo, titulo: str, color: str | None) -> None:
        self.conexion.execute(
            "UPDATE bloqueos SET empleada_id = ?, inicio = ?, fin = ?, motivo = ?, titulo = ?, color = ? WHERE id = ?",
            (bloqueo.empleada_id, a_texto(bloqueo.inicio), a_texto(bloqueo.fin), bloqueo.motivo, titulo, color,
             bloqueo.id),
        )

    def borrar_bloqueo(self, bloqueo_id: int) -> None:
        self.conexion.execute("DELETE FROM bloqueos WHERE id = ?", (bloqueo_id,))

    # ---------------------------------------------------------------- verificaciones
    def _verificacion(self, fila: sqlite3.Row) -> VerificacionGuardada:
        turno_ids = tuple(
            r["turno_id"] for r in self.conexion.execute(
                "SELECT turno_id FROM verificacion_turnos WHERE verificacion_id = ? ORDER BY turno_id", (fila["id"],)
            )
        )
        if not turno_ids and fila["turno_id"] is not None:
            turno_ids = (fila["turno_id"],)
        return VerificacionGuardada(
            id=fila["id"],
            motivo=MotivoVerificacion(fila["motivo"]),
            estado=EstadoVerificacion(fila["estado"]),
            titulo_original=fila["titulo_original"],
            turno_ids=turno_ids,
            clienta_sugerida_id=fila["clienta_sugerida_id"],
            firma=fila["firma"],
            creada=de_texto(fila["creada"], self.tz),
        )

    def crear_verificacion(
        self,
        motivo: MotivoVerificacion,
        ahora: datetime,
        *,
        turno_ids: Sequence[int] = (),
        titulo_original: str = "",
        clienta_sugerida_id: int | None = None,
        firma: str | None = None,
    ) -> VerificacionGuardada:
        turno_principal = turno_ids[0] if len(turno_ids) == 1 else None
        cursor = self.conexion.execute(
            """INSERT INTO verificaciones (turno_id, clienta_sugerida_id, titulo_original, motivo, estado, creada, firma)
               VALUES (?, ?, ?, ?, 'pendiente', ?, ?)""",
            (turno_principal, clienta_sugerida_id, titulo_original, motivo.value, a_texto(ahora), firma),
        )
        verif_id = cursor.lastrowid
        if len(turno_ids) > 1:
            self.conexion.executemany(
                "INSERT INTO verificacion_turnos (verificacion_id, turno_id) VALUES (?, ?)",
                [(verif_id, t) for t in turno_ids],
            )
        fila = self.conexion.execute("SELECT * FROM verificaciones WHERE id = ?", (verif_id,)).fetchone()
        return self._verificacion(fila)

    def verificaciones(
        self,
        estados: Iterable[EstadoVerificacion] = (EstadoVerificacion.PENDIENTE,),
        motivo: MotivoVerificacion | None = None,
    ) -> list[VerificacionGuardada]:
        estados = [e.value for e in estados]
        consulta = f"SELECT * FROM verificaciones WHERE estado IN ({','.join('?' * len(estados))})"
        parametros: list[object] = list(estados)
        if motivo is not None:
            consulta += " AND motivo = ?"
            parametros.append(motivo.value)
        return [self._verificacion(f) for f in self.conexion.execute(consulta + " ORDER BY id", parametros)]

    def verificaciones_de_turno(
        self, turno_id: int, estados: Iterable[EstadoVerificacion] = (EstadoVerificacion.PENDIENTE,)
    ) -> list[VerificacionGuardada]:
        # Solo las de ese turno (la sincronización pregunta por cada turno en cada pasada: traer todas tarda).
        estados = [e.value for e in estados]
        consulta = (f"SELECT * FROM verificaciones WHERE estado IN ({','.join('?' * len(estados))}) AND (turno_id = ?"
                    " OR id IN (SELECT verificacion_id FROM verificacion_turnos WHERE turno_id = ?)) ORDER BY id")
        filas = self.conexion.execute(consulta, [*estados, turno_id, turno_id]).fetchall()
        return [v for v in map(self._verificacion, filas) if turno_id in v.turno_ids]

    def cambiar_estado_verificacion(self, verificacion_id: int, estado: EstadoVerificacion) -> None:
        self.conexion.execute("UPDATE verificaciones SET estado = ? WHERE id = ?", (estado.value, verificacion_id))

    def existe_firma(self, firma: str) -> bool:
        """Hay un pendiente con esa firma (abierto, o cerrado con 'Dejar así')."""
        fila = self.conexion.execute(
            "SELECT 1 FROM verificaciones WHERE firma = ? AND estado IN ('pendiente', 'resuelta') LIMIT 1", (firma,)
        ).fetchone()
        return fila is not None

    # ---------------------------------------------------------------- estado de la sincronización
    def guardar_estado(self, clave: str, valor: str) -> None:
        self.conexion.execute(
            "INSERT INTO estado_sync (clave, valor) VALUES (?, ?) ON CONFLICT(clave) DO UPDATE SET valor = excluded.valor",
            (clave, valor),
        )

    def registrar_liberado(self, empleada_id: int, inicio: datetime, fin: datetime) -> None:
        """Un turno ya empezado se movió: su rato queda libre. Lo anota para que la sincronización lo vuelva a
        poner como LIBRE (los bloques que ya empezaron no los arma el cálculo de siempre)."""
        lista = self._liberados()
        lista.append([empleada_id, a_texto(inicio), a_texto(fin)])
        self.guardar_estado(CLAVE_LIBERADOS, json.dumps(lista))

    def _liberados(self) -> list[list]:
        try:
            lista = json.loads(self.leer_estado(CLAVE_LIBERADOS) or "[]")
        except ValueError:
            return []
        return lista if isinstance(lista, list) else []

    def liberados_en_curso(self, ahora: datetime) -> list[tuple[int, datetime, datetime]]:
        """Los ratos anotados con ``registrar_liberado`` que todavía no terminaron (los vencidos se descartan)."""
        anotados = self._liberados()
        vigentes = [(int(e), de_texto(i, self.tz), de_texto(f, self.tz)) for e, i, f in anotados
                    if de_texto(f, self.tz) > ahora]
        if len(vigentes) != len(anotados):
            self.guardar_estado(CLAVE_LIBERADOS, json.dumps([[e, a_texto(i), a_texto(f)] for e, i, f in vigentes]))
        return vigentes

    def guardar_decision_solo_lectura(self, g: TurnoGuardado, tipo: str, ahora: datetime, *,
                                      clienta_id: int | None = None, servicio: str | None = None) -> None:
        """Recuerda lo que se eligió en Verificación para este evento, con su título de ahora."""
        if not g.turno.evento_google_id:
            return
        self.conexion.execute(
            """INSERT OR REPLACE INTO decisiones_solo_lectura (evento_google_id, titulo, tipo, clienta_id, servicio,
                                                              hasta, creada) VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (g.turno.evento_google_id, g.titulo, tipo, clienta_id, servicio, a_texto(g.turno.fin), a_texto(ahora)),
        )

    def decisiones_solo_lectura(self, ahora: datetime) -> dict[str, DecisionSoloLectura]:
        """Las de turnos que todavía no terminaron, por evento (las viejas se borran)."""
        self.conexion.execute("DELETE FROM decisiones_solo_lectura WHERE hasta < ?", (a_texto(ahora),))
        return {f["evento_google_id"]: DecisionSoloLectura(f["titulo"], f["tipo"], f["clienta_id"], f["servicio"])
                for f in self.conexion.execute("SELECT * FROM decisiones_solo_lectura")}

    def leer_estado(self, clave: str) -> str | None:
        fila = self.conexion.execute("SELECT valor FROM estado_sync WHERE clave = ?", (clave,)).fetchone()
        return None if fila is None else fila["valor"]
