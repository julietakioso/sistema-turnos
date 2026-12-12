"""Pasaje: los turnos con el color «predeterminado» del calendario se leen como de una empleada hasta una fecha."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from turnos.base_datos import conectar
from turnos.calendario_google import ClienteCalendar, _color_sin_asignar_de
from turnos.clientas import guardar_clienta
from turnos.config import ConfigError, cargar_config_desde_dict, config_a_dict
from turnos.modelos import MotivoVerificacion
from turnos.repositorio import Repositorio
from turnos.sincronizacion import Sincronizador

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
AHORA = datetime(2026, 12, 1, 15, 30, tzinfo=TZ)
DIAS = ("lunes", "martes", "miercoles", "jueves", "viernes", "sabado")
SEMANA = {d: {"inicio": "09:00", "fin": "19:00"} for d in DIAS}


def _datos(**extra):
    return {"zona_horaria": "America/Argentina/Buenos_Aires", "fecha_implementacion": "2026-12-01",
            "modo_solo_lectura": True, "calendario_id": "cal-prueba", "password_local": "x",
            "semanas_de_libre": 12,
            "empleadas": [
                {"id": 1, "nombre": "Lara", "color_id": "4", "bloque_habitual_min": 60, "horarios_por_dia": SEMANA},
                {"id": 2, "nombre": "Nati", "color_id": "2", "bloque_habitual_min": 60, "horarios_por_dia": SEMANA}],
            **extra}


def _evento(servicio, titulo: str, dia: date, color: str | None = None) -> None:
    campos = {"colorId": color} if color else {}
    servicio.agregar_evento(summary=titulo, **campos,
                            start={"dateTime": datetime.combine(dia, time(15), tzinfo=TZ).isoformat()},
                            end={"dateTime": datetime.combine(dia, time(16), tzinfo=TZ).isoformat()})


def _correr(servicio, tmp_path, **extra):
    config = cargar_config_desde_dict(_datos(**extra))
    conexion = conectar(tmp_path / "t.db")
    repo = Repositorio(conexion, TZ)
    guardar_clienta(conexion, nombre="Ana", apellido="Ruiz", telefono=None)
    cliente = ClienteCalendar(servicio, "cal-prueba", TZ, solo_lectura=True,
                              color_sin_asignar=("4", datetime(2027, 2, 1, tzinfo=TZ)) if extra else None)
    Sincronizador(repo, cliente, config).sincronizar(AHORA)
    return repo, cliente


def test_sin_configurar_un_turno_sin_color_va_a_verificacion(servicio_falso, tmp_path):
    _evento(servicio_falso, "Ana Ruiz", date(2026, 12, 9))
    repo, _ = _correr(servicio_falso, tmp_path)
    assert [v.motivo for v in repo.verificaciones()] == [MotivoVerificacion.SIN_COLOR]


def test_un_turno_sin_color_antes_de_la_fecha_es_de_esa_empleada_y_despues_no(servicio_falso, tmp_path):
    _evento(servicio_falso, "Ana Ruiz", date(2026, 12, 9))
    _evento(servicio_falso, "Ana Ruiz", date(2027, 2, 3))
    repo, cliente = _correr(servicio_falso, tmp_path, sin_color_de="lara", sin_color_hasta="2027-02-01")
    turnos = sorted(repo.turnos_con_evento().values(), key=lambda g: g.turno.inicio)
    assert [g.turno.empleada_id for g in turnos] == [1, None]
    [v] = repo.verificaciones()  # solo el de febrero, que ya debería tener color
    assert v.motivo == MotivoVerificacion.SIN_COLOR and v.turno_ids == (turnos[1].turno.id,)
    assert cliente.listar_eventos(AHORA, datetime(2027, 3, 1, tzinfo=TZ))[0].color == "4"


def test_los_que_ya_tienen_color_no_cambian(servicio_falso, tmp_path):
    _evento(servicio_falso, "Ana Ruiz", date(2026, 12, 9), color="2")
    repo, _ = _correr(servicio_falso, tmp_path, sin_color_de="Lara", sin_color_hasta="2027-02-01")
    [g] = repo.turnos_con_evento().values()
    assert g.turno.empleada_id == 2 and repo.verificaciones() == []


def test_la_configuracion_se_valida_y_se_guarda():
    config = cargar_config_desde_dict(_datos(sin_color_de="Lara", sin_color_hasta="2027-02-01"))
    assert (config.sin_color_de, config.sin_color_hasta) == ("Lara", date(2027, 2, 1))
    assert config_a_dict(config)["sin_color_hasta"] == "2027-02-01"
    assert "sin_color_de" not in config_a_dict(cargar_config_desde_dict(_datos()))
    for malo, texto in [({"sin_color_de": "Lara"}, "van juntos"), ({"sin_color_hasta": "2027-02-01"}, "van juntos"),
                        ({"sin_color_de": "Pepa", "sin_color_hasta": "2027-02-01"}, "no hay una empleada"),
                        ({"sin_color_de": "Lara", "sin_color_hasta": "febrero"}, "AAAA-MM-DD")]:
        with pytest.raises(ConfigError, match=texto):
            cargar_config_desde_dict(_datos(**malo))


def test_al_configurarlo_despues_los_pendientes_sin_color_se_cierran_solos(servicio_falso, tmp_path):
    """Mirando en solo lectura aparecen como «sin color»; al agregar sin_color_de en config.json se resuelven."""
    _evento(servicio_falso, "Ana Ruiz", date(2026, 12, 9))
    config = cargar_config_desde_dict(_datos())
    conexion = conectar(tmp_path / "t.db")
    repo = Repositorio(conexion, TZ)
    guardar_clienta(conexion, nombre="Ana", apellido="Ruiz", telefono=None)
    Sincronizador(repo, ClienteCalendar(servicio_falso, "cal-prueba", TZ), config).sincronizar(AHORA)
    assert [v.motivo for v in repo.verificaciones()] == [MotivoVerificacion.SIN_COLOR]
    config = cargar_config_desde_dict(_datos(sin_color_de="Lara", sin_color_hasta="2027-02-01"))
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, color_sin_asignar=_color_sin_asignar_de(config))
    Sincronizador(repo, cliente, config).sincronizar(AHORA + timedelta(seconds=15))
    assert repo.verificaciones() == []
    [g] = repo.turnos_con_evento().values()
    assert g.turno.empleada_id == 1
