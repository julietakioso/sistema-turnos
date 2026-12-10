"""Resumen de la semana (Nosotras → Avanzados, con contraseña): cómo fue la semana o el mes, para comparar.

Sale de lo que anota el sistema: los turnos, las clientas que se agregaron a la lista, los mensajes de Invitar a
volver (y si después volvieron, con qué descuento) y los saludos de cumpleaños. La semana va de domingo a sábado:
el sábado, 2 horas después de que empezó el último turno (sin turnos, a las 17), llega por mail con el PDF.
"""

from __future__ import annotations

import calendar
import json
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta

from turnos.clientas import listar_clientas
from turnos.cumples import saludos_entre
from turnos.modelos import Clienta, ConfigSistema, EstadoTurno
from turnos.repositorio import Repositorio, a_texto

DIAS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
DIAS_CORTOS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")
MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre")
SABADO = 5
DESPUES_DEL_ULTIMO = timedelta(hours=2)  # el resumen sale 2 horas después de que empezó el último turno del sábado
HORA_SIN_TURNOS = time(17)  # si el sábado no hubo turnos
CLAVE_MANDADO = "resumen_mandado"  # en estado_sync: el último sábado que ya se mandó (o se dio por visto)
SIN_EMPLEADA = "Sin empleada"


# ---------------------------------------------------------------- períodos
@dataclass(frozen=True)
class Periodo:
    tipo: str  # «semana» (de domingo a sábado) o «mes»
    desde: date
    hasta: date  # incluido

    @property
    def dias(self) -> list[date]:
        return [self.desde + timedelta(days=i) for i in range((self.hasta - self.desde).days + 1)]

    @property
    def titulo(self) -> str:
        """«Semana del 30 de noviembre al 5 de diciembre» o «Diciembre de 2026»."""
        if self.tipo == "mes":
            return f"{MESES[self.desde.month - 1].capitalize()} de {self.desde.year}"
        return f"Semana del {_dia_mes(self.desde, self.hasta)} al {self.hasta.day} de {MESES[self.hasta.month - 1]}"

    @property
    def corto(self) -> str:
        """Para el asunto del mail y el gráfico: «30/11 al 5/12» o «diciembre 2026»."""
        if self.tipo == "mes":
            return f"{MESES[self.desde.month - 1]} {self.desde.year}"
        return f"{self.desde.day}/{self.desde.month} al {self.hasta.day}/{self.hasta.month}"

    @property
    def etiqueta(self) -> str:
        """Debajo de cada barra del gráfico: «30/11» (el domingo) o «dic»."""
        if self.tipo == "mes":
            return MESES[self.desde.month - 1][:3]
        return f"{self.desde.day}/{self.desde.month}"

    @property
    def nombre(self) -> str:
        return "la semana" if self.tipo == "semana" else "el mes"

    @property
    def nombre_anterior(self) -> str:
        return "la semana anterior" if self.tipo == "semana" else "el mes anterior"

    def anterior(self) -> Periodo:
        return periodo(self.tipo, self.desde - timedelta(days=1))

    def siguiente(self) -> Periodo:
        return periodo(self.tipo, self.hasta + timedelta(days=1))


def _dia_mes(fecha: date, otra: date) -> str:
    """«30 de noviembre» si el otro día es de otro mes; si no, solo «1»."""
    if (fecha.year, fecha.month) == (otra.year, otra.month):
        return str(fecha.day)
    anio = f" de {fecha.year}" if fecha.year != otra.year else ""
    return f"{fecha.day} de {MESES[fecha.month - 1]}{anio}"


def semana_de(fecha: date) -> Periodo:
    """La semana (de domingo a sábado) que tiene ese día."""
    sabado = fecha + timedelta(days=(SABADO - fecha.weekday()) % 7)
    return Periodo("semana", sabado - timedelta(days=6), sabado)


def mes_de(fecha: date) -> Periodo:
    return Periodo("mes", fecha.replace(day=1), fecha.replace(day=calendar.monthrange(fecha.year, fecha.month)[1]))


def periodo(tipo: str, fecha: date) -> Periodo:
    return mes_de(fecha) if tipo == "mes" else semana_de(fecha)


