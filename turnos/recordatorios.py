"""Recordatorios por WhatsApp (RF21): un mensaje por clienta para los turnos de un día.

Se marcan como mandados por clienta y día, anotando la hora de su primer turno. Si después el turno se reprograma
(o pasa a otra clienta), esa hora ya no coincide y el recordatorio vuelve a quedar pendiente, así se le avisa bien.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta

from turnos.clientas import ClientaNoEncontradaError, obtener_clienta
from turnos.empleadas import texto_hora
from turnos.modelos import MAX_MENSAJE_RECORDATORIO, Clienta
from turnos.repositorio import Repositorio, TurnoGuardado
from turnos.telefonos import ABRIR_EN_APP, generar_link_whatsapp

DIAS_LARGOS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
MARCAS = ("nombre", "dia", "hora")
GUARDAR_DIAS = 60  # lo ya mandado se guarda dos meses; después no hace falta
BUSCAR_DIAS = 14  # «el próximo día con turnos» se busca hasta dos semanas adelante
_MARCA = re.compile(r"\{([^{}]*)\}")
# Chrome y Edge en Windows no abren la app de WhatsApp con un link de más de 2048 caracteres (y las tildes, los
# emojis, los espacios y los renglones ocupan varios en el link). Se deja un margen para el nombre y el teléfono.
MAX_LINK_WHATSAPP = 2000
_EJEMPLO_MARCA = "x" * 40  # lo que se pone en cada marca para medir: un nombre, un día o un regalo bien largos


class MensajeInvalidoError(ValueError):
    """El texto del mensaje no se puede usar (vacío, muy largo o con una marca que no existe)."""


@dataclass(frozen=True)
class Recordatorio:
    """Lo que hay que mandarle a una clienta: todos sus turnos de ese día van en un solo mensaje."""

    clienta: Clienta
    fecha: date
    turnos: tuple[TurnoGuardado, ...]  # en orden de inicio
    enviado: datetime | None = None
    avisado_para: str | None = None  # la hora que se le mandó, si después su primer turno cambió

    @property
    def inicio(self) -> datetime:
        return self.turnos[0].turno.inicio

    @property
    def clave_hora(self) -> str:
        """«09:30»: cómo se anota la hora del primer turno al marcarlo."""
        return self.inicio.strftime("%H:%M")

    @property
    def hora(self) -> str:
        """«9:30»: la hora del primer turno, como va en el mensaje."""
        return texto_hora(self.inicio.time())

    @property
    def nombre(self) -> str:
        return self.clienta.nombre.strip() or self.clienta.nombre_completo


@dataclass(frozen=True)
class DiaDeRecordatorios:
    fecha: date
    recordatorios: tuple[Recordatorio, ...]
    sin_clienta: tuple[TurnoGuardado, ...]  # turnos que todavía no tienen clienta vinculada (están en Verificación)

    @property
    def enviados(self) -> int:
        return sum(1 for r in self.recordatorios if r.enviado is not None)


def _inicio_del_dia(repo: Repositorio, fecha: date) -> datetime:
    return datetime.combine(fecha, time(0), tzinfo=repo.tz)


def _turnos_del_dia(repo: Repositorio, fecha: date, dias: int = 1) -> list[TurnoGuardado]:
    desde = _inicio_del_dia(repo, fecha)
    hasta = _inicio_del_dia(repo, fecha + timedelta(days=dias))
    return [g for g in repo.turnos_entre(desde, hasta) if g.turno.inicio >= desde]


def recordatorios_del_dia(repo: Repositorio, fecha: date) -> DiaDeRecordatorios:
    """Los turnos activos de ese día, juntos por clienta, con lo que ya se mandó.

    Los turnos cancelados (borrados del Calendar o vueltos a LIBRE) y los ignorados no aparecen.
    """
    por_clienta: dict[int, list[TurnoGuardado]] = {}
    sin_clienta: list[TurnoGuardado] = []
    for g in _turnos_del_dia(repo, fecha):
        if g.turno.clienta_id is None:
            sin_clienta.append(g)
        else:
            por_clienta.setdefault(g.turno.clienta_id, []).append(g)

    marcas = {
        f["clienta_id"]: (f["primer_turno"], f["enviado"])
        for f in repo.conexion.execute(
            "SELECT clienta_id, primer_turno, enviado FROM recordatorios WHERE fecha = ?", (fecha.isoformat(),)
        )
    }
    recordatorios = []
    for clienta_id, turnos in por_clienta.items():
        try:
            clienta = obtener_clienta(repo.conexion, clienta_id)
        except ClientaNoEncontradaError:
            sin_clienta.extend(turnos)
            continue
        r = Recordatorio(clienta=clienta, fecha=fecha, turnos=tuple(turnos))
        marca = marcas.get(clienta_id)
        if marca is not None:
            primer_turno, enviado = marca
            if primer_turno == r.clave_hora:
                r = replace(r, enviado=datetime.fromisoformat(enviado))
            else:
                r = replace(r, avisado_para=texto_hora(time.fromisoformat(primer_turno)))
        recordatorios.append(r)
    recordatorios.sort(key=lambda r: (r.inicio, r.clienta.nombre_completo.casefold()))
    sin_clienta.sort(key=lambda g: g.turno.inicio)
    return DiaDeRecordatorios(fecha=fecha, recordatorios=tuple(recordatorios), sin_clienta=tuple(sin_clienta))


def proximo_dia_con_turnos(repo: Repositorio, desde: date, dias: int = BUSCAR_DIAS) -> date | None:
    """El primer día desde ``desde`` (incluido) que tiene algún turno, mirando hasta ``dias`` días."""
    turnos = _turnos_del_dia(repo, desde, dias)
    return turnos[0].turno.inicio.date() if turnos else None


# ---------------------------------------------------------------- mensaje
def _sin_tildes(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn")


def _clave_de_marca(texto: str) -> str:
    """«{Día}», «{ dia }» y «{dia}» son la misma marca."""
    return _sin_tildes(texto.strip()).casefold()


def texto_del_dia(fecha: date, hoy: date) -> str:
    """Cómo se nombra el día en el mensaje: «hoy», «mañana martes 8/12» o «el lunes 14/12»."""
    if fecha == hoy:
        return "hoy"
    dia = f"{DIAS_LARGOS[fecha.weekday()]} {fecha.day}/{fecha.month}"
    return f"mañana {dia}" if fecha == hoy + timedelta(days=1) else f"el {dia}"


def reemplazar_marcas(plantilla: str, valores: dict[str, str]) -> str:
    """Cambia cada marca ({nombre}, {dia}...) por su valor; las que no conoce quedan como están."""
    return _MARCA.sub(lambda m: valores.get(_clave_de_marca(m.group(1)), m.group(0)), plantilla)


def armar_mensaje(plantilla: str, *, nombre: str, fecha: date, hora: str, hoy: date) -> str:
    """El mensaje con {nombre}, {dia} y {hora} reemplazados."""
    return reemplazar_marcas(plantilla, {"nombre": nombre, "dia": texto_del_dia(fecha, hoy), "hora": hora})


def mensaje_para(recordatorio: Recordatorio, plantilla: str, hoy: date) -> str:
    return armar_mensaje(plantilla, nombre=recordatorio.nombre, fecha=recordatorio.fecha, hora=recordatorio.hora,
                         hoy=hoy)


def link_para(recordatorio: Recordatorio, mensaje: str, *, en: str = ABRIR_EN_APP) -> str | None:
    """El link que abre el chat con el mensaje escrito (en la app de WhatsApp o en WhatsApp Web), o None si la
    clienta no tiene teléfono cargado."""
    telefono = recordatorio.clienta.telefono
    return generar_link_whatsapp(telefono, mensaje, en=en) if telefono else None


def leer_mensaje(texto: str, marcas: tuple[str, ...] = MARCAS) -> str:
    """Revisa el mensaje escrito (el de los recordatorios, en Avanzados, o el de otra pantalla con sus ``marcas``)
    y lo devuelve prolijo (sin espacios de más al final)."""
    limpio = "\n".join(linea.rstrip() for linea in texto.replace("\r\n", "\n").strip().split("\n"))
    if not limpio:
        raise MensajeInvalidoError("Escribí el mensaje.")
    if len(limpio) > MAX_MENSAJE_RECORDATORIO:
        raise MensajeInvalidoError(
            f"Es muy largo: puede tener hasta {MAX_MENSAJE_RECORDATORIO} letras (tiene {len(limpio)})."
        )
    if len(generar_link_whatsapp("5491100000000", _MARCA.sub(_EJEMPLO_MARCA, limpio))) > MAX_LINK_WHATSAPP:
        raise MensajeInvalidoError(
            "Es muy largo para que WhatsApp lo abra desde el sistema: las tildes, los emojis y los renglones ocupan "
            "más. Acortalo un poco o sacale algunos emojis."
        )
    raras = [f"{{{m}}}" for m in dict.fromkeys(_MARCA.findall(limpio)) if _clave_de_marca(m) not in marcas]
    if raras:
        que = " ni ".join(raras) if len(raras) <= 2 else ", ".join(raras)
        validas = [f"{{{m}}}" for m in marcas]
        lista = validas[0] if len(validas) == 1 else ", ".join(validas[:-1]) + " y " + validas[-1]
        raise MensajeInvalidoError(f"No sé qué poner en {que}: se puede usar {lista}.")
    return limpio


# ---------------------------------------------------------------- mandados
def marcar_enviado(repo: Repositorio, *, clienta_id: int, fecha: date, hora: str, ahora: datetime) -> datetime:
    """Anota que a la clienta ya se le mandó el recordatorio de ese día, para el turno de las ``hora`` («09:30»).

    Si ya estaba anotado, se pisa (por ejemplo, si se le mandó de nuevo con el horario nuevo).
    """
    hora_normal = time.fromisoformat(hora).strftime("%H:%M")
    enviado = ahora.replace(microsecond=0)
    repo.conexion.execute(
        """INSERT INTO recordatorios (clienta_id, fecha, primer_turno, enviado) VALUES (?, ?, ?, ?)
           ON CONFLICT (clienta_id, fecha) DO UPDATE SET primer_turno = excluded.primer_turno,
                                                       enviado = excluded.enviado""",
        (clienta_id, fecha.isoformat(), hora_normal, enviado.isoformat()),
    )
    repo.conexion.execute(
        "DELETE FROM recordatorios WHERE fecha < ?", ((ahora.date() - timedelta(days=GUARDAR_DIAS)).isoformat(),)
    )
    repo.commit()
    return enviado


def desmarcar(repo: Repositorio, *, clienta_id: int, fecha: date) -> None:
    """Vuelve a pendiente el recordatorio de la clienta para ese día."""
    repo.conexion.execute(
        "DELETE FROM recordatorios WHERE clienta_id = ? AND fecha = ?", (clienta_id, fecha.isoformat())
    )
    repo.commit()
