"""Borrar a una empleada en Nosotras nunca borra sus turnos tomados (de punta a punta, con el Calendar).

Se borran solo sus LIBRE desde ahora. Sus turnos quedan en el Calendar y en la base, siguen ocupando su lugar
en la Agenda y van a Verificación para pasarlos a otra (o cambiarlos o cancelarlos a mano).
"""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from turnos.agendar import agendar_turno, agendar_turnos_seguidos, armar_dia
from turnos.base_datos import conectar
from turnos.calendario_google import ClienteCalendar
from turnos.clientas import guardar_clienta
from turnos.config import cargar_config
from turnos.empleadas import borrar_empleada, colores_con_turnos_de_otras
from turnos.modelos import EstadoTurno, MotivoVerificacion
from turnos.pendientes import elegir_empleada
from turnos.repositorio import Repositorio
from turnos.sincronizacion import Sincronizador

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
AHORA = datetime(2026, 12, 1, 15, 30, tzinfo=TZ)  # martes
MIE = date(2026, 12, 2)
LARA, NATI, SOFI = "4", "2", "9"
MIERCOLES = {"miercoles": {"inicio": "10:00", "fin": "19:00"}}


def h(hhmm: str, dia: date = MIE) -> datetime:
    return datetime.combine(dia, time.fromisoformat(hhmm), tzinfo=TZ)