# ---------------------------------------------------------------- el resumen
@dataclass(frozen=True)
class Franja:
    """Lo que trabajó una empleada un día: de su primer turno al último."""

    empleada: str
    desde: time
    hasta: time
    turnos: int
    minutos: int


@dataclass(frozen=True)
class Dia:
    fecha: date
    franjas: list[Franja]

    @property
    def turnos(self) -> int:
        return sum(f.turnos for f in self.franjas)


@dataclass(frozen=True)
class PorEmpleada:
    empleada: str
    turnos: int
    minutos: int
    dias: int  # días con turnos


@dataclass(frozen=True)
class PorDescuento:
    descuento: str
    invitadas: int
    volvieron: int

    @property
    def porcentaje(self) -> int:
        return round(100 * self.volvieron / self.invitadas) if self.invitadas else 0


@dataclass(frozen=True)
class Invitaciones:
    mandadas: int  # mensajes de Invitar a volver mandados en el período
    volvieron: int  # invitadas (en cualquier momento) que volvieron en el período
    mandadas_total: int  # desde que se usa, hasta el fin del período
    volvieron_total: int  # de esas, las que ya volvieron
    con_turno: int  # de esas, las que sacaron turno y todavía no vinieron
    por_descuento: tuple[PorDescuento, ...] = ()

    @property
    def porcentaje(self) -> int | None:
        return round(100 * self.volvieron_total / self.mandadas_total) if self.mandadas_total else None


@dataclass(frozen=True)
class Resumen:
    periodo: Periodo
    turnos: int
    minutos: int
    clientas: int  # distintas que vinieron
    sin_clienta: int  # turnos que todavía no tienen clienta (Verificación)
    cancelados: int
    nuevas: tuple[Clienta, ...]  # las que se agregaron a la lista
    por_empleada: tuple[PorEmpleada, ...]
    dias: tuple[Dia, ...]  # solo los días con turnos
    invitaciones: Invitaciones
    saludos: int  # cumpleaños saludados
    generado: datetime
    por_venir: int = 0  # turnos del período que todavía no terminaron (también se cuentan)
    anterior: Resumen | None = field(default=None, repr=False)

    @property
    def en_curso(self) -> bool:
        """El período todavía no terminó (el sábado, después del último turno, ya cuenta como terminado)."""
        return self.por_venir > 0 or self.generado.date() < self.periodo.hasta

    @property
    def aviso_en_curso(self) -> str:
        if not self.en_curso:
            return ""
        nombre = "La semana" if self.periodo.tipo == "semana" else "El mes"
        if not self.por_venir:
            return f"{nombre} todavía no terminó."
        faltan = "el turno que falta" if self.por_venir == 1 else f"los {self.por_venir} turnos que faltan"
        return f"{nombre} todavía no terminó: cuenta también {faltan}."

    def antes(self, que: str) -> int | None:
        """El mismo número en el período anterior (None si no se comparó)."""
        return None if self.anterior is None else valor(self.anterior, que)

    def comparar(self, que: str, *, mayuscula: bool = True) -> str:
        """«5 más que la semana anterior». Si el período no terminó, una resta engañaría (falta lo que viene):
        solo se muestra el número de antes («La semana anterior: 34»)."""
        antes = self.antes(que)
        if antes is None:
            return ""
        en_horas = que == "minutos"
        if self.en_curso:
            texto = f"{self.periodo.nombre_anterior}: {horas(antes) if en_horas else antes}"
            return texto[0].upper() + texto[1:] if mayuscula else texto
        return comparacion(valor(self, que), antes, self.periodo.nombre_anterior, en_horas=en_horas)

    def empleada_antes(self, empleada: str) -> int | None:
        if self.anterior is None:
            return None
        return next((e.turnos for e in self.anterior.por_empleada if e.empleada == empleada), 0)

    @property
    def columna_antes(self) -> str:
        """Título de la columna de la tabla por empleada: la diferencia o, si no terminó, el número de antes."""
        return "Antes" if self.en_curso else "vs. antes"

    def empleada_comparada(self, empleada: str, turnos: int) -> str:
        antes = self.empleada_antes(empleada)
        if antes is None:
            return ""
        return str(antes) if self.en_curso else signo(turnos, antes)


