"""Base local de la Etapa 3: empleadas, turnos, LIBRE, bloqueos y verificaciones."""

from __future__ import annotations

import sqlite3
from datetime import datetime, time
from zoneinfo import ZoneInfo

import pytest

from turnos.base_datos import conectar
from turnos.modelos import (
    Bloqueo,
    BloqueLibre,
    Empleada,
    EstadoTurno,
    EstadoVerificacion,
    FranjaHoraria,
    MotivoVerificacion,
    Turno,
)
from turnos.repositorio import ORIGEN_CALENDAR, ORIGEN_SISTEMA, Repositorio, a_texto, de_texto

TZ = ZoneInfo("America/Argentina/Buenos_Aires")


def hora(dia: int, hhmm: str) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return datetime(2026, 12, dia, h, m, tzinfo=TZ)


def empleada(id_: int, nombre: str, color: str, bloque: int = 60) -> Empleada:
    return Empleada(id=id_, nombre=nombre, color_id=color, bloque_habitual_min=bloque,
                    horarios_por_dia={2: (FranjaHoraria(time(9), time(13)),)})


@pytest.fixture
def repo(tmp_path):
    conexion = conectar(tmp_path / "turnos.db")
    r = Repositorio(conexion, TZ)
    r.sincronizar_empleadas([empleada(1, "Lara", "4"), empleada(2, "Nati", "2")])
    yield r
    conexion.close()


def test_esquema_crea_las_tablas_de_la_etapa_3(tmp_path):
    conexion = conectar(tmp_path / "x.db")
    tablas = {f[0] for f in conexion.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"clientas", "empleadas", "turnos", "bloques_libres", "bloqueos", "verificaciones",
            "verificacion_turnos", "estado_sync"} <= tablas
    conexion.close()


def test_base_vieja_solo_con_clientas_se_amplia_sin_perder_datos(tmp_path):
    ruta = tmp_path / "vieja.db"
    vieja = sqlite3.connect(ruta)
    vieja.executescript(
        "CREATE TABLE clientas (id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL, apellido TEXT NOT NULL,"
        " telefono TEXT UNIQUE, fecha_alta TEXT NOT NULL);"
        "INSERT INTO clientas (nombre, apellido, telefono, fecha_alta) VALUES ('Ana', 'Ruiz', NULL, '2026-12-01');"
    )
    vieja.commit()
    vieja.close()
    conexion = conectar(ruta)
    assert conexion.execute("SELECT nombre FROM clientas").fetchone()[0] == "Ana"
    assert conexion.execute("SELECT COUNT(*) FROM turnos").fetchone()[0] == 0
    conexion.close()


def test_fechas_en_utc_y_de_vuelta_en_hora_argentina():
    momento = hora(9, "16:30")
    assert a_texto(momento) == "2026-12-09T19:30:00+00:00"
    vuelta = de_texto(a_texto(momento), TZ)
    assert vuelta == momento and vuelta.tzinfo == TZ
    with pytest.raises(ValueError):
        a_texto(datetime(2026, 12, 9, 16, 30))


def test_empleadas_desde_config_actualiza_e_intercambia_colores(repo):
    repo.sincronizar_empleadas([empleada(1, "Lara", "2", 90), empleada(2, "Natalia", "4")])
    filas = {f["id"]: tuple(f)[1:] for f in repo.conexion.execute("SELECT * FROM empleadas")}
    assert filas == {1: ("Lara", "2", 90), 2: ("Natalia", "4", 60)}


def test_empleada_que_sale_de_la_config_libera_su_color(repo):
    repo.sincronizar_empleadas([empleada(1, "Lara", "4"), empleada(3, "Vero", "2")])
    colores = {f["id"]: f["color_id"] for f in repo.conexion.execute("SELECT id, color_id FROM empleadas")}
    assert colores == {1: "4", 2: "~baja-2", 3: "2"}


def test_turnos_insertar_buscar_actualizar_y_cancelar(repo):
    t = repo.insertar_turno(
        Turno(inicio=hora(9, "16:30"), fin=hora(9, "18:00"), empleada_id=1, evento_google_id="ev1", servicio="Uñas"),
        titulo="Ana Ruiz - Uñas - Lara", color="4", origen=ORIGEN_CALENDAR,
    )
    assert t.turno.id is not None and t.turno.inicio == hora(9, "16:30") and t.origen == "calendar"
    assert set(repo.turnos_con_evento()) == {"ev1"}
    assert [x.turno.id for x in repo.turnos_entre(hora(9, "17:00"), hora(9, "17:30"))] == [t.turno.id]
    assert repo.turnos_entre(hora(9, "18:00"), hora(9, "19:00")) == []  # el fin es exclusivo

    movido = Turno(inicio=hora(9, "17:00"), fin=hora(9, "18:30"), id=t.turno.id, empleada_id=2,
                   evento_google_id="ev1")
    actualizado = repo.actualizar_turno(movido, "Ana Ruiz - Nati", "2", ORIGEN_SISTEMA)
    assert (actualizado.turno.inicio, actualizado.turno.empleada_id, actualizado.color) == (hora(9, "17:00"), 2, "2")

    repo.cancelar_turno(t.turno.id)
    cancelado = repo.obtener_turno(t.turno.id)
    assert cancelado.turno.estado == EstadoTurno.CANCELADO and cancelado.turno.evento_google_id is None
    assert repo.turnos_con_evento() == {}
    assert repo.turnos_entre(hora(9, "0:00"), hora(10, "0:00")) == []
    assert len(repo.turnos_entre(hora(9, "0:00"), hora(10, "0:00"), estados=list(EstadoTurno))) == 1


