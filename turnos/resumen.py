"""Resumen de la semana (Nosotras → Avanzados, con contraseña): cómo fue la semana o el mes, para comparar.

Sale de lo que anota el sistema: los turnos, las clientas que se agregaron a la lista, los mensajes de Invitar a
volver (y si después volvieron, con qué descuento) y los saludos de cumpleaños. La semana va de lunes a sábado: el
domingo no cuenta para nada (tampoco en el mes). El sábado, 45 minutos después de que termina el último turno (sin
turnos, a las 17), llega por mail con el PDF.
"""

from __future__ import annotations

import calendar
import json
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta

from turnos.clientas import listar_clientas
from turnos.empleadas import HEX_CLASICOS, colores_guardados
from turnos.modelos import Clienta, ConfigSistema, EstadoTurno
from turnos.repositorio import Repositorio, a_texto, de_texto

DIAS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
DIAS_CORTOS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")
MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre")
SABADO, DOMINGO = 5, 6
HORA_SIN_TURNOS = time(17)  # si el sábado no hubo turnos
DESPUES_DEL_ULTIMO = timedelta(minutes=45)  # el resumen sale 45 minutos después de que termina el último turno
CLAVE_MANDADO = "resumen_mandado"  # en estado_sync: el último sábado que ya se mandó (o se dio por visto)
SIN_EMPLEADA = "Sin empleada"
COLOR_SIN_DATO = "#a38a97"  # el gris de la agenda para un color que no se conoce
_HEX = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def cuenta(dia: date) -> bool:
    """El domingo no entra en el resumen."""
    return dia.weekday() != DOMINGO


# ---------------------------------------------------------------- períodos
@dataclass(frozen=True)
class Periodo:
    tipo: str  # «semana» (de lunes a sábado) o «mes»
    desde: date
    hasta: date  # incluido

    @property
    def titulo(self) -> str:
        """«Semana del 7 al 12 de diciembre» o «Diciembre de 2026»."""
        if self.tipo == "mes":
            return f"{MESES[self.desde.month - 1].capitalize()} de {self.desde.year}"
        return f"Semana del {_dia_mes(self.desde, self.hasta)} al {self.hasta.day} de {MESES[self.hasta.month - 1]}"

    @property
    def corto(self) -> str:
        """Para el asunto del mail: «7/12 al 12/12» o «diciembre 2026»."""
        if self.tipo == "mes":
            return f"{MESES[self.desde.month - 1]} {self.desde.year}"
        return f"{self.desde.day}/{self.desde.month} al {self.hasta.day}/{self.hasta.month}"

    @property
    def etiqueta(self) -> str:
        """Debajo de cada barra del gráfico: «7/12» (el lunes) o «dic»."""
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
        if self.tipo == "mes":
            return mes_de(self.desde - timedelta(days=1))
        return semana_de(self.desde - timedelta(days=7))

    def siguiente(self) -> Periodo:
        if self.tipo == "mes":
            return mes_de(self.hasta + timedelta(days=1))
        return semana_de(self.desde + timedelta(days=7))


def _dia_mes(fecha: date, otra: date) -> str:
    """«30 de noviembre» si el otro día es de otro mes; si no, solo «7»."""
    if (fecha.year, fecha.month) == (otra.year, otra.month):
        return str(fecha.day)
    anio = f" de {fecha.year}" if fecha.year != otra.year else ""
    return f"{fecha.day} de {MESES[fecha.month - 1]}{anio}"


def semana_de(fecha: date) -> Periodo:
    """La semana de lunes a sábado que tiene ese día (el domingo es de la que terminó el sábado)."""
    lunes = fecha - timedelta(days=fecha.weekday())
    return Periodo("semana", lunes, lunes + timedelta(days=5))


def mes_de(fecha: date) -> Periodo:
    return Periodo("mes", fecha.replace(day=1), fecha.replace(day=calendar.monthrange(fecha.year, fecha.month)[1]))


def periodo(tipo: str, fecha: date) -> Periodo:
    return mes_de(fecha) if tipo == "mes" else semana_de(fecha)


# ---------------------------------------------------------------- el resumen
@dataclass(frozen=True)
class Franja:
    """Lo que trabajó una empleada un día: de su primer turno a que terminó el último."""

    empleada: str
    desde: time
    hasta: time
    turnos: int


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


