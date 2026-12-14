"""Motor de sincronización con Google Calendar (Etapa 3: RF9-RF13, RF15-RF17).

Una pasada (``Sincronizador.sincronizar``) hace esto:

1. Lee los eventos desde ahora hasta ``semanas_libre_adelante`` semanas (series ya expandidas).
2. Los compara con la copia local y detecta los casos manuales (RF10): turno nuevo o duplicado,
   ``LIBRE`` ocupado, turno modificado, cancelaciones (borrado o vuelta a ``LIBRE``/``Turno libre``)
   y bloqueos por convención. Si un evento registrado desaparece, pregunta por él antes de darlo
   por borrado (puede haberse movido fuera de la ventana).
3. Manda a verificación lo que no puede interpretar (RF15/RF17), los turnos superpuestos cargados
   a mano (un solo pendiente por grupo) y los turnos que quedan bajo un bloqueo.
4. Recalcula los ``LIBRE`` de cada empleada y día con la regla de RF9 y escribe solo las diferencias.
5. Normaliza el título y el color de los turnos futuros (RF15).

Mientras las empleadas sigan con los nombres de ejemplo (EmpleadaUno...), no toca ``LIBRE`` ni títulos.

Reglas de seguridad (RF12): solo crea, borra o corrige ``LIBRE`` y normaliza títulos y colores de
turnos futuros; nunca cambia horarios ni borra turnos con clienta, y nunca toca eventos que ya
empezaron. Antes de cada escritura vuelve a leer el evento y no escribe si cambió desde la lectura.

Con ``simular=True`` no escribe nada (ni en el Calendar ni en la base) y devuelve lo que haría.
Tampoco escribe en el Calendar en ``modo_solo_lectura`` (Etapa 7), y no toca los ``LIBRE`` mientras
en el calendario sigan las series ``LIBRE`` repetidas sin migrar (RF8).
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from itertools import combinations

from turnos.agenda import (
    antes_del_ultimo,
    calcular_bloques_libre_dia,
    detectar_turnos_afectados_por_bloqueo,
    diff_bloques_libre,
    partes_fuera_de_franja,
    restar_intervalos,
    verificar_fuera_de_franja,
)
from turnos.calendario_google import (
    ClienteCalendar,
    EventoCalendar,
    EventoCambiadoError,
    EventoNoEncontradoError,
    nuevo_id_evento,
)
from turnos.config import ConfigSistema, empleadas_de_ejemplo
from turnos.local import DIAS_PLURAL, cierres_del_local, ultimo_inicio_del_dia
from turnos.modelos import BloqueLibre, Bloqueo, Empleada, EstadoTurno, EstadoVerificacion, Intervalo, MotivoVerificacion, Turno
from turnos.repositorio import (
    DECISION_CLIENTA,
    DECISION_DEJAR,
    DECISION_IGNORAR,
    ORIGEN_CALENDAR,
    ORIGEN_SISTEMA,
    PROP_CLIENTA,
    PROP_GRUPO,
    PROP_LIBRE,
    RESTO_DE_LIBRE_EXTRA,
    PROP_ORIGEN,
    BloqueoGuardado,
    DecisionSoloLectura,
    LibreGuardado,
    Repositorio,
    TurnoGuardado,
    VerificacionGuardada,
    a_texto,
)
from turnos.titulos import (
    ResultadoInterpretacion,
    TipoEventoCalendar,
    clienta_que_lo_pidio,
    es_titulo_libre,
    interpretar_evento_calendar,
    normalizar_texto_busqueda,
)

TITULO_LIBRE = "LIBRE"
RESTO_MINIMO_LIBRE = timedelta(minutes=15)  # cancelado sobre la hora: vuelve a quedar libre si queda esto o más
CLAVE_EQUIVALENCIAS = "equivalencias_color"  # color pedido → como lo guarda Google
MAX_ESCRITURAS_POR_PASADA = 60  # el resto queda para la pasada siguiente (cuota de la API)
MAX_DETALLES = 15  # cuántos ejemplos mostrar de cada cosa en el resumen

# Motivos que salen de interpretar el título; si al editarlo dejan de aplicar, se resuelven solos.
MOTIVOS_DE_TITULO = frozenset({
    MotivoVerificacion.NOMBRE_DESCONOCIDO,
    MotivoVerificacion.NOMBRE_COMPUESTO,
    MotivoVerificacion.CONFLICTO_EMPLEADA,
    MotivoVerificacion.SIN_COLOR,
    MotivoVerificacion.TITULO_INVALIDO,
    MotivoVerificacion.TELEFONO_EXISTENTE,
    MotivoVerificacion.TELEFONO_NUEVO,
})

# Los de la clienta del turno (los mismos que resuelve Verificación con «Agregar clienta», «Es otra clienta»…).
MOTIVOS_DE_LA_CLIENTA = frozenset({
    MotivoVerificacion.NOMBRE_DESCONOCIDO,
    MotivoVerificacion.NOMBRE_COMPUESTO,
    MotivoVerificacion.TELEFONO_EXISTENTE,
    MotivoVerificacion.TELEFONO_NUEVO,
})

MOTIVOS_TEXTO = {
    MotivoVerificacion.NOMBRE_DESCONOCIDO: "clienta que no está en la lista",
    MotivoVerificacion.NOMBRE_COMPUESTO: "nombre compuesto",
    MotivoVerificacion.CONFLICTO_EMPLEADA: "el color y la empleada del título no coinciden",
    MotivoVerificacion.SIN_COLOR: "sin color ni empleada",
    MotivoVerificacion.TITULO_INVALIDO: "título que no se puede interpretar",
    MotivoVerificacion.CAMBIO_TURNO_SEGUIDO: "cambió un turno seguido",
    MotivoVerificacion.TELEFONO_EXISTENTE: "el teléfono es de otra clienta",
    MotivoVerificacion.TELEFONO_NUEVO: "teléfono que no está en su ficha",
    MotivoVerificacion.CONFLICTO_BLOQUEO: "turno bajo un bloqueo",
    MotivoVerificacion.EMPLEADA_DE_BAJA: "empleada dada de baja",
    MotivoVerificacion.TURNOS_SUPERPUESTOS: "turnos superpuestos",
    MotivoVerificacion.LIBRE_FUERA_DE_HORARIO: "LIBRE fuera de su horario",
}

_DIAS = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]


def firma_baja(turno: Turno) -> str:
    """Un pendiente por turno de una empleada que se borró (si se elige 'Dejar así', no vuelve)."""
    return f"baja|{turno.id}|{turno.empleada_id}"


def describir(titulo: str, inicio: datetime, fin: datetime, todo_el_dia: bool = False) -> str:
    dia = f"{_DIAS[inicio.weekday()]} {inicio.day}/{inicio.month}"
    if todo_el_dia:
        return f"{titulo or '(sin título)'} ({dia}, todo el día)"
    return f"{titulo or '(sin título)'} ({dia} {inicio:%H:%M}–{fin:%H:%M})"


def _lista(cosas: list[str], maximo: int = 3) -> str:
    """«A», «A y B», «A, B y C», o «A, B, C y 2 más»."""
    if len(cosas) > maximo:
        cosas = [*cosas[:maximo], f"{len(cosas) - maximo} más"]
    return cosas[0] if len(cosas) == 1 else f"{', '.join(cosas[:-1])} y {cosas[-1]}"


def _describir_evento(ev: EventoCalendar) -> str:
    return describir(ev.titulo, ev.inicio, ev.fin, ev.todo_el_dia)


@dataclass
class ResultadoSync:
    """Qué encontró y qué hizo una pasada (o qué haría, si es una simulación)."""

    eventos_leidos: int = 0
    turnos_nuevos: int = 0
    turnos_modificados: int = 0
    turnos_cancelados: int = 0
    libres_ocupados: int = 0
    bloqueos_nuevos: int = 0
    verificaciones_nuevas: int = 0
    libres_creados: int = 0
    libres_borrados: int = 0
    libres_corregidos: int = 0
    titulos_normalizados: int = 0
    clientas_vinculadas: int = 0
    avisos_quitados: int = 0  # notificaciones sacadas de LIBRE y turnos del sistema
    acciones: list[str] = field(default_factory=list)
    para_verificar: list[str] = field(default_factory=list)
    sin_escribir: dict[str, list[str]] = field(default_factory=dict)  # lo que no se escribió y por qué
    avisos: list[str] = field(default_factory=list)
    quedan_escrituras: bool = False

    @property
    def escrituras(self) -> int:
        return (self.libres_creados + self.libres_borrados + self.libres_corregidos + self.titulos_normalizados
                + self.avisos_quitados)

    def pendiente(self, tipo: str, detalle: str) -> None:
        self.sin_escribir.setdefault(tipo, []).append(detalle)

    def avisar(self, texto: str) -> None:
        if texto not in self.avisos:
            self.avisos.append(texto)


class Sincronizador:
    def __init__(
        self,
        repo: Repositorio,
        cliente: ClienteCalendar,
        config: ConfigSistema,
        *,
        simular: bool = False,
        max_escrituras: int = MAX_ESCRITURAS_POR_PASADA,
    ) -> None:
        self.repo = repo
        self.cliente = cliente
        self.config = config
        self.tz = config.zona_horaria
        self.simular = simular
        self.max_escrituras = max_escrituras
        self._equivalencias = self._leer_equivalencias()
        self.empleadas = [self._con_equivalentes(e) for e in config.empleadas]
        self._por_id = {e.id: e for e in self.empleadas}
        self._decisiones: dict[str, DecisionSoloLectura] = {}
        self._ids_clientas: set[int] = set()

    @property
    def escribe_en_calendar(self) -> bool:
        return not (self.simular or self.config.modo_solo_lectura or getattr(self.cliente, "solo_lectura", False))

    # ================================================================ pasada completa
    def sincronizar(self, ahora: datetime | None = None) -> ResultadoSync:
        ahora = (ahora or datetime.now(self.tz)).astimezone(self.tz).replace(microsecond=0)
        dia_fin = ahora.date() + timedelta(weeks=self.config.semanas_libre_adelante)
        self._ahora = ahora
        self._hasta = self._medianoche(dia_fin)
        self._r = ResultadoSync()
        self._escrituras = 0
        self._fechas_revisar: set[date] = set()
        self._a_normalizar: dict[int, ResultadoInterpretacion] = {}
        self._a_silenciar: list[EventoCalendar] = []
        self._serie_libre = False
        self._series_sin_migrar: dict[str, tuple[EventoCalendar, ResultadoInterpretacion]] = {}
        # LIBRE sin el color de ninguna empleada (sueltos o de una serie): no se tocan ni frenan a los demás.
        self._libres_sin_color: dict[str, list[EventoCalendar]] = defaultdict(list)
        self._libres_del_sistema: set[str] = set()  # LIBRE que creó el sistema (los demás se pusieron a mano)
        # De esos, los de su horario (no los pedazos que quedan de uno puesto a mano fuera de horario).
        self._libres_normales: set[str] = set()
        try:
            self.repo.sincronizar_empleadas(self.empleadas)
            eventos = [e for e in self.cliente.listar_eventos(ahora, self._hasta) if self._relevante(e)]
            self._r.eventos_leidos = len(eventos)
            self._clientas = self.repo.clientas()
            self._ids_clientas = {c.id for c in self._clientas}
            self._decisiones = self.repo.decisiones_solo_lectura(ahora)
            self._turnos = self.repo.turnos_con_evento()
            self._con_pendientes_de_titulo = {
                i for v in self.repo.verificaciones() if v.motivo in MOTIVOS_DE_TITULO for i in v.turno_ids
            }
            self._libres = self.repo.libres_con_evento()
            self._bloqueos = self.repo.bloqueos_con_evento()

            vistos: set[str] = set()
            for ev in sorted(eventos, key=lambda e: (e.inicio, e.id)):
                vistos.add(ev.id)
                if ev.propiedades.get(PROP_LIBRE):
                    self._libres_del_sistema.add(ev.id)
                    if ev.propiedades[PROP_LIBRE] != RESTO_DE_LIBRE_EXTRA:
                        self._libres_normales.add(ev.id)
                interp = self._interpretar(ev.titulo, ev.color)
                if ev.es_de_serie and interp.tipo == TipoEventoCalendar.LIBRE and ev.id not in self._libres:
                    # LIBRE repetido sin migrar (RF8): no se toca. La repetición que ya empezó no cuenta: la
                    # migración corta desde ahora y esa queda como está (RNF9).
                    if ev.inicio >= self._ahora and interp.empleada is None:
                        # Sin el color de ninguna empleada no se sabe de quién es: la migración no la toca, y
                        # tampoco frena los LIBRE de las demás. Se avisa para que le pongan el color o la borren.
                        self._libres_sin_color[ev.evento_recurrente_id or ev.id].append(ev)
                    elif ev.inicio >= self._ahora:
                        self._series_sin_migrar.setdefault(ev.evento_recurrente_id or ev.id, (ev, interp))
                        self._serie_libre = True
                    continue
                self._procesar(ev, interp)
                if ev.con_avisos and (interp.tipo == TipoEventoCalendar.LIBRE
                                      or ev.propiedades.get(PROP_ORIGEN) == ORIGEN_SISTEMA):
                    self._a_silenciar.append(ev)
            self._revisar_desaparecidos(vistos)
            self._commit()

            for fecha in sorted(self._fechas_revisar):
                self._revisar_dia(fecha)
            self._revisar_bajas()
            self._commit()

            de_ejemplo = empleadas_de_ejemplo(self.empleadas)
            if de_ejemplo:
                # Con los nombres y horarios de config.example.json crearía LIBRE y títulos equivocados.
                self._r.avisar(
                    f"Las empleadas siguen con los nombres de ejemplo ({', '.join(de_ejemplo)}): hasta cargarlas "
                    "en la pestaña Nosotras, el sistema no crea ni borra LIBRE ni cambia títulos."
                )
            elif self._serie_libre:
                # Mientras sigan las series, los LIBRE los dan ellas: no se calculan ni se listan.
                self._r.avisar(self._aviso_de_series())
            else:
                self._recalcular_libres()
            if self._libres_sin_color:
                self._r.avisar(self._aviso_de_libres_sin_color())
            if not de_ejemplo:
                self._normalizar_turnos()
            self._quitar_avisos()
            self.repo.guardar_estado("ultima_sync", a_texto(ahora))
            self._commit()
        finally:
            if self.simular:
                self.repo.conexion.rollback()
        return self._r

    # ================================================================ colores
    def _leer_equivalencias(self) -> dict[str, str]:
        try:
            datos = json.loads(self.repo.leer_estado(CLAVE_EQUIVALENCIAS) or "{}")
        except ValueError:
            return {}
        return {str(k): str(v) for k, v in datos.items() if k and v} if isinstance(datos, dict) else {}

    def _con_equivalentes(self, e: Empleada) -> Empleada:
        """El color tal como lo guarda Google (por ejemplo, la etiqueta de un colorId clásico) también es suyo."""
        guardado = self._equivalencias.get(e.color_id)
        if guardado and guardado != e.color_id and guardado not in e.colores_anteriores:
            return replace(e, colores_anteriores=(*e.colores_anteriores, guardado))
        return e

    def _mismo_color(self, actual: str | None, esperado: str | None) -> bool:
        return (actual or None) == (esperado or None) or (
            esperado is not None and actual is not None and self._equivalencias.get(esperado) == actual
        )

    def _aprender_color(self, pedido: str | None, devuelto: str | None) -> None:
        """Google puede guardar un color con otro ID (un colorId clásico pasa a su etiqueta).

        Se anota la equivalencia para no volver a "corregir" ese color en cada pasada.
        """
        if not pedido or not devuelto or pedido == devuelto or self._equivalencias.get(pedido) == devuelto:
            return
        self._equivalencias[pedido] = devuelto
        self.repo.guardar_estado(CLAVE_EQUIVALENCIAS, json.dumps(self._equivalencias))
        self.empleadas = [self._con_equivalentes(e) for e in self.empleadas]
        self._por_id = {e.id: e for e in self.empleadas}

    # ================================================================ utilidades
    def _commit(self) -> None:
        if not self.simular:
            self.repo.commit()

    def _medianoche(self, fecha: date) -> datetime:
        return datetime.combine(fecha, time(0), tzinfo=self.tz)

    def _limites_dia(self, fecha: date) -> tuple[datetime, datetime]:
        return self._medianoche(fecha), self._medianoche(fecha + timedelta(days=1))

    def _relevante(self, ev: EventoCalendar) -> bool:
        return ev.estado != "cancelled" and ev.tipo_evento == "default" and ev.fin > self._ahora

    def _interpretar(self, titulo: str, color: str | None) -> ResultadoInterpretacion:
        return interpretar_evento_calendar(titulo or "", color, self.empleadas, self._clientas)

    def _limite_alcanzado(self) -> bool:
        if self._escrituras >= self.max_escrituras:
            self._r.quedan_escrituras = True
            return True
        return False

    def _fechas_de(self, inicio: datetime, fin: datetime) -> set[date]:
        fechas, dia = set(), inicio.date()
        while self._medianoche(dia) < fin:
            fechas.add(dia)
            dia += timedelta(days=1)
        return fechas or {inicio.date()}

    def _accion(self, texto: str) -> None:
        self._r.acciones.append(texto)

    # ================================================================ casos manuales (RF10)
    def _procesar(self, ev: EventoCalendar, interp: ResultadoInterpretacion) -> None:
        tipo = interp.tipo
        # Un evento de día completo que no es un bloqueo (cumpleaños, recordatorios) no es un turno.
        gestionado = not (ev.todo_el_dia and tipo != TipoEventoCalendar.BLOQUEO)
        turno_g = self._turnos.get(ev.id)
        libre_g = self._libres.get(ev.id)
        bloqueo_g = self._bloqueos.get(ev.id)

        if turno_g is not None:
            if gestionado and tipo == TipoEventoCalendar.TURNO:
                self._actualizar_turno(turno_g, ev, interp)
                return
            if tipo == TipoEventoCalendar.LIBRE:
                self._cancelar_turno(turno_g, "volvió a LIBRE")
                self._registrar_libre(ev, interp, empleada_si_falta=turno_g.turno.empleada_id)
            elif tipo == TipoEventoCalendar.BLOQUEO:
                self._cancelar_turno(turno_g, "ahora es un bloqueo")
                self._registrar_bloqueo(ev, interp)
            else:
                self._cancelar_turno(turno_g, "ahora es un evento de todo el día")
            return

        if libre_g is not None:
            if gestionado and tipo == TipoEventoCalendar.LIBRE:
                self._actualizar_libre(libre_g, ev, interp)
                return
            self.repo.borrar_libre(libre_g.bloque.id)
            if gestionado and tipo == TipoEventoCalendar.TURNO:
                self._r.libres_ocupados += 1
                self._nuevo_turno(ev, interp, sobre_libre=True)
            elif tipo == TipoEventoCalendar.BLOQUEO:
                self._registrar_bloqueo(ev, interp)
            return

        if bloqueo_g is not None:
            if tipo == TipoEventoCalendar.BLOQUEO:
                self._actualizar_bloqueo(bloqueo_g, ev, interp)
                return
            self.repo.borrar_bloqueo(bloqueo_g.bloqueo.id)
            self._fechas_revisar |= self._fechas_de(bloqueo_g.bloqueo.inicio, bloqueo_g.bloqueo.fin)
            self._accion(f"Bloqueo quitado: {describir(bloqueo_g.titulo, bloqueo_g.bloqueo.inicio, bloqueo_g.bloqueo.fin)}")
            if gestionado and tipo == TipoEventoCalendar.TURNO:
                self._nuevo_turno(ev, interp)
            elif tipo == TipoEventoCalendar.LIBRE:
                self._registrar_libre(ev, interp)
            return

        if not gestionado:
            return
        if tipo == TipoEventoCalendar.LIBRE:
            self._registrar_libre(ev, interp)
        elif tipo == TipoEventoCalendar.BLOQUEO:
            self._registrar_bloqueo(ev, interp)
        else:
            self._nuevo_turno(ev, interp)

    def _nuevo_turno(self, ev: EventoCalendar, interp: ResultadoInterpretacion, sobre_libre: bool = False) -> None:
        # Un turno que agendó el sistema trae en el evento de qué clienta es: no hace falta adivinarla.
        del_sistema = ev.propiedades.get(PROP_ORIGEN) == ORIGEN_SISTEMA
        clienta_id = interp.clienta_exacta.id if interp.clienta_exacta else None
        propia = ev.propiedades.get(PROP_CLIENTA, "")
        if del_sistema and propia.isdigit() and int(propia) in {c.id for c in self._clientas}:
            clienta_id = int(propia)
        servicio, estado = interp.servicio, EstadoTurno.ACTIVO
        # Lo que se eligió en Verificación en solo lectura (antes del Pase al local), si el título sigue igual.
        decision = None if del_sistema else self._decision(ev.id, ev.titulo)
        if decision is not None and decision.tipo == DECISION_CLIENTA:
            clienta_id, servicio = decision.clienta_id, decision.servicio
        elif decision is not None and decision.tipo == DECISION_IGNORAR:
            estado = EstadoTurno.IGNORADO
        turno = Turno(
            inicio=ev.inicio,
            fin=ev.fin,
            clienta_id=clienta_id,
            empleada_id=interp.empleada.id if interp.empleada else None,
            empleada_conflicto_id=interp.empleada_conflicto.id if interp.empleada_conflicto else None,
            evento_google_id=ev.id,
            servicio=servicio,
            estado=estado,
            grupo_id=(ev.propiedades.get(PROP_GRUPO) or None) if del_sistema else None,
        )
        guardado = self.repo.insertar_turno(turno, ev.titulo, ev.color, ORIGEN_SISTEMA if del_sistema else ORIGEN_CALENDAR)
        self._turnos[ev.id] = guardado
        self._r.turnos_nuevos += 1
        self._accion(f"{'LIBRE ocupado' if sobre_libre else 'Turno nuevo'}: {_describir_evento(ev)}")
        if estado == EstadoTurno.IGNORADO:  # se ignoró en Verificación: no ocupa a nadie ni pide revisión
            self._fechas_revisar.add(ev.inicio.date())
            return
        if not del_sistema:
            # Los que agenda el sistema ya salen bien; si la clienta no estaba en la lista, el pendiente
            # lo crea el sistema al agendar (en Dos juntos, uno solo para los dos turnos).
            self._verificar_titulo(guardado, interp)
        self._fechas_revisar.add(ev.inicio.date())
        self._candidato_a_normalizar(guardado, interp)

    def _actualizar_turno(self, g: TurnoGuardado, ev: EventoCalendar, interp: ResultadoInterpretacion) -> None:
        t = g.turno
        cambio_horario = (ev.inicio, ev.fin) != (t.inicio, t.fin)
        cambio_titulo = ev.titulo != g.titulo
        cambio_color = (ev.color or None) != (g.color or None)
        if not (cambio_horario or cambio_titulo or cambio_color):
            if t.estado == EstadoTurno.ACTIVO:
                g = self._vincular_clienta(g, interp)
                self._candidato_a_normalizar(g, interp)  # por si una normalización anterior no llegó a escribirse
            return
        if t.estado == EstadoTurno.IGNORADO:
            # Ignorado (RF16): no vuelve a verificación; solo se anota cómo está ahora.
            self.repo.actualizar_turno(replace(t, inicio=ev.inicio, fin=ev.fin), ev.titulo, ev.color, g.origen)
            return

        nuevo = replace(t, inicio=ev.inicio, fin=ev.fin)
        if cambio_titulo or cambio_color:
            nuevo = replace(
                nuevo,
                empleada_id=interp.empleada.id if interp.empleada else None,
                empleada_conflicto_id=interp.empleada_conflicto.id if interp.empleada_conflicto else None,
            )
        if cambio_titulo:
            clienta_id = interp.clienta_exacta.id if interp.clienta_exacta else None
            if clienta_id is None and self._es_de_quien_lo_pidio(t.clienta_id, interp):
                clienta_id = t.clienta_id  # «viole Vero Rossi»: sigue siendo de quien lo pidió
            nuevo = replace(nuevo, clienta_id=clienta_id, servicio=interp.servicio)
        if cambio_horario and t.empleada_id is not None and t.inicio < self._ahora < t.fin:
            self.repo.registrar_liberado(t.empleada_id, t.inicio, t.fin)  # lo movieron sobre la hora
        guardado = self.repo.actualizar_turno(nuevo, ev.titulo, ev.color, ORIGEN_CALENDAR)
        self._turnos[ev.id] = guardado
        self._r.turnos_modificados += 1
        self._accion(f"Turno modificado: {describir(g.titulo, t.inicio, t.fin)} → {_describir_evento(ev)}")
        if cambio_titulo or cambio_color:
            self._verificar_titulo(guardado, interp)
        if t.grupo_id and (cambio_horario or nuevo.empleada_id != t.empleada_id):
            self._crear_verificacion(MotivoVerificacion.CAMBIO_TURNO_SEGUIDO, guardado, ev.titulo)
        self._fechas_revisar |= {t.inicio.date(), ev.inicio.date()}
        self._candidato_a_normalizar(guardado, interp)

    def _cancelar_turno(self, g: TurnoGuardado, como: str) -> None:
        self.repo.cancelar_turno(g.turno.id)
        for v in self.repo.verificaciones_de_turno(g.turno.id):
            self.repo.cambiar_estado_verificacion(v.id, EstadoVerificacion.RESUELTA)
        self._turnos.pop(g.turno.evento_google_id or "", None)
        if g.turno.estado == EstadoTurno.ACTIVO:
            self._r.turnos_cancelados += 1
            self._accion(f"Turno cancelado ({como}): {describir(g.titulo, g.turno.inicio, g.turno.fin)}")
        self._fechas_revisar.add(g.turno.inicio.date())

    def _registrar_libre(self, ev: EventoCalendar, interp: ResultadoInterpretacion,
                         empleada_si_falta: int | None = None) -> None:
        empleada_id = interp.empleada.id if interp.empleada else empleada_si_falta
        if empleada_id is None:
            self._libres_sin_color[ev.id].append(ev)  # no se sabe de quién es: no se toca (se avisa)
            return
        g = self.repo.insertar_libre(BloqueLibre(empleada_id, ev.inicio, ev.fin, evento_google_id=ev.id),
                                     ev.titulo, ev.color,
                                     del_sistema=ev.propiedades.get(PROP_LIBRE, RESTO_DE_LIBRE_EXTRA) != RESTO_DE_LIBRE_EXTRA)
        self._libres[ev.id] = g

    def _actualizar_libre(self, g: LibreGuardado, ev: EventoCalendar, interp: ResultadoInterpretacion) -> None:
        empleada_id = interp.empleada.id if interp.empleada else g.bloque.empleada_id
        antes = (g.bloque.inicio, g.bloque.fin, g.titulo, g.color, g.bloque.empleada_id)
        if antes != (ev.inicio, ev.fin, ev.titulo, ev.color, empleada_id):
            self.repo.actualizar_libre(g.bloque.id, empleada_id=empleada_id, inicio=ev.inicio, fin=ev.fin,
                                       titulo=ev.titulo, color=ev.color)

    def _bloqueo_desde(self, ev: EventoCalendar, interp: ResultadoInterpretacion, id_: int | None = None) -> Bloqueo:
        return Bloqueo(
            inicio=ev.inicio,
            fin=ev.fin,
            empleada_id=interp.empleada.id if interp.empleada else None,
            id=id_,
            evento_google_id=ev.id,
            motivo=interp.motivo_bloqueo or ev.titulo,
        )

    def _registrar_bloqueo(self, ev: EventoCalendar, interp: ResultadoInterpretacion) -> None:
        g = self.repo.insertar_bloqueo(self._bloqueo_desde(ev, interp), ev.titulo, ev.color)
        self._bloqueos[ev.id] = g
        self._r.bloqueos_nuevos += 1
        self._accion(f"Bloqueo nuevo: {_describir_evento(ev)}")
        self._fechas_revisar |= self._fechas_de(ev.inicio, ev.fin)

    def _actualizar_bloqueo(self, g: BloqueoGuardado, ev: EventoCalendar, interp: ResultadoInterpretacion) -> None:
        nuevo = self._bloqueo_desde(ev, interp, g.bloqueo.id)
        antes = (g.bloqueo.inicio, g.bloqueo.fin, g.bloqueo.empleada_id, g.titulo)
        if antes == (nuevo.inicio, nuevo.fin, nuevo.empleada_id, ev.titulo):
            return
        self.repo.actualizar_bloqueo(nuevo, ev.titulo, ev.color)
        self._accion(f"Bloqueo modificado: {_describir_evento(ev)}")
        self._fechas_revisar |= self._fechas_de(g.bloqueo.inicio, g.bloqueo.fin) | self._fechas_de(ev.inicio, ev.fin)

    def _revisar_desaparecidos(self, vistos: set[str]) -> None:
        """Eventos registrados que ya no aparecen en la ventana: borrados o movidos (RF10)."""
        registrados: list[tuple[str, datetime, datetime, str]] = []
        registrados += [(i, g.turno.inicio, g.turno.fin, "turno") for i, g in self._turnos.items()]
        registrados += [(i, g.bloque.inicio, g.bloque.fin, "libre") for i, g in self._libres.items()]
        registrados += [(i, g.bloqueo.inicio, g.bloqueo.fin, "bloqueo") for i, g in self._bloqueos.items()]
        for evento_id, inicio, fin, tipo in registrados:
            if evento_id in vistos or not (inicio < self._hasta and fin > self._ahora):
                continue
            try:
                actual = self.cliente.obtener_evento(evento_id)
            except EventoNoEncontradoError:
                actual = None
            if actual is not None and actual.estado != "cancelled":
                self._procesar(actual, self._interpretar(actual.titulo, actual.color))  # se movió
                continue
            if tipo == "turno" and evento_id in self._turnos:
                self._cancelar_turno(self._turnos[evento_id], "borrado en el Calendar")
            elif tipo == "libre" and evento_id in self._libres:
                self.repo.borrar_libre(self._libres.pop(evento_id).bloque.id)
            elif tipo == "bloqueo" and evento_id in self._bloqueos:
                g = self._bloqueos.pop(evento_id)
                self.repo.borrar_bloqueo(g.bloqueo.id)
                self._fechas_revisar |= self._fechas_de(g.bloqueo.inicio, g.bloqueo.fin)
                self._accion(f"Bloqueo borrado en el Calendar: {describir(g.titulo, g.bloqueo.inicio, g.bloqueo.fin)}")

    # ================================================================ verificaciones (RF15-RF17, RF10)
    def _vincular_clienta(self, g: TurnoGuardado, interp: ResultadoInterpretacion) -> TurnoGuardado:
        """Turno que no cambió, pero la clienta se cargó (o se corrigió su ficha) después (RF16).

        Queda vinculado a su ficha y se cierran los pendientes de título que ya no aplican. Sin cambios
        en el evento no se crean pendientes nuevos: lo que se dejó como estaba no vuelve a aparecer.
        """
        t = g.turno
        if t.clienta_id is None and interp.clienta_exacta is not None:
            g = self.repo.actualizar_turno(replace(t, clienta_id=interp.clienta_exacta.id), g.titulo, g.color, g.origen)
            self._turnos[t.evento_google_id] = g
            self._r.clientas_vinculadas += 1
            self._accion(f"Turno vinculado a {interp.clienta_exacta.nombre_completo}: {describir(g.titulo, t.inicio, t.fin)}")
        if t.id in self._con_pendientes_de_titulo:
            self._cerrar_pendientes_de_titulo(g, interp)
        return g

    def _cerrar_pendientes_de_titulo(self, g: TurnoGuardado, interp: ResultadoInterpretacion) -> list[VerificacionGuardada]:
        """Cierra los pendientes del título que ya no aplican y devuelve los que tenía el turno."""
        motivos = set(self._motivos_del_titulo(g, interp))
        pendientes = self.repo.verificaciones_de_turno(g.turno.id)
        for v in pendientes:
            if v.motivo in MOTIVOS_DE_TITULO and v.motivo not in motivos:
                self.repo.cambiar_estado_verificacion(v.id, EstadoVerificacion.RESUELTA)
        return pendientes

    def _verificar_titulo(self, g: TurnoGuardado, interp: ResultadoInterpretacion) -> None:
        if g.turno.inicio.date() < self.config.fecha_implementacion:
            return  # el panel muestra pendientes desde la fecha de implementación (RF16)
        pendientes = self._cerrar_pendientes_de_titulo(g, interp)
        ya = {v.motivo for v in pendientes}
        sugerida = interp.clientas_sugeridas[0].id if interp.clientas_sugeridas else None
        for motivo in self._motivos_del_titulo(g, interp):
            if motivo not in ya:
                self._crear_verificacion(motivo, g, interp.titulo_original, clienta_sugerida_id=sugerida)

    @staticmethod
    def _es_de_quien_lo_pidio(clienta_id: int | None, interp: ResultadoInterpretacion) -> bool:
        pidio = clienta_que_lo_pidio(interp)
        return clienta_id is not None and pidio is not None and pidio.id == clienta_id

    def _motivos_del_titulo(self, g: TurnoGuardado, interp: ResultadoInterpretacion) -> tuple[MotivoVerificacion, ...]:
        """Los pendientes que pide el título. «viole Vero Rossi» en un turno que ya es de Vero (lo agendó el sistema
        con «Lo pidió otra persona», o se confirmó en Verificación) no vuelve a preguntar por la clienta. Tampoco
        uno cuya clienta se eligió (o se dejó así) en Verificación en solo lectura, si el título sigue igual."""
        if self._es_de_quien_lo_pidio(g.turno.clienta_id, interp):
            de_clienta = {MotivoVerificacion.NOMBRE_COMPUESTO, MotivoVerificacion.NOMBRE_DESCONOCIDO}
            return tuple(m for m in interp.motivos_verificacion if m not in de_clienta)
        decision = self._decision(g.turno.evento_google_id, g.titulo)
        if decision is not None and decision.tipo in (DECISION_CLIENTA, DECISION_DEJAR):
            return tuple(m for m in interp.motivos_verificacion if m not in MOTIVOS_DE_LA_CLIENTA)
        return interp.motivos_verificacion

    def _decision(self, evento_id: str | None, titulo: str | None) -> DecisionSoloLectura | None:
        """Lo que se eligió en Verificación en solo lectura para ese evento, si el título sigue siendo el de entonces
        (y la clienta sigue en la lista)."""
        decision = self._decisiones.get(evento_id or "")
        if decision is None or decision.titulo != titulo:
            return None
        if decision.tipo == DECISION_CLIENTA and decision.clienta_id not in self._ids_clientas:
            return None
        return decision

    def _crear_verificacion(self, motivo: MotivoVerificacion, g: TurnoGuardado, titulo: str, *,
                            clienta_sugerida_id: int | None = None, firma: str | None = None,
                            turno_ids: list[int] | None = None, detalle: str | None = None) -> None:
        if firma is None and any(v.motivo == motivo for v in self.repo.verificaciones_de_turno(g.turno.id)):
            return
        self.repo.crear_verificacion(motivo, self._ahora, turno_ids=turno_ids or [g.turno.id], titulo_original=titulo,
                                     clienta_sugerida_id=clienta_sugerida_id, firma=firma)
        self._r.verificaciones_nuevas += 1
        self._r.para_verificar.append(
            f"{MOTIVOS_TEXTO[motivo].capitalize()}: {detalle or describir(titulo, g.turno.inicio, g.turno.fin)}"
        )

    def _clave_clienta(self, g: TurnoGuardado) -> tuple[str, object] | None:
        if g.turno.clienta_id is not None:
            return ("id", g.turno.clienta_id)
        nombre = self._interpretar(g.titulo, g.color).nombre_clienta_detectado
        return ("nombre", normalizar_texto_busqueda(nombre)) if nombre else None

    def _revisar_dia(self, fecha: date) -> None:
        if fecha < self.config.fecha_implementacion or fecha < self._ahora.date():
            return
        inicio, fin = self._limites_dia(fecha)
        turnos = self.repo.turnos_entre(inicio, fin)
        self._revisar_superpuestos(turnos)
        self._revisar_bloqueos(inicio, fin, turnos)

    def _revisar_bajas(self) -> None:
        """Turnos futuros de empleadas que ya no están en config.json (se borraron en Nosotras).

        Nunca se borran: quedan para pasarlos a otra empleada. El pendiente se resuelve solo cuando
        el turno pasa a una empleada vigente (por ejemplo, cambiándole el color) o se cancela.
        """
        for g in self.repo.turnos_entre(self._ahora, self._hasta):
            t = g.turno
            if (t.empleada_id is None or t.empleada_id in self._por_id or t.inicio < self._ahora
                    or t.inicio.date() < self.config.fecha_implementacion):
                continue
            if not self.repo.existe_firma(firma_baja(t)):
                self._crear_verificacion(MotivoVerificacion.EMPLEADA_DE_BAJA, g, g.titulo, firma=firma_baja(t))
        for v in self.repo.verificaciones(motivo=MotivoVerificacion.EMPLEADA_DE_BAJA):
            turnos = [self.repo.obtener_turno(i).turno for i in v.turno_ids]
            if all(t.estado != EstadoTurno.ACTIVO or t.empleada_id in self._por_id for t in turnos):
                self.repo.cambiar_estado_verificacion(v.id, EstadoVerificacion.RESUELTA)

    def _revisar_superpuestos(self, turnos: list[TurnoGuardado]) -> None:
        """Un solo pendiente por grupo de turnos que se pisan cargados a mano (RF10/RF16)."""
        claves = {g.turno.id: self._clave_clienta(g) for g in turnos}
        padre = {g.turno.id: g.turno.id for g in turnos}

        def raiz(x: int) -> int:
            while padre[x] != x:
                padre[x] = padre[padre[x]]
                x = padre[x]
            return x

        for a, b in combinations(turnos, 2):
            ta, tb = a.turno, b.turno
            if not (ta.inicio < tb.fin and tb.inicio < ta.fin):
                continue
            misma_clienta = claves[ta.id] is not None and claves[ta.id] == claves[tb.id]
            misma_empleada = ta.empleada_id is not None and ta.empleada_id == tb.empleada_id and not misma_clienta
            if misma_clienta or misma_empleada:
                padre[raiz(ta.id)] = raiz(tb.id)

        grupos: dict[int, list[TurnoGuardado]] = defaultdict(list)
        for g in turnos:
            grupos[raiz(g.turno.id)].append(g)
        firmas: set[str] = set()
        for grupo in grupos.values():
            if len(grupo) < 2 or all(g.origen != ORIGEN_CALENDAR for g in grupo):
                continue  # los agendados desde el sistema ya avisaron al agendar (RF5/RF6)
            firma = "superpuestos|" + "|".join(sorted(
                f"{g.turno.id}@{a_texto(g.turno.inicio)}-{a_texto(g.turno.fin)}#{g.turno.empleada_id}#{claves[g.turno.id]}"
                for g in grupo
            ))
            firmas.add(firma)
            if self.repo.existe_firma(firma):
                continue  # sigue pendiente o se eligió 'Dejar así' y nada cambió
            ids = sorted(g.turno.id for g in grupo)
            for v in self.repo.verificaciones(motivo=MotivoVerificacion.TURNOS_SUPERPUESTOS):
                if set(v.turno_ids) & set(ids):
                    self.repo.cambiar_estado_verificacion(v.id, EstadoVerificacion.RESUELTA)  # lo reemplaza este
            grupo.sort(key=lambda g: (g.turno.inicio, g.turno.id))
            detalle = " y ".join(describir(g.titulo, g.turno.inicio, g.turno.fin) for g in grupo)
            self._crear_verificacion(MotivoVerificacion.TURNOS_SUPERPUESTOS, grupo[0], " / ".join(g.titulo for g in grupo),
                                     firma=firma, turno_ids=ids, detalle=detalle)
        # Pendientes de este día cuyos turnos ya no se pisan: se resuelven solos.
        ids_dia = {g.turno.id for g in turnos}
        for v in self.repo.verificaciones(motivo=MotivoVerificacion.TURNOS_SUPERPUESTOS):
            if v.firma in firmas:
                continue
            activos = all(self.repo.obtener_turno(t).turno.estado == EstadoTurno.ACTIVO for t in v.turno_ids)
            if set(v.turno_ids) & ids_dia or not activos:
                self.repo.cambiar_estado_verificacion(v.id, EstadoVerificacion.RESUELTA)

    def _revisar_bloqueos(self, inicio: datetime, fin: datetime, turnos: list[TurnoGuardado]) -> None:
        """Turnos que quedan bajo un bloqueo: nunca se borran, van a verificación (RF7/RF16)."""
        por_id = {g.turno.id: g for g in turnos}
        firmas: set[str] = set()
        for b in self.repo.bloqueos_entre(inicio, fin):
            for t in detectar_turnos_afectados_por_bloqueo(b.bloqueo, [g.turno for g in turnos]):
                firma = f"bloqueo|{b.bloqueo.id}|{t.id}@{a_texto(t.inicio)}-{a_texto(t.fin)}#{t.empleada_id}"
                firmas.add(firma)
                if not self.repo.existe_firma(firma):
                    g = por_id[t.id]
                    self._crear_verificacion(MotivoVerificacion.CONFLICTO_BLOQUEO, g, g.titulo, firma=firma,
                                             detalle=f"{describir(g.titulo, t.inicio, t.fin)}, bloqueo «{b.titulo}»")
        for v in self.repo.verificaciones(motivo=MotivoVerificacion.CONFLICTO_BLOQUEO):
            if v.firma and v.firma not in firmas and set(v.turno_ids) & set(por_id):
                self.repo.cambiar_estado_verificacion(v.id, EstadoVerificacion.RESUELTA)

    def _aviso_de_series(self) -> str:
        """Qué LIBRE repetidos quedan sin migrar y qué hacer (RF8). Se muestra arriba en la pantalla."""
        series = sorted(self._series_sin_migrar.values(), key=lambda x: (x[0].inicio.weekday(), x[0].inicio.time()))

        def cual(ev: EventoCalendar) -> str:
            cuando = "todo el día" if ev.todo_el_dia else f"a las {ev.inicio:%H:%M}"
            return f"«{ev.titulo}» los {DIAS_PLURAL[ev.inicio.weekday()]} {cuando}"

        return (f"En el Calendar hay LIBRE que se repiten todas las semanas (series) sin migrar: "
                f"{_lista([cual(ev) for ev, _ in series])}. Hasta hacer la migración, el sistema no crea ni borra LIBRE. "
                "Para hacerla, cerrá el sistema (Ctrl+C) y corré py -m turnos.cli_google migrar-libres "
                "(antes de cambiar nada muestra qué va a hacer).")

    def _aviso_de_libres_sin_color(self) -> str:
        """LIBRE que el sistema no toca porque no se sabe de qué empleada son, y qué hacer con ellos."""
        grupos = sorted(self._libres_sin_color.values(), key=lambda evs: min(e.inicio for e in evs))

        def cual(evs: list[EventoCalendar]) -> str:
            ev = min(evs, key=lambda e: e.inicio)
            if len(evs) > 1:  # una serie con varias repeticiones a la vista
                cuando = "todo el día" if ev.todo_el_dia else f"a las {ev.inicio:%H:%M}"
                return f"«{ev.titulo}» los {DIAS_PLURAL[ev.inicio.weekday()]} {cuando}"
            dia = f"{_DIAS[ev.inicio.weekday()]} {ev.inicio.day}/{ev.inicio.month}"
            cuando = "(todo el día)" if ev.todo_el_dia else f"de {ev.inicio:%H:%M} a {ev.fin:%H:%M}"
            return f"«{ev.titulo}» del {dia} {cuando}"

        lista = _lista([cual(g) for g in grupos])
        if len(grupos) == 1:
            return (f"Hay un LIBRE sin el color de ninguna empleada: {lista}. El sistema no lo toca, así que puede "
                    "quedar encimado con los LIBRE del sistema. Si es de una empleada, ponele su color en el Calendar "
                    "(si se repite, a todos los eventos); si no hace falta, borralo.")
        return (f"Hay {len(grupos)} LIBRE sin el color de ninguna empleada: {lista}. El sistema no los toca, así que "
                "pueden quedar encimados con los LIBRE del sistema. Si son de una empleada, poneles su color en el "
                "Calendar (si se repiten, a todos los eventos); si no hacen falta, borralos.")

    # ================================================================ LIBRE (RF8/RF9)
    def _recalcular_libres(self) -> None:
        puede = self.escribe_en_calendar and not self._serie_libre
        desde = max(self._ahora.date(), self.config.fecha_implementacion)
        inicio_ventana = self._medianoche(self._ahora.date())
        turnos = [g.turno for g in self.repo.turnos_entre(inicio_ventana, self._hasta)]
        bloqueos = [g.bloqueo for g in self.repo.bloqueos_entre(inicio_ventana, self._hasta)]
        libres: dict[tuple[int, date], list[LibreGuardado]] = defaultdict(list)
        for g in self.repo.libres_entre(inicio_ventana, self._hasta):
            libres[(g.bloque.empleada_id, g.bloque.inicio.date())].append(g)

        sobrantes = self._turnos_cancelados_en_curso()
        extras_vigentes: set[str] = set()
        fecha = desde
        while self._medianoche(fecha) < self._hasta:
            ini, fin = self._limites_dia(fecha)
            turnos_dia = [t for t in turnos if t.inicio < fin and t.fin > ini]
            reales_dia = [b for b in bloqueos if b.inicio < fin and b.fin > ini]
            # Fuera del horario del local, los feriados y los días que no abre: no hay LIBRE.
            bloqueos_dia = reales_dia + cierres_del_local(self.config, fecha, self.tz)
            ultimo = ultimo_inicio_del_dia(self.config, fecha)
            for emp in self.empleadas:
                guardados = libres[(emp.id, fecha)]
                # Un LIBRE fuera de su horario lo puso alguien a mano («ese día voy a estar»): no se borra ni se
                # le ponen LIBRE encima; si un turno lo pisa, queda el resto. Va a Verificación (RF9/RF16).
                # Los del sistema no: si quedaron fuera porque cambió su horario, se borran como cualquier otro.
                extras = [g for g in guardados if not self._libre_del_sistema(g)
                          and verificar_fuera_de_franja(emp, g.bloque.inicio, g.bloque.fin, self.tz)]
                for g in extras:
                    self._acomodar_libre_extra(g, emp, turnos_dia, reales_dia, puede)
                    if g.bloque.evento_google_id and g.bloque.inicio >= self._ahora:
                        extras_vigentes.add(g.bloque.evento_google_id)
                ocupados_por_extras = [Bloqueo(p.inicio, p.fin, empleada_id=emp.id) for g in extras
                                       for p in partes_fuera_de_franja(emp, g.bloque.inicio, g.bloque.fin, self.tz)]
                guardados = [g for g in guardados if g not in extras]
                # Cancelaron (o movieron) sobre la hora un turno que ya empezó: su rato vuelve a ser LIBRE. Ese rato
                # y los LIBRE que ya empezaron ocupan lugar: los de después arrancan cuando terminan y no se pisan.
                ratos = self._ratos_que_vuelven(emp, fecha, sobrantes, turnos_dia, bloqueos_dia, ultimo)
                en_curso = [g.bloque for g in guardados if g.bloque.inicio < self._ahora < g.bloque.fin]
                ocupados_ahora = [Bloqueo(i.inicio, i.fin, empleada_id=emp.id) for i in (*ratos, *en_curso)]
                esperados = calcular_bloques_libre_dia(emp, fecha, turnos_dia,
                                                       bloqueos_dia + ocupados_por_extras + ocupados_ahora,
                                                       self.tz, ahora=self._ahora,
                                                       fecha_implementacion=self.config.fecha_implementacion,
                                                       ultimo_inicio=ultimo)
                por_id = {g.bloque.id: g for g in guardados}
                diff = diff_bloques_libre([g.bloque for g in guardados], esperados, self._ahora)
                for b in diff.borrar:
                    self._borrar_libre(por_id[b.id], puede)
                for intervalo in diff.crear:
                    self._crear_libre(emp.id, intervalo, puede)
                creados: list[Intervalo] = []
                for rato in ratos:
                    if not any(o.inicio < rato.fin and rato.inicio < o.fin for o in (*en_curso, *creados)):
                        self._crear_libre(emp.id, rato, puede)
                        creados.append(rato)
                for b in diff.conservar:
                    g = por_id[b.id]
                    if not g.del_sistema:  # está en su horario: desde ahora lo mantiene el sistema
                        self.repo.marcar_libre_del_sistema(g.bloque.id)
                    if g.titulo != TITULO_LIBRE or not self._mismo_color(g.color, emp.color_id):
                        self._corregir_libre(g, emp.color_id, puede)
            fecha += timedelta(days=1)
        self._revisar_libres_extra(extras_vigentes)
        # LIBRE de empleadas que se dieron de baja en Nosotras: ya no corresponden.
        for (empleada_id, _fecha), guardados in libres.items():
            if empleada_id not in self._por_id:
                for g in guardados:
                    if g.bloque.inicio >= self._ahora:
                        self._borrar_libre(g, puede)

    def _turnos_cancelados_en_curso(self) -> list[tuple[int, Intervalo]]:
        """Ratos de turnos que ya empezaron y todavía no terminaron y quedaron libres: se cancelaron o se
        movieron (cancelaron o cambiaron de hora sobre la hora)."""
        cancelados = self.repo.turnos_entre(self._ahora, self._ahora + timedelta(seconds=1),
                                            estados=(EstadoTurno.CANCELADO,))
        ratos = [(g.turno.empleada_id, Intervalo(g.turno.inicio, g.turno.fin)) for g in cancelados
                 if g.turno.empleada_id is not None and g.turno.inicio < self._ahora]
        ratos += [(e, Intervalo(i, f)) for e, i, f in self.repo.liberados_en_curso(self._ahora)]
        return [(e, r) for e, r in ratos if r.fin - self._ahora >= RESTO_MINIMO_LIBRE]

    def _ratos_que_vuelven(self, emp: Empleada, fecha: date, sobrantes: list[tuple[int, Intervalo]],
                           turnos_dia: list[Turno], bloqueos_dia: list[Bloqueo],
                           ultimo: time | None) -> list[Intervalo]:
        """Los ratos de esa empleada y ese día que vuelven a ser LIBRE: el bloque entero del turno que se canceló o se
        movió (ya está en curso, y el cálculo de siempre no arma bloques ya empezados). Solo en su horario, sin
        otro turno ni bloqueo encima y sin pasar del último horario del día (más tarde es sobreturno)."""
        ratos: list[Intervalo] = []
        for empleada_id, r in sobrantes:
            if empleada_id != emp.id or r.inicio.astimezone(self.tz).date() != fecha:
                continue
            if verificar_fuera_de_franja(emp, r.inicio, r.fin, self.tz):
                continue
            if not antes_del_ultimo(r.inicio, ultimo, self.tz):
                continue  # era un sobreturno
            if any(o.inicio < r.fin and r.inicio < o.fin and o.afecta_a_empleada(emp.id) for o in turnos_dia):
                continue
            if any(b.inicio < r.fin and r.inicio < b.fin and b.empleada_id in (None, emp.id) for b in bloqueos_dia):
                continue
            if any(o.inicio < r.fin and r.inicio < o.fin for o in ratos):
                continue  # dos ratos que se pisan (por ejemplo, un turno que se movió dos veces): queda el primero
            ratos.append(r)
        return ratos

    def _libre_del_sistema(self, g: LibreGuardado) -> bool:
        """Un LIBRE de los que arma el sistema en su horario: si cambió el horario y quedó afuera, se borra."""
        return g.del_sistema or g.bloque.evento_google_id in self._libres_normales

    def _acomodar_libre_extra(self, g: LibreGuardado, emp: Empleada, turnos_dia: list[Turno],
                              bloqueos_dia: list[Bloqueo], puede: bool) -> None:
        """Un LIBRE puesto a mano fuera de horario: queda solo la parte fuera de su horario normal (adentro van los
        LIBRE de verdad, para que no estorbe) y sin lo que ocupen turnos o bloqueos. Si no sobra nada, se borra."""
        if g.bloque.inicio < self._ahora:
            return  # lo que ya empezó no se toca (RNF9)
        libre = Intervalo(g.bloque.inicio, g.bloque.fin)
        ocupados = list(emp.franjas_para_fecha(g.bloque.inicio.astimezone(self.tz).date(), self.tz))
        ocupados += [Intervalo(t.inicio, t.fin) for t in turnos_dia if t.afecta_a_empleada(emp.id)]
        ocupados += [Intervalo(b.inicio, b.fin) for b in bloqueos_dia if b.empleada_id in (None, emp.id)]
        restos = [r for r in restar_intervalos(libre, ocupados) if (r.fin - r.inicio) >= timedelta(minutes=15)]
        if restos == [libre]:
            return
        if not restos:
            self._borrar_libre(g, puede)
            return
        self._mover_libre(g, restos[0], puede)
        for resto in restos[1:]:
            self._crear_libre(emp.id, resto, puede, resto_de_extra=True)

    def _mover_libre(self, g: LibreGuardado, intervalo: Intervalo, puede: bool) -> None:
        detalle = f"{describir(g.titulo, g.bloque.inicio, g.bloque.fin)} → {intervalo.inicio:%H:%M}–{intervalo.fin:%H:%M}"
        if not puede:
            self._r.pendiente("Achicar LIBRE", detalle)
            return
        if self._limite_alcanzado():
            return
        try:
            actual = self.cliente.obtener_evento(g.bloque.evento_google_id)
        except EventoNoEncontradoError:
            return
        if not es_titulo_libre(actual.titulo, self.empleadas) or (actual.inicio, actual.fin) != (g.bloque.inicio, g.bloque.fin):
            return  # alguien lo cambió recién: lo toma la pasada siguiente (RF12)
        try:
            nuevo = self.cliente.actualizar_evento(actual.id, inicio=intervalo.inicio, fin=intervalo.fin,
                                                   etag_esperado=actual.etag)
        except EventoCambiadoError:
            return
        self._escrituras += 1
        self.repo.actualizar_libre(g.bloque.id, empleada_id=g.bloque.empleada_id, inicio=nuevo.inicio, fin=nuevo.fin,
                                   titulo=nuevo.titulo, color=nuevo.color)
        self._commit()
        self._r.libres_corregidos += 1

    def _revisar_libres_extra(self, vigentes: set[str]) -> None:
        """Pendiente «¿está libre?» para cada LIBRE puesto a mano fuera de horario; se cierran los que ya no están."""
        libres = self.repo.libres_con_evento()
        firmas: set[str] = set()
        for evento_id in sorted(vigentes):
            g = libres.get(evento_id)
            if g is None or evento_id in self._libres_del_sistema:
                continue
            firma = f"libre_extra|{evento_id}"
            firmas.add(firma)
            if self.repo.existe_firma(firma):
                continue
            self.repo.crear_verificacion(MotivoVerificacion.LIBRE_FUERA_DE_HORARIO, self._ahora, titulo_original=g.titulo,
                                         firma=firma)
            self._r.verificaciones_nuevas += 1
            emp = self._por_id.get(g.bloque.empleada_id)
            self._r.para_verificar.append(f"{MOTIVOS_TEXTO[MotivoVerificacion.LIBRE_FUERA_DE_HORARIO]}: "
                                          f"{describir(g.titulo, g.bloque.inicio, g.bloque.fin)}"
                                          f"{f' ({emp.nombre})' if emp else ''}")
        for v in self.repo.verificaciones(motivo=MotivoVerificacion.LIBRE_FUERA_DE_HORARIO):
            if v.firma not in firmas:
                self.repo.cambiar_estado_verificacion(v.id, EstadoVerificacion.RESUELTA)  # ya no está o se ocupó
        self._commit()

    def _borrar_libre(self, g: LibreGuardado, puede: bool) -> None:
        detalle = describir(g.titulo, g.bloque.inicio, g.bloque.fin)
        if not puede:
            self._r.pendiente("Borrar LIBRE", detalle)
            return
        if self._limite_alcanzado():
            return
        try:
            actual = self.cliente.obtener_evento(g.bloque.evento_google_id)
        except EventoNoEncontradoError:
            actual = None
        if actual is None or actual.estado == "cancelled":
            self.repo.borrar_libre(g.bloque.id)
            self._commit()
            return
        if not es_titulo_libre(actual.titulo, self.empleadas) or (actual.inicio, actual.fin) != (g.bloque.inicio, g.bloque.fin):
            return  # alguien lo cambió recién: lo toma la pasada siguiente (RF12)
        try:
            self.cliente.borrar_evento(actual.id, etag_esperado=actual.etag)
        except EventoCambiadoError:
            return
        self._escrituras += 1
        self.repo.borrar_libre(g.bloque.id)
        self._commit()
        self._r.libres_borrados += 1

    def _crear_libre(self, empleada_id: int, intervalo: Intervalo, puede: bool, resto_de_extra: bool = False) -> None:
        """``resto_de_extra``: el pedazo que queda de un LIBRE puesto a mano fuera de horario (se cuida como aquel)."""
        emp = self._por_id[empleada_id]
        detalle = f"{emp.nombre}: {describir(TITULO_LIBRE, intervalo.inicio, intervalo.fin)}"
        if not puede:
            self._r.pendiente("Crear LIBRE", detalle)
            return
        if self._limite_alcanzado():
            return
        marca = RESTO_DE_LIBRE_EXTRA if resto_de_extra else "1"
        ev = self.cliente.crear_evento(TITULO_LIBRE, intervalo.inicio, intervalo.fin, color_id=emp.color_id,
                                       evento_id=nuevo_id_evento(), propiedades={PROP_LIBRE: marca})
        self._libres_del_sistema.add(ev.id)
        if not resto_de_extra:
            self._libres_normales.add(ev.id)
        self._escrituras += 1
        self._aprender_color(emp.color_id, ev.color)
        g = self.repo.insertar_libre(BloqueLibre(empleada_id, ev.inicio, ev.fin, evento_google_id=ev.id),
                                     ev.titulo, ev.color, del_sistema=not resto_de_extra)
        self._libres[ev.id] = g
        self._commit()
        self._r.libres_creados += 1

    def _corregir_libre(self, g: LibreGuardado, color: str, puede: bool) -> None:
        """Deja en formato estándar un LIBRE que sirve pero dice 'Turno libre' o tiene otro color."""
        detalle = describir(g.titulo, g.bloque.inicio, g.bloque.fin)
        if not puede:
            self._r.pendiente("Corregir LIBRE", detalle)
            return
        if self._limite_alcanzado():
            return
        try:
            actual = self.cliente.obtener_evento(g.bloque.evento_google_id)
        except EventoNoEncontradoError:
            return
        if not es_titulo_libre(actual.titulo, self.empleadas) or (actual.inicio, actual.fin) != (g.bloque.inicio, g.bloque.fin):
            return
        try:
            nuevo = self.cliente.actualizar_evento(actual.id, titulo=TITULO_LIBRE, color_id=color, etag_esperado=actual.etag)
        except EventoCambiadoError:
            return
        self._escrituras += 1
        self._aprender_color(color, nuevo.color)
        self.repo.actualizar_libre(g.bloque.id, empleada_id=g.bloque.empleada_id, inicio=nuevo.inicio, fin=nuevo.fin,
                                   titulo=nuevo.titulo, color=nuevo.color)
        self._commit()
        self._r.libres_corregidos += 1

    # ================================================================ normalización (RF15)
    def _candidato_a_normalizar(self, g: TurnoGuardado, interp: ResultadoInterpretacion) -> None:
        if not interp.requiere_normalizar_calendar or not interp.titulo_normalizado:
            return
        if interp.titulo_normalizado == (g.titulo or "").strip() and self._mismo_color(g.color, interp.color_id_esperado):
            return  # solo cambia cómo Google nombra el color: ya está bien
        if g.turno.inicio < self._ahora or g.turno.inicio.date() < self.config.fecha_implementacion:
            return  # nunca se tocan eventos que ya empezaron (RF12)
        telefono = interp.telefono_extraido
        if telefono and (interp.clienta_exacta is None or interp.clienta_exacta.telefono != telefono):
            return  # el teléfono queda en el título hasta que alguien confirme la ficha (RF15/RF16)
        self._a_normalizar[g.turno.id] = interp

    def _quitar_avisos(self) -> None:
        """Los LIBRE y los turnos que agenda el sistema van sin notificaciones (ni mail ni celular).

        Los que se crearon antes con las notificaciones del calendario se las sacan de a poco.
        Los turnos que cargan las chicas a mano no se tocan.
        """
        if not self._a_silenciar:
            return
        if not self.escribe_en_calendar:
            for ev in self._a_silenciar:
                self._r.pendiente("Quitar notificaciones", describir(ev.titulo, ev.inicio, ev.fin, ev.todo_el_dia))
            return
        libres, turnos = self.repo.libres_con_evento(), self.repo.turnos_con_evento()
        for ev in self._a_silenciar:
            if ev.id not in libres and ev.id not in turnos:
                continue  # se borró en esta pasada
            if self._limite_alcanzado():
                return
            try:
                self.cliente.actualizar_evento(ev.id, sin_avisos=True, etag_esperado=ev.etag)
            except (EventoCambiadoError, EventoNoEncontradoError):
                continue  # cambió desde que se leyó: lo toma la pasada siguiente
            self._escrituras += 1
            self._r.avisos_quitados += 1

    def _normalizar_turnos(self) -> None:
        for turno_id, interp in self._a_normalizar.items():
            g = self.repo.obtener_turno(turno_id)
            if g.turno.estado != EstadoTurno.ACTIVO or g.turno.evento_google_id is None:
                continue
            detalle = f"{describir(g.titulo, g.turno.inicio, g.turno.fin)} → «{interp.titulo_normalizado}»"
            if not self.escribe_en_calendar:
                self._r.pendiente("Normalizar título y color", detalle)
                continue
            if self._limite_alcanzado():
                return
            try:
                actual = self.cliente.obtener_evento(g.turno.evento_google_id)
            except EventoNoEncontradoError:
                continue
            visto = (g.titulo, g.color or None, g.turno.inicio, g.turno.fin)
            if (actual.titulo, actual.color or None, actual.inicio, actual.fin) != visto:
                continue  # cambió desde que se leyó: lo toma la pasada siguiente
            try:
                nuevo = self.cliente.actualizar_evento(actual.id, titulo=interp.titulo_normalizado,
                                                       color_id=interp.color_id_esperado, etag_esperado=actual.etag)
            except EventoCambiadoError:
                continue
            self._escrituras += 1
            self._aprender_color(interp.color_id_esperado, nuevo.color)
            self.repo.actualizar_turno(g.turno, nuevo.titulo, nuevo.color, g.origen)
            self._commit()
            self._r.titulos_normalizados += 1
            self._accion(f"Título normalizado: {detalle}")
