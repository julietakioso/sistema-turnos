"""Modelos de dominio puros para el sistema de turnos."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time
from enum import Enum
import unicodedata
from zoneinfo import ZoneInfo


class EstadoTurno(str, Enum):
    ACTIVO = "activo"
    CANCELADO = "cancelado"
    IGNORADO = "ignorado"


class EstadoVerificacion(str, Enum):
    PENDIENTE = "pendiente"
    RESUELTA = "resuelta"
    IGNORADA = "ignorada"


class MotivoVerificacion(str, Enum):
    NOMBRE_DESCONOCIDO = "nombre_desconocido"
    NOMBRE_COMPUESTO = "nombre_compuesto"
    CONFLICTO_EMPLEADA = "conflicto_empleada"
    SIN_COLOR = "sin_color"
    TITULO_INVALIDO = "titulo_invalido"
    CAMBIO_TURNO_SEGUIDO = "cambio_turno_seguido"
    TELEFONO_EXISTENTE = "telefono_existente"
    CONFLICTO_BLOQUEO = "conflicto_bloqueo"
    EMPLEADA_DE_BAJA = "empleada_de_baja"  # Turno futuro de una empleada que se borró en Nosotras
    TURNOS_SUPERPUESTOS = "turnos_superpuestos"  # Cargados a mano en el Calendar (RF10/RF16)
    LIBRE_FUERA_DE_HORARIO = "libre_fuera_de_horario"  # «Turno libre» a mano un día u hora en que no trabaja
    TELEFONO_NUEVO = "telefono_nuevo"  # El título trae un teléfono que no está en la ficha de esa clienta


@dataclass(frozen=True)
class FranjaHoraria:
    inicio: time
    fin: time

    def __post_init__(self) -> None:
        if self.inicio >= self.fin:
            raise ValueError(
                f"La hora de inicio ({self.inicio}) debe ser menor que la de fin ({self.fin})."
            )


def _unir_franjas(nombre: str, contexto: str, valor: object) -> tuple[FranjaHoraria, ...]:
    """Ordena las franjas de un día, une las que se tocan y rechaza las que se pisan."""
    lista = [valor] if isinstance(valor, FranjaHoraria) else list(valor)  # type: ignore[call-overload]
    if not lista:
        return ()
    lista.sort(key=lambda f: (f.inicio, f.fin))
    unidas: list[FranjaHoraria] = [lista[0]]
    for curr in lista[1:]:
        prev = unidas[-1]
        if curr.inicio < prev.fin:
            raise ValueError(
                f"Franjas superpuestas para '{nombre}' {contexto}: "
                f"{prev.inicio.strftime('%H:%M')}-{prev.fin.strftime('%H:%M')} y "
                f"{curr.inicio.strftime('%H:%M')}-{curr.fin.strftime('%H:%M')}."
            )
        if curr.inicio == prev.fin:
            # Franjas contiguas sin pausa se fusionan en un único tramo continuo
            unidas[-1] = FranjaHoraria(inicio=prev.inicio, fin=curr.fin)
        else:
            unidas.append(curr)
    return tuple(unidas)


def _normalizar_semana(nombre: str, horarios: Mapping[int, object]) -> dict[int, tuple[FranjaHoraria, ...]]:
    normalizados: dict[int, tuple[FranjaHoraria, ...]] = {}
    for dia_idx, valor in horarios.items():
        if isinstance(dia_idx, bool) or not isinstance(dia_idx, int) or not (0 <= dia_idx <= 6):
            raise ValueError(
                f"Día de semana inválido ({dia_idx!r}) para '{nombre}' (debe estar entre 0 y 6)."
            )
        franjas = _unir_franjas(nombre, f"en día {dia_idx}", valor)
        if franjas:
            normalizados[dia_idx] = franjas
    return normalizados


@dataclass(frozen=True)
class CambioDeHorario:
    """Su horario de la semana desde una fecha (por ejemplo, cuando termina o empieza la facultad).

    Con ``hasta`` es por un tiempo: después vuelve el de antes. Sin ``hasta``, hasta nuevo aviso.
    """

    desde: date
    horarios_por_dia: Mapping[int, tuple[FranjaHoraria, ...]]
    hasta: date | None = None  # incluido; None: hasta nuevo aviso


@dataclass(frozen=True)
class DiaEspecial:
    """Otro horario un día puntual (por ejemplo, Nochebuena de 9 a 14). Para un día que no trabaja
    está el día sin trabajar (``DiaCerrado`` con ``empleada_id``), que se ve en el Calendar."""

    fecha: date
    franjas: tuple[FranjaHoraria, ...]
    motivo: str = ""


@dataclass(frozen=True)
class Intervalo:
    inicio: datetime
    fin: datetime

    def __post_init__(self) -> None:
        if self.inicio >= self.fin:
            raise ValueError(
                f"El inicio ({self.inicio}) debe ser menor que el fin ({self.fin})."
            )

    @property
    def duracion_min(self) -> int:
        return int((self.fin - self.inicio).total_seconds() // 60)

    def se_superpone_con(self, otro: Intervalo) -> bool:
        return self.inicio < otro.fin and otro.inicio < self.fin


def clave_de_nombre(texto: str) -> str:
    """Nombre sin tildes, en minúsculas y con espacios simples, para compararlo."""
    sin_tildes = "".join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn")
    return " ".join(sin_tildes.lower().split())


@dataclass(frozen=True)
class Empleada:
    id: int
    nombre: str
    # Color de Google Calendar: ID de una etiqueta del calendario (sistema de colores de 2026)
    # o colorId clásico ("1" a "11") para eventos viejos.
    color_id: str
    bloque_habitual_min: int
    # Clave: día de la semana de datetime.date.weekday() (0 = lunes ... 6 = domingo)
    # Valor: una o más franjas horarias ordenadas y sin superposición (admite horario cortado).
    horarios_por_dia: dict[int, tuple[FranjaHoraria, ...]] = field(default_factory=dict)
    # Colores que tuvo antes: sus turnos ya cargados con esos colores se siguen reconociendo (RF17).
    colores_anteriores: tuple[str, ...] = ()
    # Nombres que tuvo antes: los títulos que todavía los dicen se reconocen y se pasan al nombre nuevo.
    nombres_anteriores: tuple[str, ...] = ()
    # Horario nuevo desde una fecha (ordenados): hasta esa fecha rige el de arriba.
    cambios_de_horario: tuple[CambioDeHorario, ...] = ()
    # Otro horario un día puntual: ese día manda sobre el de la semana.
    dias_especiales: tuple[DiaEspecial, ...] = ()

    def __post_init__(self) -> None:
        if not self.nombre.strip():
            raise ValueError("El nombre de la empleada no puede estar vacío.")
        if not self.color_id.strip():
            raise ValueError(f"La empleada '{self.nombre}' debe tener un color_id.")
        if self.bloque_habitual_min <= 0 or self.bloque_habitual_min % 15 != 0:
            raise ValueError(
                f"bloque_habitual_min debe ser múltiplo positivo de 15 (recibido: {self.bloque_habitual_min})."
            )
        object.__setattr__(self, "horarios_por_dia", _normalizar_semana(self.nombre, self.horarios_por_dia))
        cambios: dict[date, CambioDeHorario] = {}
        for c in self.cambios_de_horario:
            if c.desde in cambios:
                raise ValueError(f"'{self.nombre}' tiene dos cambios de horario desde el {c.desde:%d/%m/%Y}.")
            semana = _normalizar_semana(self.nombre, c.horarios_por_dia)
            if not semana:
                raise ValueError(f"El horario de '{self.nombre}' desde el {c.desde:%d/%m/%Y} no tiene ningún día.")
            if c.hasta is not None and c.hasta < c.desde:
                raise ValueError(f"El horario de '{self.nombre}' desde el {c.desde:%d/%m/%Y} termina antes de empezar.")
            cambios[c.desde] = CambioDeHorario(c.desde, semana, c.hasta)
        object.__setattr__(self, "cambios_de_horario", tuple(cambios[d] for d in sorted(cambios)))
        especiales: dict[date, DiaEspecial] = {}
        for d in self.dias_especiales:
            if d.fecha in especiales:
                raise ValueError(f"'{self.nombre}' tiene dos horarios para el {d.fecha:%d/%m/%Y}.")
            franjas = _unir_franjas(self.nombre, f"el {d.fecha:%d/%m/%Y}", d.franjas)
            if not franjas:
                raise ValueError(f"Falta el horario de '{self.nombre}' para el {d.fecha:%d/%m/%Y}.")
            especiales[d.fecha] = DiaEspecial(d.fecha, franjas, " ".join(d.motivo.split()))
        object.__setattr__(self, "dias_especiales", tuple(especiales[f] for f in sorted(especiales)))
        anteriores = tuple(dict.fromkeys(str(c).strip() for c in self.colores_anteriores if str(c).strip()))
        object.__setattr__(self, "colores_anteriores", tuple(c for c in anteriores if c != self.color_id))
        nombres: dict[str, str] = {}
        for nombre in self.nombres_anteriores:
            limpio = " ".join(str(nombre).split())
            clave = clave_de_nombre(limpio)
            if clave and clave != clave_de_nombre(self.nombre):
                nombres.setdefault(clave, limpio)
        object.__setattr__(self, "nombres_anteriores", tuple(nombres.values()))

    def cambio_vigente(self, fecha: date) -> CambioDeHorario | None:
        """El cambio de horario que rige ese día: de los que ya empezaron y no terminaron, el que empezó último."""
        vigente = None
        for cambio in self.cambios_de_horario:  # ordenados por desde
            if cambio.desde > fecha:
                break
            if cambio.hasta is None or fecha <= cambio.hasta:
                vigente = cambio
        return vigente

    def horario_semanal(self, fecha: date) -> Mapping[int, tuple[FranjaHoraria, ...]]:
        """El horario de la semana que rige ese día: el de un cambio que corre ese día, o el habitual."""
        cambio = self.cambio_vigente(fecha)
        return cambio.horarios_por_dia if cambio is not None else self.horarios_por_dia

    def dia_especial(self, fecha: date) -> DiaEspecial | None:
        return next((d for d in self.dias_especiales if d.fecha == fecha), None)

    def franjas_del_dia(self, fecha: date) -> tuple[FranjaHoraria, ...]:
        """Su horario ese día: el especial de esa fecha si hay, si no el de la semana que rige."""
        especial = self.dia_especial(fecha)
        if especial is not None:
            return especial.franjas
        return tuple(self.horario_semanal(fecha).get(fecha.weekday(), ()))

    def al_dia(self, hoy: date) -> Empleada:
        """Sin lo que ya pasó; desde hoy en adelante el horario queda igual.

        El último cambio sin fecha de fin que ya empezó pasa a ser el habitual (los anteriores a él ya no corren
        más); los que terminaron se sacan; los que vienen y los que corren por un tiempo quedan. También se sacan
        los días especiales viejos.
        """
        fijo = None
        for cambio in self.cambios_de_horario:
            if cambio.desde <= hoy and cambio.hasta is None:
                fijo = cambio
        return replace(
            self,
            horarios_por_dia=dict(fijo.horarios_por_dia) if fijo else self.horarios_por_dia,
            cambios_de_horario=tuple(c for c in self.cambios_de_horario
                                     if (fijo is None or c.desde > fijo.desde) and (c.hasta is None or c.hasta >= hoy)),
            dias_especiales=tuple(d for d in self.dias_especiales if d.fecha >= hoy),
        )

    def franjas_para_fecha(self, fecha: date, tz: ZoneInfo) -> tuple[Intervalo, ...]:
        franjas = self.franjas_del_dia(fecha)
        return tuple(
            Intervalo(
                inicio=datetime.combine(fecha, f.inicio, tzinfo=tz),
                fin=datetime.combine(fecha, f.fin, tzinfo=tz),
            )
            for f in franjas
        )


@dataclass
class Clienta:
    id: int
    nombre: str
    apellido: str
    telefono: str | None = None
    fecha_alta: date | None = None
    cumple: str | None = None  # «MM-DD» o, si se sabe el año, «AAAA-MM-DD»

    @property
    def nombre_completo(self) -> str:
        return f"{self.nombre} {self.apellido}".strip()


def _clave_alfabetica(texto: str) -> str:
    sin_tildes = "".join(
        c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn"
    )
    return " ".join(sin_tildes.lower().split())


def ordenar_clientas_alfabeticamente(clientas: Sequence[Clienta]) -> list[Clienta]:
    """Ordena la lista de clientas alfabéticamente sin distinguir mayúsculas ni tildes (RF18)."""
    return sorted(
        clientas,
        key=lambda c: (_clave_alfabetica(c.nombre), _clave_alfabetica(c.apellido), c.id),
    )


@dataclass
class Turno:
    inicio: datetime
    fin: datetime
    id: int | None = None
    clienta_id: int | None = None
    empleada_id: int | None = None
    evento_google_id: str | None = None
    servicio: str | None = None
    estado: EstadoTurno = EstadoTurno.ACTIVO
    grupo_id: str | None = None
    # Segunda empleada a descontar provisoriamente mientras un conflicto RF17 espera confirmación
    empleada_conflicto_id: int | None = None

    def __post_init__(self) -> None:
        if self.inicio >= self.fin:
            raise ValueError("El inicio del turno debe ser anterior a su fin.")

    @property
    def intervalo(self) -> Intervalo:
        return Intervalo(self.inicio, self.fin)

    def afecta_a_empleada(self, empleada_id: int) -> bool:
        return self.empleada_id == empleada_id or self.empleada_conflicto_id == empleada_id


@dataclass(frozen=True)
class BloqueLibre:
    empleada_id: int
    inicio: datetime
    fin: datetime
    id: int | None = None
    evento_google_id: str | None = None

    def __post_init__(self) -> None:
        if self.inicio >= self.fin:
            raise ValueError("El inicio del bloque LIBRE debe ser anterior a su fin.")

    @property
    def intervalo(self) -> Intervalo:
        return Intervalo(self.inicio, self.fin)


@dataclass(frozen=True)
class Bloqueo:
    inicio: datetime
    fin: datetime
    empleada_id: int | None = None  # None = bloquea todo el local (ej. feriado)
    id: int | None = None
    evento_google_id: str | None = None
    motivo: str = ""

    def __post_init__(self) -> None:
        if self.inicio >= self.fin:
            raise ValueError("El inicio del bloqueo debe ser anterior a su fin.")

    @property
    def intervalo(self) -> Intervalo:
        return Intervalo(self.inicio, self.fin)

    def aplica_a_empleada(self, empleada_id: int) -> bool:
        return self.empleada_id is None or self.empleada_id == empleada_id


@dataclass
class Verificacion:
    titulo_original: str
    motivo: MotivoVerificacion
    id: int | None = None
    turno_id: int | None = None
    clienta_sugerida_id: int | None = None
    estado: EstadoVerificacion = EstadoVerificacion.PENDIENTE


@dataclass(frozen=True)
class HorarioLocal:
    """Horario del local un día de la semana: abre, cierra y hasta qué hora empiezan los turnos.

    Lo que empieza antes de abrir o después del último turno es sobreturno. ``cierra`` puede ser más
    tarde que el último turno, por si el último se alarga.
    """

    abre: time
    cierra: time
    ultimo_turno: time

    def __post_init__(self) -> None:
        if self.abre >= self.cierra:
            raise ValueError("El local tiene que cerrar después de abrir.")
        if not (self.abre <= self.ultimo_turno < self.cierra):
            raise ValueError("El último turno tiene que ser entre que abre y antes de que cierre.")


@dataclass(frozen=True)
class DiaCerrado:
    """Feriado o día que no se trabaja (uno o varios días seguidos), del local o de una empleada."""

    id: str
    desde: date
    hasta: date  # inclusive
    motivo: str = ""
    feriado: bool = True  # en el Calendar: «FERIADO - motivo»; si no, «CERRADO - motivo»
    evento_google_id: str | None = None
    # None: no trabaja nadie (cierra el local). Si es de una empleada, solo ella no trabaja esos días:
    # en el Calendar es «NO DISPONIBLE - motivo - Empleada».
    empleada_id: int | None = None

    def __post_init__(self) -> None:
        if self.hasta < self.desde:
            raise ValueError("El último día no puede ser antes del primero.")

    def incluye(self, fecha: date) -> bool:
        return self.desde <= fecha <= self.hasta


# Mensaje de los recordatorios por WhatsApp (RF21): {nombre} de la clienta, {dia} («mañana miércoles 9/12» o
# «el lunes 14/12») y {hora} de su primer turno. Se cambia en Nosotras → Avanzados.
MENSAJE_RECORDATORIO = "¡Hola, {nombre}! Te recordamos tu turno para {dia} a las {hora}. ¡Te esperamos!"
MAX_MENSAJE_RECORDATORIO = 1000

# Invitar a volver (Clientas): el mensaje por WhatsApp para las que hace más de un mes que no vienen y no tienen
# turno, con {nombre} de la clienta y el {descuento} («10%» o «$5.000»). Los dos se cambian en esa pantalla.
MENSAJE_VOLVER = ("¡Hola, {nombre}! Hace un tiempito que no te vemos. Te esperamos con {descuento} de descuento en "
                  "tu próximo turno. ¿Querés que te agende uno?")
DESCUENTO_VOLVER = "10%"
MAX_DESCUENTO = 20

# Cumpleaños (Clientas): el saludo por WhatsApp el día de su cumple, con {nombre} y el {regalo} («15% de descuento»
# o «un esmaltado de regalo»). Los dos se cambian en Clientas → Cumpleaños.
MENSAJE_CUMPLE = ("¡Feliz cumpleaños, {nombre}! 🎂 Para festejarlo te regalamos {regalo} en tu próximo turno. "
                  "¡Te esperamos!")
REGALO_CUMPLE = "un 15% de descuento"
MAX_REGALO = 60


@dataclass(frozen=True)
class ConfigSistema:
    zona_horaria: ZoneInfo
    fecha_implementacion: date
    modo_solo_lectura: bool
    calendario_id: str
    hoja_sheets_id: str
    credenciales_path: str
    password_local: str
    semanas_libre_adelante: int
    empleadas: tuple[Empleada, ...]
    intervalo_sync_segundos: int = 15
    # Último horario de inicio para dar turnos: más tarde es sobreturno. El horario de cada empleada
    # puede terminar después (por ejemplo 19:30), por si el último turno se alarga.
    ultimo_turno: time = time(18, 30)
    # Horario del local por día de la semana (0 = lunes); None ese día = no abre. Sin cargar (None),
    # rige solo ``ultimo_turno`` para todos los días.
    horario_local: Mapping[int, HorarioLocal | None] | None = None
    dias_cerrados: tuple[DiaCerrado, ...] = ()  # feriados y días sin trabajar
    mensaje_recordatorio: str = MENSAJE_RECORDATORIO
    descuento_volver: str = DESCUENTO_VOLVER
    mensaje_volver: str = MENSAJE_VOLVER
    regalo_cumple: str = REGALO_CUMPLE
    mensaje_cumple: str = MENSAJE_CUMPLE
    # Pasaje: el color «predeterminado» del calendario se ve como el de una empleada. Los turnos sin color que
    # empiezan antes de ``sin_color_hasta`` se leen como de ella (``sin_color_de``, su nombre). Desde esa fecha
    # un turno sin color va a Verificación.
    sin_color_de: str = ""
    sin_color_hasta: date | None = None
    # Resumen de la semana (Nosotras → Avanzados → Resumen): su contraseña (guardada cifrada; si se borra, se crea
    # una nueva), si llega por mail cada sábado y a qué mail (vacío: el del calendario).
    clave_resumen: str = ""
    resumen_por_mail: bool = True
    mail_resumen: str = ""


def empleada_por_nombre(nombre: str, empleadas: Sequence[Empleada]) -> Empleada | None:
    """La empleada que se llama así (sin importar tildes ni mayúsculas) o, si no hay, la que se llamaba así antes."""
    clave = clave_de_nombre(nombre)
    if not clave:
        return None
    for e in empleadas:
        if clave_de_nombre(e.nombre) == clave:
            return e
    for e in empleadas:
        if any(clave_de_nombre(n) == clave for n in e.nombres_anteriores):
            return e
    return None