def valor(r: Resumen, que: str) -> int:
    return {"turnos": r.turnos, "minutos": r.minutos, "clientas": r.clientas, "nuevas": len(r.nuevas),
            "cancelados": r.cancelados, "invitadas": r.invitaciones.mandadas, "volvieron": r.invitaciones.volvieron,
            "saludos": r.saludos}[que]


def _limites(repo: Repositorio, p: Periodo) -> tuple[datetime, datetime]:
    return (datetime.combine(p.desde, time(0), tzinfo=repo.tz),
            datetime.combine(p.hasta + timedelta(days=1), time(0), tzinfo=repo.tz))


def armar_resumen(repo: Repositorio, config: ConfigSistema, p: Periodo, ahora: datetime, *,
                  comparar: bool = True) -> Resumen:
    """Los números de ese período (y, con ``comparar``, también los del anterior)."""
    desde, hasta = _limites(repo, p)
    nombres = repo.nombres_de_empleadas() | {e.id: e.nombre for e in config.empleadas}
    turnos = repo.turnos_entre(desde, hasta, estados=(EstadoTurno.ACTIVO, EstadoTurno.CANCELADO))
    turnos = [g.turno for g in turnos if desde <= g.turno.inicio < hasta]  # los que empiezan en el período
    activos = [t for t in turnos if t.estado == EstadoTurno.ACTIVO]
    por_dia: dict[date, dict[str, list[tuple[datetime, datetime]]]] = {}
    for t in activos:
        inicio, fin = t.inicio.astimezone(repo.tz), t.fin.astimezone(repo.tz)
        empleada = nombres.get(t.empleada_id, SIN_EMPLEADA) if t.empleada_id is not None else SIN_EMPLEADA
        por_dia.setdefault(inicio.date(), {}).setdefault(empleada, []).append((inicio, fin))
    orden = [e.nombre for e in config.empleadas]

    def clave(nombre: str) -> tuple[int, str]:
        return (orden.index(nombre) if nombre in orden else len(orden) + (nombre == SIN_EMPLEADA), nombre)

    dias = tuple(
        Dia(fecha, [Franja(emp, min(i for i, _ in ts).time(), _hasta(max(f for _, f in ts), fecha), len(ts),
                           sum(_minutos(i, f) for i, f in ts))
                    for emp, ts in sorted(empleadas.items(), key=lambda x: clave(x[0]))])
        for fecha, empleadas in sorted(por_dia.items()))
    totales: dict[str, list[int]] = {}
    for d in dias:
        for f in d.franjas:
            t = totales.setdefault(f.empleada, [0, 0, 0])
            t[0], t[1], t[2] = t[0] + f.turnos, t[1] + f.minutos, t[2] + 1
    resumen = Resumen(
        periodo=p, turnos=len(activos), minutos=sum(f.minutos for d in dias for f in d.franjas),
        clientas=len({t.clienta_id for t in activos if t.clienta_id is not None}),
        sin_clienta=sum(1 for t in activos if t.clienta_id is None), cancelados=len(turnos) - len(activos),
        nuevas=tuple(sorted((c for c in listar_clientas(repo.conexion)
                             if c.fecha_alta and p.desde <= c.fecha_alta <= p.hasta),
                            key=lambda c: (c.fecha_alta, c.id or 0))),
        por_empleada=tuple(sorted((PorEmpleada(emp, *t) for emp, t in totales.items()),
                                  key=lambda x: clave(x.empleada))),
        dias=dias, invitaciones=_invitaciones(repo, desde, hasta, ahora),
        saludos=saludos_entre(repo, desde, hasta), generado=ahora,
        por_venir=sum(1 for t in activos if t.fin > ahora),
    )
    if comparar:
        resumen = replace(resumen, anterior=armar_resumen(repo, config, p.anterior(), ahora, comparar=False))
    return resumen