def test_borrar_a_una_empleada_no_borra_ninguno_de_sus_turnos(tmp_path, servicio_falso):
    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps({
        "zona_horaria": "America/Argentina/Buenos_Aires", "fecha_implementacion": "2026-12-01",
        "modo_solo_lectura": False, "calendario_id": "cal-prueba", "password_local": "x", "semanas_libre_adelante": 1,
        "empleadas": [
            {"id": 1, "nombre": "Lara", "color_id": LARA, "bloque_habitual_min": 60, "horarios_por_dia": MIERCOLES},
            {"id": 2, "nombre": "Nati", "color_id": NATI, "bloque_habitual_min": 60, "horarios_por_dia": MIERCOLES},
            {"id": 3, "nombre": "Sofi", "color_id": SOFI, "bloque_habitual_min": 60, "horarios_por_dia": MIERCOLES},
        ],
    }), encoding="utf-8")
    config = cargar_config(ruta)
    conexion = conectar(tmp_path / "turnos.db")
    repo = Repositorio(conexion, TZ)
    repo.sincronizar_empleadas(config.empleadas)
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False)
    ana = guardar_clienta(conexion, nombre="Ana", apellido="Ruiz", telefono=None)
    bea = guardar_clienta(conexion, nombre="Bea", apellido="Sosa", telefono=None)

    def a_mano(titulo: str, ini: datetime, fin: datetime, color: str = SOFI) -> str:
        return servicio_falso.agregar_evento(summary=titulo, colorId=color, start={"dateTime": ini.isoformat()},
                                             end={"dateTime": fin.isoformat()})["id"]

    def sincronizar(cfg, ahora: datetime):  # noqa: ANN001, ANN202
        return Sincronizador(repo, cliente, cfg).sincronizar(ahora)

    # Los turnos de Sofi: agendados desde el sistema, el 2° de un Dos juntos, y cargados a mano desde el celular.
    del_sistema = agendar_turno(repo, cliente, config, clienta_id=ana.id, empleada_id=3, inicio=h("11:00"),
                                duracion_min=60, ahora=AHORA)
    con_lara, con_sofi = agendar_turnos_seguidos(repo, cliente, config, clienta_id=bea.id, empleada_a=1, duracion_a=60,
                                                 empleada_b=3, duracion_b=60, inicio_a=h("13:00"), ahora=AHORA)
    con_nombre = a_mano("Carla Gómez - Sofi", h("15:00"), h("16:00"))
    sin_nombre = a_mano("Dana Paz", h("17:00"), h("18:30"))
    de_la_semana_que_viene = a_mano("Eva Luna - Sofi", h("12:00", MIE + timedelta(days=7)),
                                    h("13:00", MIE + timedelta(days=7)))
    sincronizar(config, AHORA)
    libres_de_sofi = [g.bloque.evento_google_id for g in repo.libres_entre(h("00:00"), h("23:59"), empleada_id=3)]
    assert libres_de_sofi  # tenía LIBRE entre sus turnos

    eventos_de_sofi = [del_sistema.turno.evento_google_id, con_sofi.turno.evento_google_id, con_nombre, sin_nombre,
                       de_la_semana_que_viene]
    antes = {i: (servicio_falso.eventos[i]["summary"], servicio_falso.eventos[i]["start"], servicio_falso.eventos[i]["end"])
             for i in eventos_de_sofi}

    afectados = borrar_empleada(ruta, repo, 3, AHORA)
    assert len(afectados) == 4  # el de la semana que viene todavía no entró en lo que lee la sincronización
    sin_sofi = cargar_config(ruta)
    for segundos in (15, 30, 45):  # varias pasadas de la sincronización
        sincronizar(sin_sofi, AHORA + timedelta(seconds=segundos))
    sincronizar(sin_sofi, AHORA + timedelta(days=2))  # y días después, cuando ya lee el de la semana que viene

    # Ningún turno se borró del Calendar ni se cambió.
    for evento_id, (titulo, inicio, fin) in antes.items():
        ev = servicio_falso.eventos[evento_id]
        assert ev.get("status") != "cancelled", titulo
        assert (ev["summary"], ev["start"], ev["end"]) == (titulo, inicio, fin)
    # En la base siguen activos y de Sofi; el 1° del Dos juntos (Lara) también quedó.
    turnos = repo.turnos_con_evento()
    for evento_id in eventos_de_sofi[:4]:
        assert (turnos[evento_id].turno.estado, turnos[evento_id].turno.empleada_id) == (EstadoTurno.ACTIVO, 3)
    assert turnos[de_la_semana_que_viene].turno.estado == EstadoTurno.ACTIVO
    assert turnos[con_lara.turno.evento_google_id].turno.estado == EstadoTurno.ACTIVO
    assert repo.conexion.execute("SELECT COUNT(*) FROM turnos WHERE estado = 'cancelado'").fetchone()[0] == 0
    # Sus LIBRE sí se borraron (solo los LIBRE).
    assert all(servicio_falso.eventos[i]["status"] == "cancelled" for i in libres_de_sofi)
    # Siguen ocupando su lugar en la Agenda.
    dia = armar_dia(repo, sin_sofi, MIE, AHORA)
    assert {b.turno_id for b in dia.bloques if b.tipo == "turno"} >= {turnos[i].turno.id for i in eventos_de_sofi[:4]}
    # Cada uno quedó en Verificación para pasarlo a otra (el que entró después, como «sin color ni empleada»).
    pendientes = repo.verificaciones(motivo=MotivoVerificacion.EMPLEADA_DE_BAJA)
    assert sorted(v.turno_ids[0] for v in pendientes) == sorted(turnos[i].turno.id for i in eventos_de_sofi[:4])
    assert repo.verificaciones_de_turno(turnos[de_la_semana_que_viene].turno.id)
    # Su color queda reservado mientras tenga turnos: dárselo a otra haría que esos turnos pasen a ser de ella.
    assert SOFI in colores_con_turnos_de_otras(repo, None, AHORA)

    # Pasar uno a Nati: ese cambia; los demás siguen como estaban.
    v = next(x for x in pendientes if x.turno_ids == (turnos[con_nombre].turno.id,))
    elegir_empleada(repo, cliente, sin_sofi, verificacion_id=v.id, empleada_id=2, ahora=AHORA + timedelta(minutes=1))
    assert servicio_falso.eventos[con_nombre]["summary"] == "Carla Gómez - Nati"
    assert servicio_falso.eventos[sin_nombre]["summary"] == antes[sin_nombre][0] == "Dana Paz - Sofi"
    conexion.close()


