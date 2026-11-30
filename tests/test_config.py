"""Pruebas de carga y validación de configuración (RNF2)."""

from datetime import date, time
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from turnos.config import ConfigError, cargar_config, cargar_config_desde_dict


def _config_valida() -> dict:
    return {
        "zona_horaria": "America/Argentina/Buenos_Aires",
        "fecha_implementacion": "2026-12-01",
        "modo_solo_lectura": True,
        "calendario_id": "cal-prueba",
        "hoja_sheets_id": "sheet-prueba",
        "credenciales_path": "credenciales/service_account.json",
        "password_local": "secreto",
        "semanas_libre_adelante": 6,
        "empleadas": [
            {
                "id": 1,
                "nombre": "EmpleadaUno",
                "color_id": "1",
                "bloque_habitual_min": 90,
                "horarios_por_dia": {
                    "martes": {"inicio": "15:00", "fin": "19:30"},
                    "sábado": {"inicio": "09:00", "fin": "13:30"},
                },
            },
            {
                "id": 2,
                "nombre": "EmpleadaDos",
                "color_id": "14",
                "bloque_habitual_min": 60,
                "horarios_por_dia": {
                    "miércoles": {"inicio": "14:00", "fin": "19:00"},
                },
            },
        ],
    }


def test_cargar_config_example_json() -> None:
    ruta = Path(__file__).resolve().parent.parent / "config.example.json"
    cfg = cargar_config(ruta)
    assert cfg.zona_horaria == ZoneInfo("America/Argentina/Buenos_Aires")
    assert cfg.fecha_implementacion == date(2026, 12, 1)
    assert cfg.modo_solo_lectura is True
    assert cfg.credenciales_path == "credenciales/service_account.json"
    assert len(cfg.empleadas) == 3
    emp1 = cfg.empleadas[0]
    assert emp1.nombre == "EmpleadaUno"
    assert emp1.horarios_por_dia[1].inicio == time(15, 0)  # martes
    assert emp1.horarios_por_dia[5].inicio == time(9, 0)  # sábado
    assert 6 not in emp1.horarios_por_dia  # domingo libre


def test_acepta_24_colores_estandar_y_tildes_en_dias() -> None:
    cfg = cargar_config_desde_dict(_config_valida())
    assert cfg.empleadas[1].color_id == "14"
    assert 2 in cfg.empleadas[1].horarios_por_dia  # miércoles
    assert 5 in cfg.empleadas[0].horarios_por_dia  # sábado


def test_rechaza_color_duplicado() -> None:
    data = _config_valida()
    data["empleadas"][1]["color_id"] = "1"
    with pytest.raises(ConfigError, match="color_id duplicado"):
        cargar_config_desde_dict(data)


def test_rechaza_nombre_duplicado_sin_tildes_ni_mayusculas() -> None:
    data = _config_valida()
    data["empleadas"][1]["nombre"] = "EMPLEADAUNO"
    with pytest.raises(ConfigError, match="Nombre de empleada duplicado"):
        cargar_config_desde_dict(data)


def test_rechaza_franja_invertida() -> None:
    data = _config_valida()
    data["empleadas"][0]["horarios_por_dia"]["martes"] = {"inicio": "19:30", "fin": "15:00"}
    with pytest.raises(ConfigError, match="Franja inválida"):
        cargar_config_desde_dict(data)


def test_rechaza_bloque_no_multiplo_de_15() -> None:
    data = _config_valida()
    data["empleadas"][0]["bloque_habitual_min"] = 50
    with pytest.raises(ConfigError, match="múltiplo positivo de 15"):
        cargar_config_desde_dict(data)


def test_errores_formato_config_lanzan_config_error(tmp_path: Path) -> None:
    data = _config_valida()
    data["semanas_libre_adelante"] = "seis"
    with pytest.raises(ConfigError, match="semanas_libre_adelante"):
        cargar_config_desde_dict(data)

    data2 = _config_valida()
    data2["empleadas"][0]["horarios_por_dia"]["martes"] = {"inicio": "15:00"}
    with pytest.raises(ConfigError, match="inicio"):
        cargar_config_desde_dict(data2)

    json_roto = tmp_path / "roto.json"
    json_roto.write_text("{json invalido", encoding="utf-8")
    with pytest.raises(ConfigError, match="JSON válido"):
        cargar_config(json_roto)
