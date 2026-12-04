"""Lo que ya pasó no se borra ni se cambia en el Calendar (RNF9).

Ni lo que había antes de empezar a usar el sistema, ni lo que va quedando en el pasado después:
la migración corta las series en el corte y la sincronización solo trabaja de ahora en adelante.
"""

from __future__ import annotations

import copy
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from turnos.base_datos import conectar
from turnos.config import cargar_config_desde_dict
from turnos.migracion import migrar, planificar
from turnos.modelos import EstadoTurno
from turnos.repositorio import Repositorio
from turnos.sincronizacion import Sincronizador

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
AHORA = datetime(2026, 12, 1, 10, 0, tzinfo=TZ)  # martes a la mañana: el día de la puesta en marcha
LARA = "4"
CONFIG = cargar_config_desde_dict({
    "zona_horaria": "America/Argentina/Buenos_Aires",
    "fecha_implementacion": "2026-12-01",
    "modo_solo_lectura": False,
    "calendario_id": "cal-prueba",
    "password_local": "x",
    "semanas_libre_adelante": 1,
    "empleadas": [{"id": 1, "nombre": "Lara", "color_id": LARA, "bloque_habitual_min": 90,
                   "horarios_por_dia": {"martes": {"inicio": "15:00", "fin": "19:30"},
                                        "miercoles": {"inicio": "15:00", "fin": "19:30"}}}],
})


def h(dia: date, hhmm: str) -> datetime:
    return datetime.combine(dia, time.fromisoformat(hhmm), tzinfo=TZ)


def _evento(servicio, titulo: str, inicio: datetime, fin: datetime, **extra: Any) -> str:
    return servicio.agregar_evento(summary=titulo, colorId=LARA, start={"dateTime": inicio.isoformat()},
                                   end={"dateTime": fin.isoformat()}, **extra)["id"]


def _serie_libre(servicio, primer_dia: date, semanas: int, ocupadas: dict[date, str]) -> list[str]:
    """LIBRE semanal de Lara como lo guarda Google, con ocurrencias ya usadas como turno."""
    servicio.agregar_evento(id="serie", summary="LIBRE", colorId=LARA, recurrence=["RRULE:FREQ=WEEKLY;BYDAY=TU"],
                            start={"dateTime": h(primer_dia, "15:00").isoformat()},
                            end={"dateTime": h(primer_dia, "16:30").isoformat()})
    ids = []
    for i in range(semanas):
        dia = primer_dia + timedelta(weeks=i)
        inicio = h(dia, "15:00")
        ids.append(servicio.agregar_evento(
            id=f"serie_{i}", summary=ocupadas.get(dia, "LIBRE"), colorId=LARA, recurringEventId="serie",
            start={"dateTime": inicio.isoformat()}, end={"dateTime": h(dia, "16:30").isoformat()},
            originalStartTime={"dateTime": inicio.isoformat()})["id"])
    return ids


def _tocados(servicio, desde: int = 0) -> set[str]:
    """Eventos que el sistema cambió o borró (desde la llamada número ``desde``)."""
    return {ll["parametros"].get("eventId") for ll in servicio.llamadas[desde:]
            if ll["metodo"] in ("events.patch", "events.delete")}


def _terminados(servicio, antes_de: datetime) -> dict[str, dict]:
    """Copia de los eventos (vigentes) que terminaron antes de ``antes_de``.

    No cuenta la definición de una serie (su regla se corta en la migración): sí cada ocurrencia.
    """
    return {e["id"]: copy.deepcopy(e) for e in servicio.eventos_activos()
            if "dateTime" in e["end"] and "recurrence" not in e
            and datetime.fromisoformat(e["end"]["dateTime"]) <= antes_de}


