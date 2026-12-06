"""LIBRE hasta dentro de 2 meses (``semanas_de_libre`` en config.json: 9 si no está; menos, solo para pruebas).

Con 9 semanas hay LIBRE de hoy hasta dentro de 2 meses y la sincronización lee el Calendar hasta ahí: un turno
que se da desde el celular con 2 meses de anticipación también se controla. Al achicarlo no se borra nada; lo
que quedó más allá se vuelve a controlar cuando entra en el rango.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from turnos.base_datos import conectar
from turnos.calendario_google import ClienteCalendar
from turnos.config import cargar_config
from turnos.modelos import EstadoTurno
from turnos.repositorio import Repositorio
from turnos.sincronizacion import Sincronizador

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
AHORA = datetime(2026, 12, 1, 15, 30, tzinfo=TZ)  # martes
LARA = "4"


def _dia(d: date) -> tuple[datetime, datetime]:
    inicio = datetime.combine(d, time(0), tzinfo=TZ)
    return inicio, inicio + timedelta(days=1)


def test_libres_hasta_dentro_de_dos_meses_y_al_achicar_no_se_borra_nada(tmp_path, servicio_falso):
    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps({
        "zona_horaria": "America/Argentina/Buenos_Aires", "fecha_implementacion": "2026-12-01",
        "modo_solo_lectura": False, "calendario_id": "cal-prueba", "password_local": "x", "semanas_de_libre": 6,
        "empleadas": [{"id": 1, "nombre": "Lara", "color_id": LARA, "bloque_habitual_min": 60,
                       "horarios_por_dia": {"miercoles": {"inicio": "10:00", "fin": "12:00"}}}],
    }), encoding="utf-8")
    seis = cargar_config(ruta)
    nueve = replace(seis, semanas_libre_adelante=9)
    conexion = conectar(tmp_path / "turnos.db")
    repo = Repositorio(conexion, TZ)
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False)

    def sincronizar(cfg, ahora: datetime):  # noqa: ANN001, ANN202
        return Sincronizador(repo, cliente, cfg).sincronizar(ahora)

    def dias_con_libres() -> list[date]:
        return sorted({g.bloque.inicio.date() for g in repo.libres_entre(AHORA, AHORA + timedelta(weeks=20))})

    def un_libre(d: date) -> str:
        return repo.libres_entre(*_dia(d))[0].bloque.evento_google_id

    sincronizar(seis, AHORA)
    assert dias_con_libres()[-1] == date(2027, 1, 6)

    # 9 semanas: todos los miércoles de acá a 2 meses (el 1/2), también el 27/1.
    sincronizar(nueve, AHORA + timedelta(seconds=15))
    assert dias_con_libres() == [date(2026, 12, 2) + timedelta(weeks=i) for i in range(9)]
    assert dias_con_libres()[-1] == date(2027, 1, 27) and date(2027, 1, 27) + timedelta(days=7) > date(2027, 2, 1)
    # Le dan ese turno desde el celular, escribiendo encima del LIBRE: la sincronización lo ve.
    del_27 = un_libre(date(2027, 1, 27))
    servicio_falso.eventos[del_27]["summary"] = "Fer Gil"
    sincronizar(nueve, AHORA + timedelta(seconds=30))
    assert repo.turnos_con_evento()[del_27].turno.estado == EstadoTurno.ACTIVO

    # Volver a 6 semanas no borra los LIBRE que quedaron más allá...
    del_20 = un_libre(date(2027, 1, 20))
    sincronizar(seis, AHORA + timedelta(seconds=45))
    assert servicio_falso.llamadas_de("delete") == []
    assert servicio_falso.eventos[del_20].get("status") != "cancelled" and un_libre(date(2027, 1, 20)) == del_20
    # ...y uno que ocupen desde el celular se registra cuando entra en las 6 semanas.
    servicio_falso.eventos[del_20]["summary"] = "Gise Ortiz"
    sincronizar(seis, AHORA + timedelta(minutes=1))
    assert del_20 not in repo.turnos_con_evento()
    dos_semanas_despues = AHORA + timedelta(weeks=2)
    sincronizar(seis, dos_semanas_despues)
    assert repo.turnos_con_evento()[del_20].turno.estado == EstadoTurno.ACTIVO
    assert servicio_falso.eventos[del_20]["summary"] == "Gise Ortiz - Lara"
    conexion.close()
