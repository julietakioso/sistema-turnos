"""Motor de sincronización (Etapa 3) contra el Google Calendar falso en memoria."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from turnos.base_datos import conectar
from turnos.calendario_google import ClienteCalendar
from turnos.config import ConfigSistema, cargar_config_desde_dict
from turnos.modelos import EstadoTurno, EstadoVerificacion, MotivoVerificacion
from turnos.repositorio import Repositorio
from turnos.sincronizacion import ResultadoSync, Sincronizador


TZ = ZoneInfo("America/Argentina/Buenos_Aires")
AHORA = datetime(2026, 12, 1, 15, 30, tzinfo=TZ)  # martes
MIE = date(2026, 12, 2)
LARA, NATI = "4", "2"  # colorId clásico de cada una


def h(hhmm: str, dia: date = MIE) -> datetime:
    return datetime.combine(dia, time.fromisoformat(hhmm), tzinfo=TZ)


def crear_config(**cambios: Any) -> ConfigSistema:
    datos: dict[str, Any] = {
        "zona_horaria": "America/Argentina/Buenos_Aires",
        "fecha_implementacion": "2026-12-01",
        "modo_solo_lectura": False,
        "calendario_id": "cal-prueba",
        "hoja_sheets_id": "x",
        "credenciales_path": "credenciales/client_secret.json",
        "password_local": "x",
        "semanas_de_libre": 1,
        "empleadas": [
            {"id": 1, "nombre": "Lara", "color_id": LARA, "bloque_habitual_min": 90,
             "horarios_por_dia": {"miercoles": {"inicio": "15:00", "fin": "19:30"}}},
            {"id": 2, "nombre": "Nati", "color_id": NATI, "bloque_habitual_min": 60,
             "horarios_por_dia": {"miercoles": {"inicio": "14:00", "fin": "19:00"}}},
        ],
    }
    datos.update(cambios)
    return cargar_config_desde_dict(datos)


@dataclass
class Entorno:
    servicio: Any  # ServicioCalendarFalso de conftest.py
    cliente: ClienteCalendar
    repo: Repositorio
    config: ConfigSistema

    def sync(self, ahora: datetime = AHORA, **kw: Any) -> ResultadoSync:
        return Sincronizador(self.repo, self.cliente, self.config, **kw).sincronizar(ahora)

    def evento(self, titulo: str, ini: datetime, fin: datetime, color: str | None = None, **extra: Any) -> str:
        campos: dict[str, Any] = {"summary": titulo, "start": {"dateTime": ini.isoformat()},
                                  "end": {"dateTime": fin.isoformat()}, **extra}
        if color:
            campos["colorId"] = color
        return self.servicio.agregar_evento(**campos)["id"]

    def editar(self, evento_id: str, **campos: Any) -> None:
        evento = self.servicio.eventos[evento_id]
        evento.update(campos)
        self.servicio._sellar(evento)

    def borrar(self, evento_id: str) -> None:
        self.editar(evento_id, status="cancelled")

    def activos(self, titulo: str | None = None) -> list[tuple[str, str, str, str | None]]:
        filas = []
        for e in self.servicio.eventos_activos():
            if titulo is None or e.get("summary") == titulo:
                ini = datetime.fromisoformat(e["start"]["dateTime"]).astimezone(TZ)
                fin = datetime.fromisoformat(e["end"]["dateTime"]).astimezone(TZ)
                filas.append((e.get("summary"), f"{ini:%H:%M}", f"{fin:%H:%M}", e.get("colorId")))
        return sorted(filas, key=lambda f: (f[3] or "", f[1]))

    def id_de(self, titulo: str, desde: str) -> str:
        for e in self.servicio.eventos_activos():
            ini = datetime.fromisoformat(e["start"]["dateTime"]).astimezone(TZ)
            if e.get("summary") == titulo and f"{ini:%H:%M}" == desde:
                return e["id"]
        raise KeyError((titulo, desde))

    def turnos(self, estados=(EstadoTurno.ACTIVO,)):
        return self.repo.turnos_entre(h("00:00"), h("00:00", MIE + timedelta(days=1)), estados=estados)

    def pendientes(self, motivo: MotivoVerificacion | None = None):
        return self.repo.verificaciones(motivo=motivo)


@pytest.fixture
def entorno(tmp_path, servicio_falso) -> Entorno:
    servicio = servicio_falso
    config = crear_config()
    cliente = ClienteCalendar(servicio, "cal-prueba", TZ, solo_lectura=False)
    conexion = conectar(tmp_path / "turnos.db")
    yield Entorno(servicio, cliente, Repositorio(conexion, TZ), config)
    conexion.close()


LIBRES_MIERCOLES = [
    ("LIBRE", "14:00", "15:00", NATI), ("LIBRE", "15:00", "16:00", NATI), ("LIBRE", "16:00", "17:00", NATI),
    ("LIBRE", "17:00", "18:00", NATI), ("LIBRE", "18:00", "19:00", NATI),
    ("LIBRE", "15:00", "16:30", LARA), ("LIBRE", "16:30", "18:00", LARA), ("LIBRE", "18:00", "19:30", LARA),
]


def test_primera_pasada_crea_los_libre_y_la_segunda_no_hace_nada(entorno):
    r = entorno.sync()
    assert r.libres_creados == 8 and entorno.activos("LIBRE") == LIBRES_MIERCOLES
    assert len(entorno.repo.libres_con_evento()) == 8
    inserciones = len(entorno.servicio.llamadas_de("insert"))
    otra = entorno.sync(AHORA + timedelta(seconds=15))
    assert otra.escrituras == 0 and len(entorno.servicio.llamadas_de("insert")) == inserciones


def test_no_crea_libre_que_arranquen_despues_del_ultimo_turno(entorno):
    entorno.config = crear_config(empleadas=[
        {"id": 2, "nombre": "Nati", "color_id": NATI, "bloque_habitual_min": 60,
         "horarios_por_dia": {"miercoles": {"inicio": "16:00", "fin": "21:00"}}},
    ])
    entorno.sync()
    # De 16 a 21 entrarían 5 LIBRE, pero de las 18:30 en adelante sería sobreturno.
    assert [f[1] for f in entorno.activos("LIBRE")] == ["16:00", "17:00", "18:00"]


# --- Notificaciones -----------------------------------------------------------------------

CON_AVISOS = {"useDefault": True}  # las del calendario: mail y celular 30 min antes


def test_lo_que_crea_el_sistema_va_sin_notificaciones(entorno):
    entorno.sync()
    libres = [e for e in entorno.servicio.eventos_activos() if e["summary"] == "LIBRE"]
    assert libres and all(e["reminders"] == {"useDefault": False, "overrides": []} for e in libres)


def test_saca_las_notificaciones_de_libre_y_turnos_del_sistema(entorno):
    libre = entorno.evento("LIBRE", h("15:00"), h("16:30"), LARA, reminders=CON_AVISOS)
    del_sistema = entorno.evento("Ana Ruiz - Lara", h("16:30"), h("18:00"), LARA, reminders=CON_AVISOS,
                                 extendedProperties={"private": {"origen": "sistema"}})
    a_mano = entorno.evento("Bea Sosa - Nati", h("15:00"), h("16:00"), NATI,
                            reminders={"useDefault": False, "overrides": [{"method": "popup", "minutes": 10}]})
    simulado = entorno.sync(simular=True)
    assert len(simulado.sin_escribir["Quitar notificaciones"]) == 2
    assert entorno.servicio.eventos[libre]["reminders"] == CON_AVISOS
    r = entorno.sync()
    assert r.avisos_quitados == 2
    for evento in (libre, del_sistema):
        assert entorno.servicio.eventos[evento]["reminders"] == {"useDefault": False, "overrides": []}
    assert entorno.servicio.eventos[a_mano]["reminders"]["overrides"]  # los que cargan a mano no se tocan
    assert entorno.sync(AHORA + timedelta(seconds=15)).avisos_quitados == 0


def test_simular_no_escribe_en_el_calendar_ni_en_la_base(entorno):
    entorno.evento("Ana Ruiz - Lara", h("16:30"), h("18:00"), LARA)
    r = entorno.sync(simular=True)
    assert len(r.sin_escribir["Crear LIBRE"]) == 7 and r.turnos_nuevos == 1
    assert entorno.servicio.llamadas_de("insert") == []
    assert entorno.repo.turnos_con_evento() == {} and entorno.repo.libres_con_evento() == {}


def test_libre_ocupado_desde_el_celular_queda_como_turno_y_se_normaliza(entorno):
    entorno.sync()
    libre = entorno.id_de("LIBRE", "16:30")
    entorno.editar(libre, summary="ana ruiz")  # la empleada escribe solo el nombre, con el color de Lara
    entorno.editar(libre, colorId=LARA)
    r = entorno.sync(AHORA + timedelta(seconds=15))
    assert (r.libres_ocupados, r.turnos_nuevos, r.libres_creados, r.libres_borrados) == (1, 1, 0, 0)
    [t] = entorno.turnos()
    assert (t.turno.evento_google_id, t.turno.empleada_id, t.turno.inicio) == (libre, 1, h("16:30"))
    assert libre not in entorno.repo.libres_con_evento()
    # RF15: completa el formato estándar sin cambiar el nombre ni el horario
    assert entorno.servicio.eventos[libre]["summary"] == "ana ruiz - Lara" and r.titulos_normalizados == 1
    assert [v.motivo for v in entorno.pendientes()] == [MotivoVerificacion.NOMBRE_DESCONOCIDO]
    assert entorno.sync(AHORA + timedelta(seconds=30)).escrituras == 0


def test_turno_nuevo_encima_de_los_libre_los_corre(entorno):
    entorno.sync()
    entorno.evento("Carla Méndez - Nati", h("14:30"), h("15:30"), NATI)
    r = entorno.sync(AHORA + timedelta(seconds=15))
    assert r.turnos_nuevos == 1
    nati = [f for f in entorno.activos("LIBRE") if f[3] == NATI]
    assert nati == [("LIBRE", "15:30", "16:30", NATI), ("LIBRE", "16:30", "17:30", NATI),
                    ("LIBRE", "17:30", "18:30", NATI)]


def test_cancelacion_por_borrado_vuelve_a_crear_el_libre(entorno):
    entorno.sync()
    libre = entorno.id_de("LIBRE", "16:30")
    entorno.editar(libre, summary="Ana Ruiz - Lara")
    entorno.sync(AHORA + timedelta(seconds=15))
    entorno.borrar(libre)
    r = entorno.sync(AHORA + timedelta(seconds=30))
    assert r.turnos_cancelados == 1 and r.libres_creados == 1
    [t] = entorno.turnos(estados=list(EstadoTurno))
    assert t.turno.estado == EstadoTurno.CANCELADO and t.turno.evento_google_id is None
    assert ("LIBRE", "16:30", "18:00", LARA) in entorno.activos("LIBRE")
    assert entorno.pendientes() == []  # lo pendiente del turno se cerró solo


def test_cancelacion_por_volver_a_turno_libre_conserva_el_evento_y_lo_corrige(entorno):
    entorno.sync()
    libre = entorno.id_de("LIBRE", "16:30")
    entorno.editar(libre, summary="Ana Ruiz - Lara")
    entorno.sync(AHORA + timedelta(seconds=15))
    entorno.editar(libre, summary="Turno libre")
    r = entorno.sync(AHORA + timedelta(seconds=30))
    assert r.turnos_cancelados == 1 and r.libres_creados == 0 and r.libres_corregidos == 1
    assert entorno.servicio.eventos[libre]["summary"] == "LIBRE"  # mismo evento, normalizado
    assert libre in entorno.repo.libres_con_evento()


def test_turno_que_pasa_a_otra_empleada_recalcula_a_las_dos(entorno):
    entorno.sync()
    libre = entorno.id_de("LIBRE", "16:30")
    entorno.editar(libre, summary="Ana Ruiz - Lara")
    entorno.sync(AHORA + timedelta(seconds=15))
    entorno.editar(libre, summary="Ana Ruiz - Nati", colorId=NATI, start={"dateTime": h("17:00").isoformat()},
                   end={"dateTime": h("18:00").isoformat()})
    r = entorno.sync(AHORA + timedelta(seconds=30))
    assert r.turnos_modificados == 1
    [t] = entorno.turnos()
    assert (t.turno.empleada_id, t.turno.inicio) == (2, h("17:00"))
    assert ("LIBRE", "16:30", "18:00", LARA) in entorno.activos("LIBRE")
    assert ("LIBRE", "17:00", "18:00", NATI) not in entorno.activos("LIBRE")


def test_bloqueo_por_convencion_no_borra_turnos_y_avisa(entorno):
    entorno.sync()
    libre = entorno.id_de("LIBRE", "16:30")
    entorno.editar(libre, summary="Ana Ruiz - Lara")
    entorno.sync(AHORA + timedelta(seconds=15))
    bloqueo = entorno.evento("NO DISPONIBLE - Lara", h("16:30"), h("19:30"))
    r = entorno.sync(AHORA + timedelta(seconds=30))
    assert r.bloqueos_nuevos == 1 and r.libres_borrados == 1  # el LIBRE de 18:00 queda bajo el bloqueo
    assert [t.turno.estado for t in entorno.turnos()] == [EstadoTurno.ACTIVO]
    [v] = entorno.pendientes(MotivoVerificacion.CONFLICTO_BLOQUEO)
    assert "bloqueo «NO DISPONIBLE - Lara»" in r.para_verificar[0]
    assert entorno.sync(AHORA + timedelta(seconds=45)).verificaciones_nuevas == 0

    entorno.borrar(bloqueo)
    r = entorno.sync(AHORA + timedelta(seconds=60))
    assert r.libres_creados == 1 and ("LIBRE", "18:00", "19:30", LARA) in entorno.activos("LIBRE")
    assert entorno.pendientes(MotivoVerificacion.CONFLICTO_BLOQUEO) == []  # se resolvió solo


def test_bloqueo_de_dia_completo_de_todo_el_local(entorno):
    entorno.sync()
    entorno.servicio.agregar_evento(summary="FERIADO", start={"date": "2026-12-02"}, end={"date": "2026-12-03"})
    r = entorno.sync(AHORA + timedelta(seconds=15))
    assert r.bloqueos_nuevos == 1 and r.libres_borrados == 8 and entorno.activos("LIBRE") == []


def test_turnos_superpuestos_cargados_a_mano_un_solo_pendiente(entorno):
    a = entorno.evento("Ana Ruiz - Lara", h("16:00"), h("17:30"), LARA)
    entorno.evento("Carla Méndez - Lara", h("17:00"), h("18:00"), LARA)
    entorno.evento("Ana Ruiz - Nati", h("17:00"), h("18:00"), NATI)  # misma clienta con otra empleada
    r = entorno.sync()
    [v] = entorno.pendientes(MotivoVerificacion.TURNOS_SUPERPUESTOS)
    assert len(v.turno_ids) == 3 and r.para_verificar[-1].startswith("Turnos superpuestos")
    assert entorno.sync(AHORA + timedelta(seconds=15)).verificaciones_nuevas == 0

    entorno.repo.cambiar_estado_verificacion(v.id, EstadoVerificacion.RESUELTA)  # 'Dejar así'
    entorno.repo.commit()
    assert entorno.sync(AHORA + timedelta(seconds=30)).verificaciones_nuevas == 0
    entorno.editar(a, start={"dateTime": h("16:15").isoformat()})  # cambió el horario: vuelve a aparecer
    entorno.sync(AHORA + timedelta(seconds=45))
    assert len(entorno.pendientes(MotivoVerificacion.TURNOS_SUPERPUESTOS)) == 1


def test_turnos_que_dejan_de_pisarse_cierran_el_pendiente(entorno):
    entorno.evento("Ana Ruiz - Lara", h("16:00"), h("17:30"), LARA)
    b = entorno.evento("Carla Méndez - Lara", h("17:00"), h("18:00"), LARA)
    entorno.sync()
    entorno.editar(b, start={"dateTime": h("17:30").isoformat()}, end={"dateTime": h("18:30").isoformat()})
    entorno.sync(AHORA + timedelta(seconds=15))
    assert entorno.pendientes(MotivoVerificacion.TURNOS_SUPERPUESTOS) == []


def test_no_toca_eventos_que_ya_empezaron(entorno):
    entorno.evento("ana ruiz", h("15:00", date(2026, 12, 1)), h("16:30", date(2026, 12, 1)), LARA)
    r = entorno.sync()
    assert r.turnos_nuevos == 1 and r.titulos_normalizados == 0
    assert entorno.servicio.llamadas_de("patch") == []


def test_solo_lectura_registra_los_turnos_pero_no_escribe(entorno):
    entorno.config = crear_config(modo_solo_lectura=True)
    entorno.evento("ana ruiz", h("16:30"), h("18:00"), LARA)
    r = entorno.sync()
    assert r.turnos_nuevos == 1 and len(entorno.repo.turnos_con_evento()) == 1
    assert set(r.sin_escribir) == {"Crear LIBRE", "Normalizar título y color"}
    assert entorno.servicio.llamadas_de("insert") == [] and entorno.servicio.llamadas_de("patch") == []


def test_series_libre_sin_migrar_no_se_tocan(entorno):
    for desde, hasta in (("15:00", "16:30"), ("18:00", "19:30")):
        entorno.evento("LIBRE", h(desde), h(hasta), LARA, recurringEventId="serie1")
    entorno.evento("Ana Ruiz", h("16:30"), h("18:00"), LARA, recurringEventId="serie1")  # ocurrencia sobreescrita
    r = entorno.sync()
    assert r.turnos_nuevos == 1 and r.libres_creados == 0 and "sin migrar" in r.avisos[0]
    assert entorno.servicio.llamadas_de("insert") == [] and entorno.servicio.llamadas_de("delete") == []


def test_el_aviso_de_series_dice_cuales_y_por_que(entorno):
    entorno.evento("Turno libre", h("15:00"), h("16:30"), LARA, recurringEventId="serie1")
    entorno.evento("Turno libre", h("18:00"), h("19:30"), None, recurringEventId="serie2")  # sin color
    series, sin_color = entorno.sync().avisos
    assert "sin migrar: «Turno libre» los miércoles a las 15:00." in series
    assert series.endswith("py -m turnos.cli_google migrar-libres (antes de cambiar nada muestra qué va a hacer).")
    assert sin_color.startswith("Hay un LIBRE sin el color de ninguna empleada: «Turno libre» del mié 2/12 de 18:00 "
                                "a 19:30.")


def test_un_libre_sin_color_que_quedo_solo_no_frena_los_demas(entorno):
    # Un «Turno libre» sin color que quedó de una serie: no se sabe de quién es, así que no se toca,
    # pero tampoco frena los LIBRE del sistema. El aviso dice cuál es y qué hacer.
    suelto = entorno.evento("Turno libre", h("11:00"), h("12:00"), None, recurringEventId="serie9")
    r = entorno.sync()
    [aviso] = r.avisos
    assert aviso == ("Hay un LIBRE sin el color de ninguna empleada: «Turno libre» del mié 2/12 de 11:00 a 12:00. "
                     "El sistema no lo toca, así que puede quedar encimado con los LIBRE del sistema. Si es de una "
                     "empleada, ponele su color en el Calendar (si se repite, a todos los eventos); si no hace falta, "
                     "borralo.")
    assert r.libres_creados > 0 and entorno.servicio.eventos[suelto]["status"] == "confirmed"
    assert suelto not in [c["parametros"].get("eventId") for c in entorno.servicio.llamadas
                          if c["metodo"] in ("events.patch", "events.delete")]


def test_varios_libre_sin_color_y_una_serie_que_se_repite(entorno):
    # Con dos semanas a la vista, la serie sin color se nombra por el día que se repite.
    from dataclasses import replace
    entorno.config = replace(entorno.config, semanas_libre_adelante=2)
    for semana in range(3):
        dia = MIE + timedelta(weeks=semana)
        entorno.evento("LIBRE", h("10:00", dia), h("11:00", dia), None, recurringEventId="serieX")
    entorno.evento("LIBRE", h("12:00"), h("13:00"))  # suelto
    [aviso] = entorno.sync().avisos
    assert aviso.startswith("Hay 2 LIBRE sin el color de ninguna empleada: «LIBRE» los miércoles a las 10:00 y "
                            "«LIBRE» del mié 2/12 de 12:00 a 13:00. El sistema no los toca")


def test_la_repeticion_que_ya_empezo_no_frena_los_libre(entorno):
    # Después de migrar queda la repetición de hoy que ya había empezado (lo que pasó no se borra):
    # no cuenta como serie sin migrar, no hay aviso y el sistema sigue armando los LIBRE.
    entorno.evento("Turno libre", AHORA - timedelta(minutes=30), AHORA + timedelta(hours=1), LARA,
                   recurringEventId="serie1")
    r = entorno.sync()
    assert r.avisos == [] and r.libres_creados > 0


# --- «Turno libre» puesto a mano fuera de horario («ese día voy a estar») ---------------------
JUE = MIE + timedelta(days=1)  # Lara y Nati no trabajan los jueves


def _jueves(entorno) -> list[tuple[str, str, str]]:
    return sorted((e["summary"], e["start"]["dateTime"][11:16], e["end"]["dateTime"][11:16])
                  for e in entorno.servicio.eventos_activos() if e["start"]["dateTime"].startswith("2026-12-03"))


def _cambios_de(entorno, evento_id: str, desde: int = 0) -> list[str]:
    return [c["metodo"] for c in entorno.servicio.llamadas[desde:]
            if c["metodo"] in ("events.patch", "events.delete") and c["parametros"].get("eventId") == evento_id]


def test_libre_fuera_de_horario_se_respeta_y_va_a_verificacion(entorno):
    extra = entorno.evento("Turno libre", h("10:00", JUE), h("13:00", JUE), LARA)
    r = entorno.sync()
    assert _jueves(entorno) == [("Turno libre", "10:00", "13:00")] and _cambios_de(entorno, extra) == []
    assert extra in entorno.repo.libres_con_evento()
    [v] = entorno.pendientes(MotivoVerificacion.LIBRE_FUERA_DE_HORARIO)
    assert v.firma == f"libre_extra|{extra}" and v.titulo_original == "Turno libre"
    assert "LIBRE fuera de su horario: Turno libre (jue 3/12 10:00–13:00) (Lara)" in r.para_verificar
    otra = entorno.sync(AHORA + timedelta(seconds=15))
    assert otra.verificaciones_nuevas == 0 and otra.escrituras == 0
    assert len(entorno.pendientes(MotivoVerificacion.LIBRE_FUERA_DE_HORARIO)) == 1


def test_libre_en_parte_dentro_del_horario_queda_solo_lo_de_afuera(entorno):
    # Nati entra a las 14:00: el «Turno libre» de 12:00 a 15:00 avisa que viene antes. Lo de adentro de su
    # horario (14 a 15) lo dan los LIBRE de siempre, para que no estorbe: el suyo queda de 12 a 14.
    extra = entorno.evento("Turno libre", h("12:00"), h("15:00"), NATI)
    entorno.sync()
    nati = [(titulo, ini, fin) for titulo, ini, fin, color in entorno.activos() if color == NATI]
    assert nati[:3] == [("Turno libre", "12:00", "14:00"), ("LIBRE", "14:00", "15:00"), ("LIBRE", "15:00", "16:00")]
    assert [v.firma for v in entorno.pendientes(MotivoVerificacion.LIBRE_FUERA_DE_HORARIO)] == [f"libre_extra|{extra}"]
    assert entorno.sync(AHORA + timedelta(seconds=15)).escrituras == 0  # queda quieto


def test_libre_puesto_a_mano_dentro_del_horario_se_borra(entorno):
    # Dentro de su horario no agrega nada y estorba a los LIBRE de verdad: se borra (sin preguntar).
    suelto = entorno.evento("Turno libre", h("16:15"), h("17:15"), NATI)
    entorno.sync()
    assert entorno.servicio.eventos[suelto]["status"] == "cancelled"
    assert entorno.pendientes(MotivoVerificacion.LIBRE_FUERA_DE_HORARIO) == []
    nati = [(ini, fin) for titulo, ini, fin, color in entorno.activos() if color == NATI]
    assert nati == [("14:00", "15:00"), ("15:00", "16:00"), ("16:00", "17:00"), ("17:00", "18:00"), ("18:00", "19:00")]


def test_un_turno_dentro_del_libre_fuera_de_horario_deja_el_resto(entorno):
    entorno.evento("Turno libre", h("10:00", JUE), h("13:00", JUE), LARA)
    entorno.sync()
    entorno.evento("Ana Ruiz - Lara", h("11:00", JUE), h("11:30", JUE), LARA)  # lo ocupan en el medio
    entorno.sync(AHORA + timedelta(seconds=15))
    assert _jueves(entorno) == [("Ana Ruiz - Lara", "11:00", "11:30"), ("LIBRE", "11:30", "13:00"),
                                ("Turno libre", "10:00", "11:00")]
    # El pedazo que armó el sistema no se pregunta: sigue habiendo un solo pendiente, el del original.
    assert len(entorno.pendientes(MotivoVerificacion.LIBRE_FUERA_DE_HORARIO)) == 1
    assert entorno.sync(AHORA + timedelta(seconds=30)).escrituras == 0  # queda quieto


def test_si_ocupan_el_libre_fuera_de_horario_el_pendiente_se_cierra(entorno):
    extra = entorno.evento("Turno libre", h("10:00", JUE), h("11:30", JUE), LARA)
    entorno.sync()
    entorno.editar(extra, summary="Ana Ruiz - Lara")  # lo ocupan desde el celular
    entorno.sync(AHORA + timedelta(seconds=15))
    assert entorno.pendientes(MotivoVerificacion.LIBRE_FUERA_DE_HORARIO) == []
    assert [t.titulo for t in entorno.repo.turnos_entre(h("00:00", JUE), h("23:59", JUE))] == ["Ana Ruiz - Lara"]


def test_evento_movido_fuera_de_la_ventana_no_se_cancela(entorno):
    turno = entorno.evento("Ana Ruiz - Lara", h("16:30"), h("18:00"), LARA)
    entorno.sync()
    lejos = MIE + timedelta(weeks=3)
    entorno.editar(turno, start={"dateTime": h("16:30", lejos).isoformat()},
                   end={"dateTime": h("18:00", lejos).isoformat()})
    r = entorno.sync(AHORA + timedelta(seconds=15))
    assert r.turnos_cancelados == 0 and r.turnos_modificados == 1
    assert entorno.repo.turnos_con_evento()[turno].turno.inicio == h("16:30", lejos)


def test_no_borra_un_libre_que_alguien_ocupo_en_el_medio(entorno, monkeypatch):
    entorno.sync()
    libre = entorno.id_de("LIBRE", "18:00")
    entorno.evento("Ana Ruiz - Lara", h("17:30"), h("19:00"), LARA)  # obliga a mover los LIBRE de Lara
    original = entorno.cliente.obtener_evento

    def ocupado_justo_ahora(evento_id):
        if evento_id == libre:  # una empleada lo ocupa entre la lectura y el borrado
            entorno.editar(libre, summary="Carla Méndez - Lara")
        return original(evento_id)

    monkeypatch.setattr(entorno.cliente, "obtener_evento", ocupado_justo_ahora)
    entorno.sync(AHORA + timedelta(seconds=15))
    assert entorno.servicio.eventos[libre]["status"] == "confirmed"
    assert entorno.servicio.eventos[libre]["summary"] == "Carla Méndez - Lara"
    monkeypatch.undo()
    r = entorno.sync(AHORA + timedelta(seconds=30))
    assert r.libres_ocupados == 1  # la pasada siguiente lo toma como turno


def test_limite_de_escrituras_por_pasada(entorno):
    r = entorno.sync(max_escrituras=3)
    assert r.libres_creados == 3 and r.quedan_escrituras
    r = entorno.sync(AHORA + timedelta(seconds=15), max_escrituras=10)
    assert r.libres_creados == 5 and not r.quedan_escrituras


def test_eventos_de_todo_el_dia_que_no_son_bloqueos_no_son_turnos(entorno):
    entorno.servicio.agregar_evento(summary="Cumple de mamá", start={"date": "2026-12-02"}, end={"date": "2026-12-03"})
    r = entorno.sync()
    assert r.turnos_nuevos == 0 and r.libres_creados == 8


def test_libre_sin_color_de_ninguna_empleada_se_ignora(entorno):
    ajeno = entorno.evento("LIBRE", h("10:00"), h("11:00"))
    r = entorno.sync()
    assert "sin el color de ninguna empleada" in r.avisos[0] and ajeno not in entorno.repo.libres_con_evento()
    assert ("LIBRE", "10:00", "11:00", None) in entorno.activos("LIBRE")  # no lo borra


def test_al_corregir_el_titulo_se_cierra_el_pendiente_que_ya_no_aplica(entorno):
    turno = entorno.evento("Ana Ruiz", h("16:30"), h("18:00"))  # sin color ni empleada
    entorno.sync()
    assert [v.motivo for v in entorno.pendientes()] == [MotivoVerificacion.SIN_COLOR,
                                                        MotivoVerificacion.NOMBRE_DESCONOCIDO]
    entorno.editar(turno, summary="Ana Ruiz - Lara", colorId=LARA)
    entorno.sync(AHORA + timedelta(seconds=15))
    assert [v.motivo for v in entorno.pendientes()] == [MotivoVerificacion.NOMBRE_DESCONOCIDO]


# ------------------------------------------------------------------ empleadas que cambian en Nosotras
def _empleadas(lara_color: str = LARA, lara_anteriores: tuple[str, ...] = (), con_nati: bool = True) -> list[dict[str, Any]]:
    empleadas: list[dict[str, Any]] = [
        {"id": 1, "nombre": "Lara", "color_id": lara_color, "bloque_habitual_min": 90,
         "horarios_por_dia": {"miercoles": {"inicio": "15:00", "fin": "19:30"}},
         "colores_anteriores": list(lara_anteriores)},
    ]
    if con_nati:
        empleadas.append({"id": 2, "nombre": "Nati", "color_id": NATI, "bloque_habitual_min": 60,
                          "horarios_por_dia": {"miercoles": {"inicio": "14:00", "fin": "19:00"}}})
    return empleadas


def test_empleada_borrada_sus_libre_se_van_y_sus_turnos_quedan_para_verificar(entorno):
    entorno.sync()
    turno = entorno.evento("Ana Ruiz - Nati", h("14:00"), h("15:00"), NATI)
    entorno.sync(AHORA + timedelta(seconds=15))
    entorno.config = crear_config(empleadas=_empleadas(con_nati=False))
    r = entorno.sync(AHORA + timedelta(seconds=30))
    # Sus LIBRE se borran; el turno no se toca.
    assert [f for f in entorno.activos() if f[3] == NATI] == [("Ana Ruiz - Nati", "14:00", "15:00", NATI)]
    assert r.libres_borrados == 4
    [pendiente] = entorno.pendientes(MotivoVerificacion.EMPLEADA_DE_BAJA)
    assert list(pendiente.turno_ids) == [entorno.turnos()[0].turno.id]
    assert any(texto.startswith("Empleada dada de baja: ") for texto in r.para_verificar)
    assert entorno.sync(AHORA + timedelta(seconds=45)).verificaciones_nuevas == 0  # no se repite
    # Cuando el turno pasa a Lara, el pendiente se cierra solo.
    entorno.editar(turno, summary="Ana Ruiz - Lara", colorId=LARA)
    entorno.sync(AHORA + timedelta(seconds=60))
    assert entorno.pendientes(MotivoVerificacion.EMPLEADA_DE_BAJA) == []
    assert [t.turno.empleada_id for t in entorno.turnos()] == [1]


def test_cambio_de_color_pasa_sus_turnos_y_sus_libre_al_color_nuevo(entorno):
    entorno.sync()
    turno = entorno.evento("Ana Ruiz - Lara", h("15:00"), h("16:30"), LARA)
    entorno.sync(AHORA + timedelta(seconds=15))
    entorno.config = crear_config(empleadas=_empleadas(lara_color="9", lara_anteriores=(LARA,)))
    entorno.sync(AHORA + timedelta(seconds=30))
    assert entorno.servicio.eventos[turno]["colorId"] == "9"
    assert [t.turno.empleada_id for t in entorno.turnos()] == [1]
    assert {f[3] for f in entorno.activos("LIBRE") if f[1] >= "16:30" and f[3] != NATI} == {"9"}
    # Solo queda el aviso de siempre por la clienta que no está en la lista: nada por el cambio de color.
    assert [v.motivo for v in entorno.pendientes()] == [MotivoVerificacion.NOMBRE_DESCONOCIDO]


def test_con_empleadas_de_ejemplo_no_toca_libre_ni_titulos(entorno):
    empleadas = _empleadas()
    empleadas[1]["nombre"] = "EmpleadaDos"
    entorno.config = crear_config(empleadas=empleadas)
    turno = entorno.evento("Julieta Martínez - Juli", h("14:00"), h("15:00"), NATI)
    r = entorno.sync()
    assert entorno.activos("LIBRE") == [] and r.escrituras == 0
    assert entorno.servicio.eventos[turno]["summary"] == "Julieta Martínez - Juli"
    assert any("nombres de ejemplo (EmpleadaDos)" in aviso for aviso in r.avisos)
    assert len(entorno.turnos()) == 1  # igual registra los turnos


def test_titulos_con_el_nombre_de_antes_pasan_al_nombre_nuevo(entorno):
    # Lo que quedó en el Calendar de una sincronización con los nombres de ejemplo.
    doble = entorno.evento("Julieta Martínez - Juli - EmpleadaDos", h("14:00"), h("15:00"), NATI)
    solo = entorno.evento("Jorgelina Kioso - EmpleadaUno", h("15:00"), h("16:30"), LARA)
    empleadas = _empleadas()
    empleadas[0].update(nombre="Caro", nombres_anteriores=["EmpleadaUno"])
    empleadas[1].update(nombre="Juli", nombres_anteriores=["EmpleadaDos"])
    entorno.config = crear_config(empleadas=empleadas)
    r = entorno.sync()
    assert entorno.servicio.eventos[doble]["summary"] == "Julieta Martínez - Juli"
    assert entorno.servicio.eventos[solo]["summary"] == "Jorgelina Kioso - Caro"
    assert r.titulos_normalizados == 2
    assert sorted(t.turno.empleada_id for t in entorno.turnos()) == [1, 2]
    assert entorno.sync(AHORA + timedelta(seconds=15)).escrituras == 0



def test_color_clasico_que_google_guarda_como_etiqueta_no_se_corrige_en_cada_pasada(entorno):
    # En un calendario con etiquetas, Google guarda el colorId "4" de Lara como la etiqueta del mismo color.
    entorno.servicio.clasicos_a_etiqueta = {LARA: "etiqueta-flamenco"}
    primera = entorno.sync()
    assert primera.libres_creados == 8
    assert {f[3] for f in entorno.activos("LIBRE") if f[3] != NATI} == {None}  # Lara: etiqueta, sin colorId
    for segundos in (15, 30):
        r = entorno.sync(AHORA + timedelta(seconds=segundos))
        assert (r.escrituras, r.libres_corregidos, r.quedan_escrituras) == (0, 0, False)
    # Un turno cargado a mano con esa etiqueta es de Lara y no se "corrige" el color.
    turno = entorno.evento("Ana Ruiz - Lara", h("15:00"), h("16:30"), eventLabelId="etiqueta-flamenco")
    r = entorno.sync(AHORA + timedelta(seconds=45))
    [t] = [g for g in entorno.turnos() if g.turno.evento_google_id == turno]
    assert t.turno.empleada_id == 1 and r.titulos_normalizados == 0
    assert entorno.sync(AHORA + timedelta(seconds=60)).escrituras == 0



def test_clienta_cargada_despues_vincula_el_turno_y_cierra_el_pendiente(entorno):
    from turnos.clientas import guardar_clienta
    compuesto = entorno.evento("Juan Cruz neira", h("15:00"), h("16:30"), LARA)
    simple = entorno.evento("Jorgelina Kioso", h("14:00"), h("15:00"), NATI)
    entorno.sync()
    # Tres palabras: no se sabe dónde termina el nombre, así que no se toca el título.
    assert entorno.servicio.eventos[compuesto]["summary"] == "Juan Cruz neira"
    assert entorno.servicio.eventos[simple]["summary"] == "Jorgelina Kioso - Nati"
    assert sorted(v.motivo.value for v in entorno.pendientes()) == ["nombre_compuesto", "nombre_desconocido"]

    juan = guardar_clienta(entorno.repo.conexion, nombre="Juan Cruz", apellido="Neira", telefono=None)
    jorgelina = guardar_clienta(entorno.repo.conexion, nombre="Jorgelina", apellido="Kioso", telefono=None)
    r = entorno.sync(AHORA + timedelta(seconds=15))
    assert entorno.servicio.eventos[compuesto]["summary"] == "Juan Cruz Neira - Lara"
    por_evento = {g.turno.evento_google_id: g.turno.clienta_id for g in entorno.turnos()}
    assert por_evento == {compuesto: juan.id, simple: jorgelina.id}
    assert entorno.pendientes() == [] and r.clientas_vinculadas == 2
    assert any(a.startswith("Turno vinculado a Juan Cruz Neira") for a in r.acciones)
    siguiente = entorno.sync(AHORA + timedelta(seconds=30))
    assert (siguiente.escrituras, siguiente.clientas_vinculadas, siguiente.verificaciones_nuevas) == (0, 0, 0)


def test_lo_que_se_dejo_como_estaba_no_vuelve_a_verificacion(entorno):
    entorno.evento("Pepa Pig", h("14:00"), h("15:00"), NATI)
    entorno.sync()
    [pendiente] = entorno.pendientes()
    entorno.repo.cambiar_estado_verificacion(pendiente.id, EstadoVerificacion.RESUELTA)  # "Dejar así"
    entorno.repo.commit()
    assert entorno.sync(AHORA + timedelta(seconds=15)).verificaciones_nuevas == 0
    assert entorno.pendientes() == []


# --- Cancelan sobre la hora: el turno ya empezó y su rato vuelve a quedar libre ---------------------------------


def _turno_de_las_1630(entorno) -> str:
    entorno.sync()
    libre = entorno.id_de("LIBRE", "16:30")
    entorno.editar(libre, summary="Ana Ruiz - Lara")
    entorno.sync(AHORA + timedelta(seconds=15))
    return libre


def test_si_borran_a_mano_un_turno_que_ya_empezo_su_rato_vuelve_a_quedar_libre(entorno):
    turno = _turno_de_las_1630(entorno)
    entorno.borrar(turno)
    r = entorno.sync(h("16:40"))
    assert r.turnos_cancelados == 1 and r.libres_creados == 1
    assert ("LIBRE", "16:30", "18:00", LARA) in entorno.activos("LIBRE")
    r = entorno.sync(h("16:40") + timedelta(seconds=30))
    assert r.libres_creados == 0 and len(entorno.activos("LIBRE")) == len(set(entorno.activos("LIBRE")))


def test_si_queda_poco_del_turno_no_se_crea_libre(entorno):
    turno = _turno_de_las_1630(entorno)
    entorno.borrar(turno)
    r = entorno.sync(h("17:50"))
    assert r.turnos_cancelados == 1 and r.libres_creados == 0
    assert ("LIBRE", "16:30", "18:00", LARA) not in entorno.activos("LIBRE")


def test_el_sistema_nunca_borra_turnos_que_ya_pasaron(entorno):
    turno = _turno_de_las_1630(entorno)
    for minutos in (0, 30, 120):  # ya terminó: la sincronización no lo cancela ni lo toca
        r = entorno.sync(h("18:00") + timedelta(minutes=minutos))
        assert r.turnos_cancelados == 0
    [t] = entorno.turnos()
    assert t.turno.estado == EstadoTurno.ACTIVO and entorno.servicio.eventos[turno]["status"] != "cancelled"


def test_si_mueven_en_el_calendar_un_turno_que_ya_empezo_su_rato_vuelve_a_quedar_libre(entorno):
    turno = _turno_de_las_1630(entorno)
    entorno.editar(turno, start={"dateTime": h("19:00").isoformat()}, end={"dateTime": h("20:30").isoformat()})
    entorno.sync(h("16:40"))
    assert ("LIBRE", "16:30", "18:00", LARA) in entorno.activos("LIBRE")
    [t] = entorno.turnos()
    assert t.turno.inicio == h("19:00")


def _libres_de(entorno, color: str) -> list[tuple[str, str]]:
    return sorted((ini, fin) for titulo, ini, fin, c in entorno.activos("LIBRE") if c == color)


def test_el_rato_que_vuelve_a_quedar_libre_no_se_pisa_con_los_libre_que_siguen(entorno):
    """Nati arma bloques de 1 h: si cancelan su turno de 1 h 30 ya empezado, los LIBRE que siguen arrancan cuando
    termina ese rato, no a la hora en punto (si no, quedaría 15:00–16:30 encimado con 16:00–17:00)."""
    turno = entorno.evento("Ana Ruiz", h("15:00"), h("16:30"), color=NATI)
    entorno.sync()
    assert _libres_de(entorno, NATI) == [("14:00", "15:00"), ("16:30", "17:30"), ("17:30", "18:30")]
    entorno.borrar(turno)
    for segundos in (0, 15, 30):  # y en las pasadas siguientes no cambia nada
        entorno.sync(h("15:10") + timedelta(seconds=segundos))
        libres = _libres_de(entorno, NATI)
        assert libres == [("14:00", "15:00"), ("15:00", "16:30"), ("16:30", "17:30"), ("17:30", "18:30")]
    assert all(a[1] <= b[0] for a, b in zip(libres, libres[1:], strict=False))  # ninguno se pisa con el siguiente


def test_un_sobreturno_cancelado_no_vuelve_como_libre(entorno):
    turno = entorno.evento("Ana Ruiz", h("18:40"), h("19:30"), color=LARA)  # después del último horario (18:30)
    entorno.sync()
    entorno.borrar(turno)
    r = entorno.sync(h("18:50"))
    assert r.turnos_cancelados == 1 and ("LIBRE", "18:40", "19:30", LARA) not in entorno.activos("LIBRE")