def _minutos(inicio: datetime, fin: datetime) -> int:
    return int((fin - inicio).total_seconds() // 60)


def _hasta(fin: datetime, dia: date) -> time:
    """La hora de fin; si termina después de medianoche, 23:59 (no pasa, pero no rompe)."""
    return fin.time() if fin.date() == dia else time(23, 59)


def _invitaciones(repo: Repositorio, desde: datetime, hasta: datetime, ahora: datetime) -> Invitaciones:
    """De cada mensaje mandado, el primer turno suyo después del mensaje: si ya empezó, volvió."""
    tope = a_texto(min(hasta, ahora))
    filas = repo.conexion.execute(
        """SELECT h.enviada, h.descuento,
                  (SELECT MIN(t.inicio) FROM turnos t WHERE t.clienta_id = h.clienta_id AND t.estado = ?
                   AND t.inicio > h.enviada) AS volvio
           FROM historial_invitaciones h WHERE h.enviada < ? ORDER BY h.enviada""",
        (EstadoTurno.ACTIVO.value, a_texto(hasta)),
    ).fetchall()
    d = a_texto(desde)
    descuentos: dict[str, list[int]] = {}
    for f in filas:
        cuenta = descuentos.setdefault(f["descuento"] or "sin anotar", [0, 0])
        cuenta[0] += 1
        cuenta[1] += bool(f["volvio"] and f["volvio"] < tope)
    return Invitaciones(
        mandadas=sum(1 for f in filas if f["enviada"] >= d),
        volvieron=sum(1 for f in filas if f["volvio"] and d <= f["volvio"] < tope),
        mandadas_total=len(filas),
        volvieron_total=sum(1 for f in filas if f["volvio"] and f["volvio"] < tope),
        con_turno=sum(1 for f in filas if f["volvio"] and f["volvio"] >= tope),
        por_descuento=tuple(PorDescuento(k, *v) for k, v in descuentos.items()),
    )


def tendencia(repo: Repositorio, config: ConfigSistema, p: Periodo, ahora: datetime,
              cuantos: int | None = None) -> list[Resumen]:
    """Los últimos períodos hasta ``p`` (8 semanas o 6 meses), del más viejo al más nuevo, para el gráfico. Los
    de antes de que se usara el sistema (``fecha_implementacion``) no van."""
    cuantos = cuantos or (8 if p.tipo == "semana" else 6)
    periodos = [p]
    while len(periodos) < cuantos and periodos[0].anterior().hasta >= config.fecha_implementacion:
        periodos.insert(0, periodos[0].anterior())
    return [armar_resumen(repo, config, x, ahora, comparar=False) for x in periodos]


# ---------------------------------------------------------------- textos
def horas(minutos: int) -> str:
    """«4 h 30», «3 h», «45 min» o «0 h»."""
    if not minutos:
        return "0 h"
    h, m = divmod(abs(minutos), 60)
    if not h:
        return f"{m} min"
    return f"{h} h {m:02d}" if m else f"{h} h"


def hora(t: time) -> str:
    return f"{t.hour}:{t.minute:02d}"


def comparacion(ahora_: int, antes: int | None, nombre_anterior: str, *, en_horas: bool = False) -> str:
    """«5 más que la semana anterior», «2 h menos que el mes anterior» o «igual que la semana anterior»."""
    if antes is None:
        return ""
    diferencia = ahora_ - antes
    if diferencia == 0 or (en_horas and abs(diferencia) < 1):
        return f"igual que {nombre_anterior}"
    cuanto = horas(diferencia) if en_horas else str(abs(diferencia))
    return f"{cuanto} {'más' if diferencia > 0 else 'menos'} que {nombre_anterior}"


def signo(ahora_: int, antes: int | None) -> str:
    """Para las tablas: «+3», «−2» o «=»."""
    if antes is None:
        return ""
    d = ahora_ - antes
    return "=" if d == 0 else (f"+{d}" if d > 0 else f"−{-d}")


def dia_largo(fecha: date) -> str:
    """«Lunes 1 de diciembre»."""
    return f"{DIAS[fecha.weekday()].capitalize()} {fecha.day} de {MESES[fecha.month - 1]}"


def dia_corto(fecha: date) -> str:
    """«lun 1/12»."""
    return f"{DIAS_CORTOS[fecha.weekday()]} {fecha.day}/{fecha.month}"


def cuando(momento: datetime, hoy: date) -> str:
    """«hoy a las 17:05», «ayer a las 9:30» o «el sáb 6/12 a las 17:05»."""
    dia = momento.date()
    texto = "hoy" if dia == hoy else ("ayer" if dia == hoy - timedelta(days=1) else f"el {dia_corto(dia)}")
    return f"{texto} a las {momento.hour}:{momento.minute:02d}"


def lista_de_nombres(nombres: list[str], maximo: int = 40) -> str:
    """«Ana, Bea y Caro»; si son muchas, «…y 12 más»."""
    if not nombres:
        return ""
    if len(nombres) > maximo:
        return ", ".join(nombres[:maximo]) + f" y {len(nombres) - maximo} más"
    return nombres[0] if len(nombres) == 1 else ", ".join(nombres[:-1]) + " y " + nombres[-1]


# ---------------------------------------------------------------- el mail de cada sábado
def momento_del_resumen(repo: Repositorio, sabado: date) -> datetime:
    """El sábado, 2 horas después de que empezó el último turno (y no antes de que termine), para que todas
    hayan terminado. Si ese sábado no hubo turnos, a las 17."""
    desde = datetime.combine(sabado, time(0), tzinfo=repo.tz)
    turnos = [g.turno for g in repo.turnos_entre(desde, desde + timedelta(days=1)) if g.turno.inicio >= desde]
    if not turnos:
        return datetime.combine(sabado, HORA_SIN_TURNOS, tzinfo=repo.tz)
    return max(max(t.inicio for t in turnos) + DESPUES_DEL_ULTIMO, max(t.fin for t in turnos))


def ultimo_sabado(hoy: date) -> date:
    return hoy - timedelta(days=(hoy.weekday() - SABADO) % 7)


def leer_mandado(repo: Repositorio) -> dict | None:
    texto = repo.leer_estado(CLAVE_MANDADO)
    try:
        return json.loads(texto) if texto else None
    except ValueError:
        return None


def resumen_pendiente(repo: Repositorio, ahora: datetime) -> date | None:
    """El sábado cuyo resumen toca mandar ahora, o None. La primera vez solo anota cuál fue el último (no manda
    uno viejo); si la PC estuvo apagada el sábado, sale apenas se prende (solo el de la última semana)."""
    sabado = ultimo_sabado(ahora.astimezone(repo.tz).date())
    mandado = leer_mandado(repo)
    if mandado is None:
        visto = sabado if ahora >= momento_del_resumen(repo, sabado) else sabado - timedelta(days=7)
        anotar_mandado(repo, visto, ahora, primera_vez=True)
        return None
    if mandado.get("sabado", "") >= sabado.isoformat() or ahora < momento_del_resumen(repo, sabado):
        return None
    return sabado


def anotar_mandado(repo: Repositorio, sabado: date, ahora: datetime, *, correo_id: int | None = None,
                   error: str | None = None, primera_vez: bool = False) -> None:
    datos: dict = {"sabado": sabado.isoformat(), "cuando": a_texto(ahora)}
    if correo_id is not None:
        datos["correo"] = correo_id
    if error:
        datos["error"] = error
    if primera_vez:
        datos["primera_vez"] = True
    repo.guardar_estado(CLAVE_MANDADO, json.dumps(datos, ensure_ascii=False))
    repo.commit()


def mandar_si_toca(repo: Repositorio, config: ConfigSistema, ahora: datetime) -> int | None:
    """Para la sincronización: si llegó el momento del resumen del sábado, lo deja en la cola de mails (sale en
    la misma pasada). Devuelve el número de mail, o None. Si está apagado o es de antes de que se usara el
    sistema, ese sábado se da por visto sin mandar nada."""
    sabado = resumen_pendiente(repo, ahora)
    if sabado is None:
        return None
    if not config.resumen_por_mail or sabado < config.fecha_implementacion:
        anotar_mandado(repo, sabado, ahora)
        return None
    correo_id = encolar_resumen(repo, config, semana_de(sabado), ahora)
    anotar_mandado(repo, sabado, ahora, correo_id=correo_id)
    return correo_id


def encolar_resumen(repo: Repositorio, config: ConfigSistema, p: Periodo, ahora: datetime, *,
                    reservado: timedelta = timedelta(0), automatico: bool = True) -> int:
    """Arma el resumen con su PDF y lo deja para mandar (al mail del resumen o, si no hay, al del calendario)."""
    from turnos.correo import encolar  # noqa: PLC0415 - correo carga lo de Google: solo cuando se manda
    from turnos.resumen_pdf import armar_pdf  # noqa: PLC0415 - el PDF usa este módulo

    r = armar_resumen(repo, config, p, ahora)
    pdf = armar_pdf(r, tendencia(repo, config, p, ahora))
    return encolar(repo, asunto_del_mail(r), cuerpo_del_mail(r, automatico=automatico), ahora, reservado=reservado,
                   adjunto=(nombre_del_pdf(p), pdf), para=config.mail_resumen or None)


def _cuantos(n: int, uno: str, varios: str) -> str:
    return f"{n} {uno if n == 1 else varios}"


def cuerpo_del_mail(r: Resumen, *, automatico: bool = True) -> str:
    """El texto del mail; el detalle va en el PDF."""
    p, inv = r.periodo, r.invitaciones
    comparado = r.comparar("turnos", mayuscula=False)
    renglones = [
        f"{_cuantos(r.turnos, 'turno', 'turnos')}{f' ({comparado})' if comparado else ''}, "
        f"{horas(r.minutos)} de turnos en total.",
        f"{_cuantos(r.clientas, 'clienta atendida', 'clientas atendidas')}; "
        f"{_cuantos(len(r.nuevas), 'nueva', 'nuevas')}.",
    ]
    if r.por_empleada:
        renglones.append("Por empleada: " + ", ".join(f"{e.empleada} {e.turnos}" for e in r.por_empleada) + ".")
    if inv.mandadas or inv.volvieron or inv.mandadas_total:
        renglones.append(f"Invitar a volver: {inv.mandadas} {'mensaje' if inv.mandadas == 1 else 'mensajes'}; "
                         f"{'volvió' if inv.volvieron == 1 else 'volvieron'} {inv.volvieron} de las invitadas.")
    if r.saludos:
        renglones.append(f"Cumpleaños: {r.saludos} {'saludo' if r.saludos == 1 else 'saludos'}.")
    lista = "\n".join(f"• {x}" for x in renglones)
    titulo = p.titulo[0].lower() + p.titulo[1:]
    cual = f"la {titulo}" if p.tipo == "semana" else titulo
    pie = ("Este mail lo manda MiAgendita cada sábado, 2 horas después del último turno. Se apaga en Nosotras → "
           "Avanzados → Resumen." if automatico else "Lo mandaron a mano desde MiAgendita (Nosotras → Avanzados → "
           "Resumen).")
    verbo = "va" if r.en_curso else "fue"
    return (f"Hola,\n\nAsí {verbo} {cual}:\n\n{lista}\n\nEl detalle (cada día, la franja de cada una y si el "
            f"descuento sirve) está en el PDF adjunto y en MiAgendita → Nosotras → Avanzados → Resumen.\n\n—\n{pie}\n")


def asunto_del_mail(r: Resumen) -> str:
    """«Resumen de la semana (6/12 al 12/12)» o «Resumen del mes (diciembre 2026)»."""
    return f"Resumen {'de la semana' if r.periodo.tipo == 'semana' else 'del mes'} ({r.periodo.corto})"


def nombre_del_pdf(p: Periodo) -> str:
    """Solo letras, números, espacios y guiones: «Resumen semana 30-11 al 05-12-2026.pdf»."""
    if p.tipo == "mes":
        return f"Resumen {MESES[p.desde.month - 1]} {p.desde.year}.pdf"
    return f"Resumen semana {p.desde:%d-%m} al {p.hasta:%d-%m-%Y}.pdf"


__all__ = [
    "CLAVE_MANDADO", "Dia", "Franja", "Invitaciones", "Periodo", "PorDescuento", "PorEmpleada", "Resumen",
    "anotar_mandado", "armar_resumen", "asunto_del_mail", "comparacion", "cuando", "cuerpo_del_mail", "dia_corto",
    "dia_largo", "encolar_resumen", "hora", "horas", "leer_mandado", "lista_de_nombres", "mandar_si_toca", "mes_de",
    "momento_del_resumen", "nombre_del_pdf", "periodo", "resumen_pendiente", "semana_de", "signo", "tendencia",
    "ultimo_sabado", "valor",
]
