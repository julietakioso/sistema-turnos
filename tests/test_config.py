"""Pruebas de carga y validación de configuración (RNF2)."""

from datetime import date, time
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from turnos.config import ConfigError, cargar_config, cargar_config_desde_dict, guardar_config


def _config_valida() -> dict:
    return {
        "zona_horaria": "America/Argentina/Buenos_Aires",
        "fecha_implementacion": "2026-12-01",
        "modo_solo_lectura": True,
        "calendario_id": "cal-prueba",
        "hoja_sheets_id": "sheet-prueba",
        "credenciales_path": "credenciales/client_secret.json",
        "password_local": "secreto",
        "semanas_de_libre": 6,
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
    assert cfg.intervalo_sync_segundos == 15
    assert cfg.credenciales_path == "credenciales/client_secret.json"
    assert len(cfg.empleadas) == 3
    emp1 = cfg.empleadas[0]
    assert emp1.nombre == "EmpleadaUno"
    assert emp1.horarios_por_dia[1][0].inicio == time(15, 0)  # martes
    assert emp1.horarios_por_dia[5][0].inicio == time(9, 0)  # sábado
    assert 6 not in emp1.horarios_por_dia  # domingo libre
    # EmpleadaTres tiene horario cortado los miércoles (mañana y tarde)
    emp3 = cfg.empleadas[2]
    assert len(emp3.horarios_por_dia[2]) == 2
    assert emp3.horarios_por_dia[2][0].inicio == time(9, 0)
    assert emp3.horarios_por_dia[2][0].fin == time(13, 0)
    assert emp3.horarios_por_dia[2][1].inicio == time(15, 30)
    assert emp3.horarios_por_dia[2][1].fin == time(19, 30)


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
    data["semanas_de_libre"] = "seis"
    with pytest.raises(ConfigError, match="semanas_de_libre"):
        cargar_config_desde_dict(data)

    data2 = _config_valida()
    data2["empleadas"][0]["horarios_por_dia"]["martes"] = {"inicio": "15:00"}
    with pytest.raises(ConfigError, match="inicio"):
        cargar_config_desde_dict(data2)

    json_roto = tmp_path / "roto.json"
    json_roto.write_text("{json invalido", encoding="utf-8")
    with pytest.raises(ConfigError, match="JSON válido"):
        cargar_config(json_roto)


def test_intervalo_sync_y_guardar_config_roundtrip(tmp_path: Path) -> None:
    for invalido in (5, 301, True, 15.5, "15"):
        data = _config_valida()
        data["intervalo_sync_segundos"] = invalido
        with pytest.raises(ConfigError, match="intervalo_sync_segundos"):
            cargar_config_desde_dict(data)

    cfg = cargar_config_desde_dict(_config_valida())
    assert cfg.intervalo_sync_segundos == 15
    destino = tmp_path / "config_guardado.json"
    guardar_config(cfg, destino)
    recargada = cargar_config(destino)
    assert recargada == cfg

    # Si falla la validación al guardar, no sobrescribe el archivo existente
    from dataclasses import replace

    cfg_rota = replace(cfg, intervalo_sync_segundos=1)
    with pytest.raises(ConfigError, match="intervalo_sync_segundos"):
        guardar_config(cfg_rota, destino)
    assert cargar_config(destino) == cfg


def test_ultimo_turno_por_defecto_y_roundtrip(tmp_path: Path) -> None:
    from datetime import time

    cfg = cargar_config_desde_dict(_config_valida())
    assert cfg.ultimo_turno == time(18, 30)  # más tarde es sobreturno
    data = _config_valida()
    data["ultimo_turno"] = "18:00"
    cfg = cargar_config_desde_dict(data)
    destino = tmp_path / "config.json"
    guardar_config(cfg, destino)
    assert cargar_config(destino).ultimo_turno == time(18, 0)
    for invalido in ("25:00", "18", 1830, ""):
        data["ultimo_turno"] = invalido
        with pytest.raises(ConfigError, match="ultimo_turno"):
            cargar_config_desde_dict(data)


def test_horario_cortado_multiples_franjas_roundtrip_y_rechaza_superpuestas(tmp_path: Path) -> None:
    data = _config_valida()
    data["empleadas"][0]["horarios_por_dia"]["martes"] = [
        {"inicio": "15:30", "fin": "19:30"},
        {"inicio": "09:00", "fin": "13:00"},
    ]
    cfg = cargar_config_desde_dict(data)
    # Se ordenan cronológicamente
    franjas = cfg.empleadas[0].horarios_por_dia[1]
    assert [(f.inicio, f.fin) for f in franjas] == [
        (time(9, 0), time(13, 0)),
        (time(15, 30), time(19, 30)),
    ]
    destino = tmp_path / "cortado.json"
    guardar_config(cfg, destino)
    assert cargar_config(destino) == cfg

    # Franjas contiguas sin pausa (09:00-13:00 + 13:00-17:00) se fusionan en 09:00-17:00
    data_cont = _config_valida()
    data_cont["empleadas"][0]["horarios_por_dia"]["martes"] = [
        {"inicio": "09:00", "fin": "13:00"},
        {"inicio": "13:00", "fin": "17:00"},
    ]
    cfg_cont = cargar_config_desde_dict(data_cont)
    assert [(f.inicio, f.fin) for f in cfg_cont.empleadas[0].horarios_por_dia[1]] == [
        (time(9, 0), time(17, 0)),
    ]

    # Superpuestas -> ConfigError
    data_bad = _config_valida()
    data_bad["empleadas"][0]["horarios_por_dia"]["martes"] = [
        {"inicio": "09:00", "fin": "13:30"},
        {"inicio": "13:00", "fin": "18:00"},
    ]
    with pytest.raises(ConfigError, match="Franjas superpuestas"):
        cargar_config_desde_dict(data_bad)


def test_los_libre_van_hasta_dentro_de_dos_meses_salvo_en_pruebas(tmp_path):
    import json
    from dataclasses import replace

    ruta = tmp_path / "config.json"
    datos = _config_valida()
    del datos["semanas_de_libre"]
    datos["semanas_libre_adelante"] = 6  # la clave de antes: ya no cuenta
    ruta.write_text(json.dumps(datos), encoding="utf-8")
    assert cargar_config(ruta).semanas_libre_adelante == 9
    datos["semanas_de_libre"] = 2  # para pruebas, menos LIBRE
    ruta.write_text(json.dumps(datos), encoding="utf-8")
    cfg = cargar_config(ruta)
    assert cfg.semanas_libre_adelante == 2
    guardar_config(replace(cfg, semanas_libre_adelante=9), ruta)  # de nuevo lo de siempre: la clave se va
    guardado = json.loads(ruta.read_text(encoding="utf-8"))
    assert "semanas_de_libre" not in guardado and "semanas_libre_adelante" not in guardado
    assert cargar_config(ruta).semanas_libre_adelante == 9


def test_opciones_del_resumen_de_la_semana(tmp_path: Path) -> None:
    config = cargar_config_desde_dict(_config_valida())
    assert (config.clave_resumen, config.resumen_por_mail, config.mail_resumen) == ("", True, "")
    ruta = tmp_path / "config.json"
    guardar_config(config, ruta)
    texto = ruta.read_text(encoding="utf-8")
    assert "clave_resumen" not in texto and "resumen_por_mail" not in texto and "mail_resumen" not in texto
    datos = {**_config_valida(), "clave_resumen": "pbkdf2:sha256:1$sal$hash", "resumen_por_mail": False,
             "mail_resumen": " duenia@gmail.com "}
    config = cargar_config_desde_dict(datos)
    assert (config.resumen_por_mail, config.mail_resumen) == (False, "duenia@gmail.com")
    guardar_config(config, ruta)
    assert cargar_config(ruta) == config
    for malo, texto in (({"resumen_por_mail": "sí"}, "true o false"), ({"mail_resumen": "no es mail"}, "un mail"),
                        ({"clave_resumen": 1234}, "borrá esa línea")):
        with pytest.raises(ConfigError, match=texto):
            cargar_config_desde_dict({**_config_valida(), **malo})