@dataclass(frozen=True)
class Promedios:
    """Los turnos por semana de cada una en el mes anterior (contra eso se compara la semana)."""

    mes: Periodo
    por_empleada: dict[str, float]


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
    clientas: int  # distintas que vinieron
    sin_clienta: int  # turnos que todavía no tienen clienta (Verificación)
    nuevas: tuple[Clienta, ...]  # las que se agregaron a la lista
    por_empleada: tuple[PorEmpleada, ...]
    dias: tuple[Dia, ...]  # solo los días con turnos
    invitaciones: Invitaciones
    saludos: int  # cumpleaños saludados
    generado: datetime
    por_venir: int = 0  # turnos del período que todavía no terminaron (también se cuentan)
    colores: dict[str, str] = field(default_factory=dict)  # el color de agenda de cada una
    promedios: Promedios | None = None  # semana: el promedio semanal de cada una el mes anterior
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
        if self.en_curso:
            texto = f"{self.periodo.nombre_anterior}: {antes}"
            return texto[0].upper() + texto[1:] if mayuscula else texto
        return comparacion(valor(self, que), antes, self.periodo.nombre_anterior)

    def color(self, empleada: str) -> str:
        return self.colores.get(empleada, COLOR_SIN_DATO)

    @property
    def columna_empleada(self) -> str:
        """Título de la columna que compara a cada una (vacío: no hay con qué)."""
        if self.periodo.tipo == "semana":
            return f"vs. promedio semanal de {MESES[self.promedios.mes.desde.month - 1]}" if self.promedios else ""
        if self.anterior is None:
            return ""
        return "El mes anterior" if self.en_curso else "vs. el mes anterior"

    def comparacion_empleada(self, e: PorEmpleada) -> tuple[str, str]:
        """(la diferencia, una nota): «+1,6» y «promedio 12,4». La semana, contra su promedio semanal del mes
        anterior; el mes, contra el mes anterior."""
        if self.periodo.tipo == "semana":
            if self.promedios is None:
                return "", ""
            promedio = self.promedios.por_empleada.get(e.empleada, 0.0)
            if not promedio:
                return "—", f"sin turnos en {MESES[self.promedios.mes.desde.month - 1]}"
            nota = f"promedio {decimal(promedio)}"
            return ("", nota) if self.en_curso else (diferencia(e.turnos - promedio), nota)
        antes = self.empleada_antes(e.empleada)
        if antes is None:
            return "", ""
        return (str(antes), "") if self.en_curso else (signo(e.turnos, antes), "")

    def empleada_antes(self, empleada: str) -> int | None:
        if self.anterior is None:
            return None
        return next((e.turnos for e in self.anterior.por_empleada if e.empleada == empleada), 0)


def valor(r: Resumen, que: str) -> int:
    return {"turnos": r.turnos, "clientas": r.clientas, "nuevas": len(r.nuevas), "invitadas": r.invitaciones.mandadas,
            "volvieron": r.invitaciones.volvieron, "saludos": r.saludos}[que]


def _limites(repo: Repositorio, desde: date, hasta: date) -> tuple[datetime, datetime]:
    return (datetime.combine(desde, time(0), tzinfo=repo.tz),
            datetime.combine(hasta + timedelta(days=1), time(0), tzinfo=repo.tz))


def armar_resumen(repo: Repositorio, config: ConfigSistema, p: Periodo, ahora: datetime, *,
                  comparar: bool = True) -> Resumen:
    """Los números de ese período (y, con ``comparar``, lo de antes para comparar y los colores)."""
    desde, hasta = _limites(repo, p.desde, p.hasta)
    nombres = _nombres(repo, config)
    activos = _turnos(repo, desde, hasta)
    por_dia: dict[date, dict[str, list[tuple[datetime, datetime]]]] = {}
    for t in activos:
        inicio, fin = t.inicio.astimezone(repo.tz), t.fin.astimezone(repo.tz)
        por_dia.setdefault(inicio.date(), {}).setdefault(nombres(t.empleada_id), []).append((inicio, fin))
    orden = _orden(config)
    dias = tuple(
        Dia(fecha, [Franja(emp, min(i for i, _ in ts).time(), _hasta(max(f for _, f in ts), fecha), len(ts))
                    for emp, ts in sorted(empleadas.items(), key=lambda x: orden(x[0]))])
        for fecha, empleadas in sorted(por_dia.items()))
    cuantos: Counter[str] = Counter()
    for d in dias:
        for f in d.franjas:
            cuantos[f.empleada] += f.turnos
    resumen = Resumen(
        periodo=p, turnos=len(activos),
        clientas=len({t.clienta_id for t in activos if t.clienta_id is not None}),
        sin_clienta=sum(1 for t in activos if t.clienta_id is None),
        nuevas=tuple(sorted((c for c in listar_clientas(repo.conexion)
                             if c.fecha_alta and p.desde <= c.fecha_alta <= p.hasta and cuenta(c.fecha_alta)),
                            key=lambda c: (c.fecha_alta, c.id or 0))),
        por_empleada=tuple(PorEmpleada(emp, n) for emp, n in sorted(cuantos.items(), key=lambda x: orden(x[0]))),
        dias=dias, invitaciones=_invitaciones(repo, desde, hasta, ahora), saludos=_saludos(repo, desde, hasta),
        generado=ahora, por_venir=sum(1 for t in activos if t.fin > ahora),
    )
    if comparar:
        resumen = replace(resumen, anterior=armar_resumen(repo, config, p.anterior(), ahora, comparar=False),
                          colores=colores_de_empleadas(repo, config), promedios=_promedios(repo, config, p, ahora))
    return resumen