def test_cancelar_libera_el_id_del_evento_para_volver_a_usarlo(repo):
    a = repo.insertar_turno(Turno(inicio=hora(9, "10:00"), fin=hora(9, "11:00"), evento_google_id="ev"), "", None,
                            ORIGEN_CALENDAR)
    repo.cancelar_turno(a.turno.id)
    repo.insertar_turno(Turno(inicio=hora(9, "10:00"), fin=hora(9, "11:00"), evento_google_id="ev"), "", None,
                        ORIGEN_CALENDAR)
    with pytest.raises(sqlite3.IntegrityError):
        repo.insertar_turno(Turno(inicio=hora(9, "12:00"), fin=hora(9, "13:00"), evento_google_id="ev"), "", None,
                            ORIGEN_CALENDAR)


def test_libres_por_empleada_y_horario(repo):
    a = repo.insertar_libre(BloqueLibre(1, hora(9, "09:00"), hora(9, "10:00"), evento_google_id="l1"), color="4")
    repo.insertar_libre(BloqueLibre(2, hora(9, "09:00"), hora(9, "10:00"), evento_google_id="l2"))
    assert [x.bloque.evento_google_id for x in repo.libres_entre(hora(9, "0:00"), hora(10, "0:00"), 1)] == ["l1"]
    assert len(repo.libres_entre(hora(9, "0:00"), hora(10, "0:00"))) == 2
    repo.actualizar_libre(a.bloque.id, empleada_id=1, inicio=hora(9, "10:00"), fin=hora(9, "11:00"),
                          titulo="LIBRE", color="4")
    assert repo.libres_con_evento()["l1"].bloque.inicio == hora(9, "10:00")
    repo.borrar_libre(a.bloque.id)
    assert set(repo.libres_con_evento()) == {"l2"}


def test_bloqueos_de_una_empleada_o_de_todo_el_local(repo):
    b = repo.insertar_bloqueo(Bloqueo(hora(9, "16:30"), hora(9, "19:30"), empleada_id=1, evento_google_id="b1",
                                      motivo="Turno médico"), titulo="NO DISPONIBLE - Lara")
    repo.insertar_bloqueo(Bloqueo(hora(8, "0:00"), hora(9, "0:00"), empleada_id=None, evento_google_id="b2",
                                  motivo="Feriado"))
    assert [x.bloqueo.motivo for x in repo.bloqueos_entre(hora(8, "12:00"), hora(9, "17:00"))] == ["Feriado",
                                                                                                    "Turno médico"]
    repo.actualizar_bloqueo(Bloqueo(hora(9, "17:00"), hora(9, "19:30"), empleada_id=1, id=b.bloqueo.id,
                                    evento_google_id="b1", motivo="Médico"), "NO DISPONIBLE - Lara", None)
    assert repo.bloqueos_con_evento()["b1"].bloqueo.inicio == hora(9, "17:00")
    repo.borrar_bloqueo(b.bloqueo.id)
    assert set(repo.bloqueos_con_evento()) == {"b2"}


def test_verificaciones_de_un_turno_y_de_turnos_superpuestos(repo):
    ahora = hora(1, "15:30")
    t1 = repo.insertar_turno(Turno(inicio=hora(9, "16:00"), fin=hora(9, "17:30"), evento_google_id="a"), "", None,
                             ORIGEN_CALENDAR)
    t2 = repo.insertar_turno(Turno(inicio=hora(9, "17:00"), fin=hora(9, "18:00"), evento_google_id="b"), "", None,
                             ORIGEN_CALENDAR)
    nombre = repo.crear_verificacion(MotivoVerificacion.NOMBRE_DESCONOCIDO, ahora, turno_ids=[t1.turno.id],
                                     titulo_original="ana ruiz")
    grupo = repo.crear_verificacion(MotivoVerificacion.TURNOS_SUPERPUESTOS, ahora,
                                    turno_ids=[t1.turno.id, t2.turno.id], firma="f1")
    assert nombre.turno_ids == (t1.turno.id,) and grupo.turno_ids == (t1.turno.id, t2.turno.id)
    assert [v.id for v in repo.verificaciones_de_turno(t2.turno.id)] == [grupo.id]
    assert [v.motivo for v in repo.verificaciones(motivo=MotivoVerificacion.TURNOS_SUPERPUESTOS)] == [
        MotivoVerificacion.TURNOS_SUPERPUESTOS]
    assert repo.existe_firma("f1") and not repo.existe_firma("f2")

    repo.cambiar_estado_verificacion(grupo.id, EstadoVerificacion.RESUELTA)  # 'Dejar así'
    assert repo.existe_firma("f1")  # no vuelve a aparecer mientras no cambie nada
    repo.cambiar_estado_verificacion(grupo.id, EstadoVerificacion.IGNORADA)
    assert not repo.existe_firma("f1")
    assert [v.id for v in repo.verificaciones()] == [nombre.id]


def test_estado_de_la_sincronizacion(repo):
    assert repo.leer_estado("ultima_sync") is None
    repo.guardar_estado("ultima_sync", "2026-12-01T18:30:00+00:00")
    repo.guardar_estado("ultima_sync", "2026-12-01T18:30:15+00:00")
    assert repo.leer_estado("ultima_sync") == "2026-12-01T18:30:15+00:00"