def test_si_desde_el_celular_cambian_un_turno_de_la_borrada_tampoco_se_borra(tmp_path, servicio_falso):
    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps({
        "zona_horaria": "America/Argentina/Buenos_Aires", "fecha_implementacion": "2026-12-01",
        "modo_solo_lectura": False, "calendario_id": "cal-prueba", "password_local": "x", "semanas_libre_adelante": 1,
        "empleadas": [
            {"id": 1, "nombre": "Lara", "color_id": LARA, "bloque_habitual_min": 60, "horarios_por_dia": MIERCOLES},
            {"id": 3, "nombre": "Sofi", "color_id": SOFI, "bloque_habitual_min": 60, "horarios_por_dia": MIERCOLES},
        ],
    }), encoding="utf-8")
    conexion = conectar(tmp_path / "turnos.db")
    repo = Repositorio(conexion, TZ)
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False)
    evento = servicio_falso.agregar_evento(summary="Carla Gómez - Sofi", colorId=SOFI,
                                           start={"dateTime": h("15:00").isoformat()}, end={"dateTime": h("16:00").isoformat()})
    Sincronizador(repo, cliente, cargar_config(ruta)).sincronizar(AHORA)
    borrar_empleada(ruta, repo, 3, AHORA)
    # Alguien la corre una hora desde el celular.
    servicio_falso.eventos[evento["id"]]["start"] = {"dateTime": h("16:00").isoformat()}
    servicio_falso.eventos[evento["id"]]["end"] = {"dateTime": h("17:00").isoformat()}
    Sincronizador(repo, cliente, cargar_config(ruta)).sincronizar(AHORA + timedelta(seconds=15))
    assert servicio_falso.eventos[evento["id"]].get("status") != "cancelled"
    g = repo.turnos_con_evento()[evento["id"]]
    assert g.turno.estado == EstadoTurno.ACTIVO and g.turno.inicio == h("16:00")
    assert repo.verificaciones()  # sigue para revisar
    conexion.close()


def test_un_libre_de_la_borrada_que_ocupan_desde_el_celular_queda_como_turno(tmp_path, servicio_falso):
    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps({
        "zona_horaria": "America/Argentina/Buenos_Aires", "fecha_implementacion": "2026-12-01",
        "modo_solo_lectura": False, "calendario_id": "cal-prueba", "password_local": "x", "semanas_libre_adelante": 1,
        "empleadas": [
            {"id": 1, "nombre": "Lara", "color_id": LARA, "bloque_habitual_min": 60, "horarios_por_dia": MIERCOLES},
            {"id": 3, "nombre": "Sofi", "color_id": SOFI, "bloque_habitual_min": 60, "horarios_por_dia": MIERCOLES},
        ],
    }), encoding="utf-8")
    conexion = conectar(tmp_path / "turnos.db")
    repo = Repositorio(conexion, TZ)
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False)
    Sincronizador(repo, cliente, cargar_config(ruta)).sincronizar(AHORA)
    libres = sorted(g.bloque.evento_google_id for g in repo.libres_entre(h("00:00"), h("23:59"), empleada_id=3))
    borrar_empleada(ruta, repo, 3, AHORA)
    ocupado, *los_demas = libres
    servicio_falso.eventos[ocupado]["summary"] = "Fer Gil"  # le escriben una clienta encima antes de la pasada
    Sincronizador(repo, cliente, cargar_config(ruta)).sincronizar(AHORA + timedelta(seconds=15))
    assert servicio_falso.eventos[ocupado].get("status") != "cancelled"
    assert repo.turnos_con_evento()[ocupado].turno.estado == EstadoTurno.ACTIVO
    assert repo.verificaciones()  # queda para revisar de quién es
    assert all(servicio_falso.eventos[i]["status"] == "cancelled" for i in los_demas)  # los LIBRE sí se borran
    conexion.close()