def _nombres(repo: Repositorio, config: ConfigSistema):  # noqa: ANN202
    guardados = repo.nombres_de_empleadas() | {e.id: e.nombre for e in config.empleadas}
    return lambda empleada_id: guardados.get(empleada_id, SIN_EMPLEADA) if empleada_id is not None else SIN_EMPLEADA


def _orden(config: ConfigSistema):  # noqa: ANN202
    """Como en Nosotras; las que se borraron, después, y «Sin empleada» al final."""
    orden = [e.nombre for e in config.empleadas]
    return lambda nombre: (orden.index(nombre) if nombre in orden else len(orden) + (nombre == SIN_EMPLEADA), nombre)


def _turnos(repo: Repositorio, desde: datetime, hasta: datetime) -> list:
    """Los turnos activos que empiezan en [desde, hasta), sin los del domingo."""
    return [g.turno for g in repo.turnos_entre(desde, hasta)
            if desde <= g.turno.inicio < hasta and cuenta(g.turno.inicio.astimezone(repo.tz).date())]


def _hasta(fin: datetime, dia: date) -> time:
    """La hora de fin; si termina después de medianoche, 23:59 (no pasa, pero no rompe)."""
    return fin.time() if fin.date() == dia else time(23, 59)


def _promedios(repo: Repositorio, config: ConfigSistema, p: Periodo, ahora: datetime) -> Promedios | None:
    """Para la semana: cuántos turnos por semana tuvo cada una el mes anterior (el anterior al del sábado). Solo
    cuenta desde que se usa el sistema; con menos de una semana de datos no se compara."""
    if p.tipo != "semana":
        return None
    mes = mes_de(p.hasta).anterior()
    desde = max(mes.desde, config.fecha_implementacion)
    hasta = min(mes.hasta, ahora.astimezone(repo.tz).date())
    dias = (hasta - desde).days + 1
    if dias < 7:
        return None
    nombres = _nombres(repo, config)
    cuantos = Counter(nombres(t.empleada_id) for t in _turnos(repo, *_limites(repo, desde, hasta)))
    semanas = dias / 7
    return Promedios(mes, {nombre: n / semanas for nombre, n in cuantos.items()})


def colores_de_empleadas(repo: Repositorio, config: ConfigSistema) -> dict[str, str]:
    """El color de agenda de cada una (el de sus turnos), de la copia de los colores de Google que guarda el
    sistema: no hace falta internet."""
    guardados, _ = colores_guardados(repo)
    fondos = {**HEX_CLASICOS, **{c.id: c.fondo for c in guardados if c.fondo}}
    return {e.nombre: fondos[e.color_id] if _HEX.match(fondos.get(e.color_id) or "") else COLOR_SIN_DATO
            for e in config.empleadas}


def _saludos(repo: Repositorio, desde: datetime, hasta: datetime) -> int:
    filas = repo.conexion.execute("SELECT enviado FROM saludos_cumple WHERE enviado >= ? AND enviado < ?",
                                  (a_texto(desde), a_texto(hasta)))
    return sum(1 for f in filas if cuenta(de_texto(f["enviado"], repo.tz).date()))


def _invitaciones(repo: Repositorio, desde: datetime, hasta: datetime, ahora: datetime) -> Invitaciones:
    """De cada mensaje mandado, el primer turno suyo después del mensaje (sin contar domingos): si ya empezó,
    volvió."""
    tope = min(hasta, ahora)
    mensajes = repo.conexion.execute(
        "SELECT clienta_id, enviada, descuento FROM historial_invitaciones WHERE enviada < ? ORDER BY enviada",
        (a_texto(hasta),)).fetchall()
    turnos: dict[int, list[datetime]] = {}
    if mensajes:
        for f in repo.conexion.execute(
                "SELECT clienta_id, inicio FROM turnos WHERE estado = ? AND clienta_id IN "
                "(SELECT clienta_id FROM historial_invitaciones) ORDER BY inicio", (EstadoTurno.ACTIVO.value,)):
            inicio = de_texto(f["inicio"], repo.tz)
            if cuenta(inicio.date()):
                turnos.setdefault(f["clienta_id"], []).append(inicio)
    mandadas = volvieron = volvieron_total = con_turno = 0
    descuentos: dict[str, list[int]] = {}
    for m in mensajes:
        enviada = de_texto(m["enviada"], repo.tz)
        volvio = next((t for t in turnos.get(m["clienta_id"], []) if t > enviada), None)
        mandadas += desde <= enviada and cuenta(enviada.date())
        volvieron += volvio is not None and desde <= volvio < tope
        volvieron_total += volvio is not None and volvio < tope
        con_turno += volvio is not None and volvio >= tope
        anotada = descuentos.setdefault(m["descuento"] or "sin anotar", [0, 0])
        anotada[0] += 1
        anotada[1] += volvio is not None and volvio < tope
    return Invitaciones(mandadas=mandadas, volvieron=volvieron, mandadas_total=len(mensajes),
                        volvieron_total=volvieron_total, con_turno=con_turno,
                        por_descuento=tuple(PorDescuento(k, *v) for k, v in descuentos.items()))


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
def hora(t: time) -> str:
    return f"{t.hour}:{t.minute:02d}"