def test_lo_de_antes_del_sistema_queda_como_estaba(servicio_falso, cliente, tmp_path):
    # Antes de empezar: una serie LIBRE con un martes ya usado como turno, un turno suelto con el
    # nombre mal escrito y con notificaciones, y algo que no es una clienta.
    serie = _serie_libre(servicio_falso, date(2026, 11, 10), 6,
                         {date(2026, 11, 17): "Marta Gómez", date(2026, 12, 8): "Ana Ruiz"})
    sueltos = [
        _evento(servicio_falso, "rosa paz - lara", h(date(2026, 11, 25), "17:00"), h(date(2026, 11, 25), "18:00"),
                reminders={"useDefault": True}),
        _evento(servicio_falso, "señora de la calle - Lara", h(date(2026, 11, 25), "15:00"), h(date(2026, 11, 25), "16:00")),
    ]
    antes = _terminados(servicio_falso, AHORA)
    assert set(antes) == {*serie[:3], *sueltos}  # 10/11, 17/11 (Marta Gómez), 24/11 y los dos sueltos

    # Puesta en marcha: migración de los LIBRE repetidos y primeras pasadas.
    plan = planificar(cliente, CONFIG, AHORA)
    assert [o.titulo for o in plan.copias] == ["Ana Ruiz"]  # solo lo que viene se copia
    migrar(cliente, CONFIG, plan)
    repo = Repositorio(conectar(tmp_path / "turnos.db"), TZ)
    Sincronizador(repo, cliente, CONFIG).sincronizar(AHORA)
    Sincronizador(repo, cliente, CONFIG).sincronizar(AHORA + timedelta(minutes=5))

    assert not _tocados(servicio_falso) & set(antes)
    assert all(servicio_falso.eventos[i] == antes[i] for i in antes)
    # La serie no se borra: solo deja de repetirse desde el corte.
    assert servicio_falso.eventos["serie"]["status"] == "confirmed"
    assert servicio_falso.eventos["serie"]["recurrence"] == ["RRULE:FREQ=WEEKLY;BYDAY=TU;UNTIL=20261201T125959Z"]


def test_lo_que_va_quedando_en_el_pasado_tampoco_se_toca(servicio_falso, cliente, tmp_path):
    # Ya con el sistema andando: un turno para mañana, un pendiente y los LIBRE que arma la sincronización.
    turno = _evento(servicio_falso, "Bea Sosa - Lara", h(date(2026, 12, 2), "15:00"), h(date(2026, 12, 2), "16:30"))
    _evento(servicio_falso, "tengo médico - Lara", h(date(2026, 12, 2), "18:00"), h(date(2026, 12, 2), "19:00"))
    repo = Repositorio(conectar(tmp_path / "turnos.db"), TZ)
    Sincronizador(repo, cliente, CONFIG).sincronizar(AHORA)
    [registrado] = [g for g in repo.turnos_con_evento().values() if g.turno.evento_google_id == turno]

    # Pasa el tiempo: a la tarde del miércoles (el turno de Bea y el LIBRE de las 16:30 ya terminaron),
    # unos días después y la semana siguiente. En ninguna pasada se toca lo que ya terminó.
    for momento in (datetime(2026, 12, 2, 18, 30, tzinfo=TZ), datetime(2026, 12, 4, 10, 0, tzinfo=TZ),
                    datetime(2026, 12, 11, 10, 0, tzinfo=TZ)):
        viejos = _terminados(servicio_falso, momento)
        if momento.day == 2:
            assert turno in viejos and any(e["summary"] == "LIBRE" and e["start"]["dateTime"].startswith("2026-12-02T16:30")
                                           for e in viejos.values())
        llamadas = len(servicio_falso.llamadas)
        Sincronizador(repo, cliente, CONFIG).sincronizar(momento)
        assert not _tocados(servicio_falso, llamadas) & set(viejos), momento
        assert all(servicio_falso.eventos[i] == viejos[i] for i in viejos), momento
    # Y en el sistema sigue estando, para verlo en la Agenda de ese día.
    assert repo.obtener_turno(registrado.turno.id).turno.estado == EstadoTurno.ACTIVO