def decimal(numero: float) -> str:
    """«12,4» o «12» (con coma, como se escribe acá)."""
    texto = f"{numero:.1f}".replace(".", ",")
    return texto[:-2] if texto.endswith(",0") else texto


def diferencia(numero: float) -> str:
    """«+1,6», «−2» o «=»."""
    if abs(numero) < 0.05:
        return "="
    return f"+{decimal(numero)}" if numero > 0 else f"−{decimal(-numero)}"


def comparacion(ahora_: int, antes: int | None, nombre_anterior: str) -> str:
    """«5 más que la semana anterior», «2 menos que el mes anterior» o «igual que la semana anterior»."""
    if antes is None:
        return ""
    cambio = ahora_ - antes
    if cambio == 0:
        return f"igual que {nombre_anterior}"
    return f"{abs(cambio)} {'más' if cambio > 0 else 'menos'} que {nombre_anterior}"


def signo(ahora_: int, antes: int | None) -> str:
    """Para las tablas: «+3», «−2» o «=»."""
    if antes is None:
        return ""
    d = ahora_ - antes
    return "=" if d == 0 else (f"+{d}" if d > 0 else f"−{-d}")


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
    """El sábado, 45 minutos después de que termina el último turno: ya terminaron todas y la PC sigue prendida
    (si se apaga antes, sale apenas se prende). Si el último se corre o se agrega otro, espera a ese. Sin turnos ese
    sábado, a las 17."""
    desde = datetime.combine(sabado, time(0), tzinfo=repo.tz)
    turnos = [g.turno for g in repo.turnos_entre(desde, desde + timedelta(days=1)) if g.turno.inicio >= desde]
    if not turnos:
        return datetime.combine(sabado, HORA_SIN_TURNOS, tzinfo=repo.tz)
    return max(t.fin for t in turnos) + DESPUES_DEL_ULTIMO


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
        f"{_cuantos(r.turnos, 'turno', 'turnos')}{f' ({comparado})' if comparado else ''}.",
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
    pie = ("Este mail lo manda AgenditaMia cada sábado, 45 minutos después del último turno. Se apaga en Nosotras → "
           "Avanzados → Resumen." if automatico else "Lo mandaron a mano desde AgenditaMia (Nosotras → Avanzados → "
           "Resumen).")
    verbo = "va" if r.en_curso else "fue"
    return (f"Hola,\n\nAsí {verbo} {cual}:\n\n{lista}\n\nEl detalle (cada día, la franja de cada una y si el "
            f"descuento sirve) está en el PDF adjunto y en AgenditaMia → Nosotras → Avanzados → Resumen.\n\n—\n{pie}\n")


def asunto_del_mail(r: Resumen) -> str:
    """«Resumen de la semana (7/12 al 12/12)» o «Resumen del mes (diciembre 2026)»."""
    return f"Resumen {'de la semana' if r.periodo.tipo == 'semana' else 'del mes'} ({r.periodo.corto})"


def nombre_del_pdf(p: Periodo) -> str:
    """Solo letras, números, espacios y guiones: «Resumen semana 07-12 al 12-12-2026.pdf»."""
    if p.tipo == "mes":
        return f"Resumen {MESES[p.desde.month - 1]} {p.desde.year}.pdf"
    return f"Resumen semana {p.desde:%d-%m} al {p.hasta:%d-%m-%Y}.pdf"


__all__ = [
    "CLAVE_MANDADO", "Dia", "Franja", "Invitaciones", "Periodo", "PorDescuento", "PorEmpleada", "Promedios",
    "Resumen", "anotar_mandado", "armar_resumen", "asunto_del_mail", "colores_de_empleadas", "comparacion", "cuando",
    "cuenta", "cuerpo_del_mail", "decimal", "dia_corto", "diferencia", "encolar_resumen", "hora", "leer_mandado",
    "lista_de_nombres", "mandar_si_toca", "mes_de", "momento_del_resumen", "nombre_del_pdf", "periodo",
    "resumen_pendiente", "semana_de", "signo", "tendencia", "ultimo_sabado", "valor",
]
