"""Carga y validación del archivo de configuración (RNF2)."""

from __future__ import annotations

import json
import unicodedata
from datetime import date, time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from turnos.modelos import ConfigSistema, Empleada, FranjaHoraria

DIAS_SEMANA: dict[str, int] = {
    "lunes": 0,
    "martes": 1,
    "miercoles": 2,
    "jueves": 3,
    "viernes": 4,
    "sabado": 5,
    "domingo": 6,
}


class ConfigError(ValueError):
    """Error de validación en el archivo de configuración."""


def _normalizar_clave(texto: str) -> str:
    sin_tildes = "".join(
        c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn"
    )
    return " ".join(sin_tildes.lower().split())


def _parsear_hora(valor: Any, contexto: str) -> time:
    try:
        if not isinstance(valor, str):
            raise ValueError
        partes = valor.strip().split(":")
        if len(partes) != 2:
            raise ValueError
        return time(int(partes[0]), int(partes[1]))
    except Exception as exc:
        raise ConfigError(f"Hora inválida '{valor}' en {contexto} (usar formato HH:MM).") from exc


def cargar_config_desde_dict(data: dict[str, Any]) -> ConfigSistema:
    if not isinstance(data, dict):
        raise ConfigError("La configuración debe ser un objeto JSON.")

    try:
        tz = ZoneInfo(data["zona_horaria"])
    except Exception as exc:
        raise ConfigError(f"Zona horaria inválida: {data.get('zona_horaria')!r}.") from exc

    try:
        fecha_impl = date.fromisoformat(data["fecha_implementacion"])
    except Exception as exc:
        raise ConfigError(
            f"fecha_implementacion inválida: {data.get('fecha_implementacion')!r} (usar YYYY-MM-DD)."
        ) from exc

    try:
        semanas = int(data.get("semanas_libre_adelante", 6))
    except (TypeError, ValueError) as exc:
        raise ConfigError("semanas_libre_adelante debe ser un número entero.") from exc
    if not (1 <= semanas <= 12):
        raise ConfigError("semanas_libre_adelante debe estar entre 1 y 12.")

    empleadas_raw = data.get("empleadas")
    if not isinstance(empleadas_raw, list) or not empleadas_raw:
        raise ConfigError("La configuración debe definir al menos una empleada.")

    empleadas: list[Empleada] = []
    ids_vistos: set[int] = set()
    nombres_vistos: set[str] = set()
    colores_vistos: set[str] = set()

    for idx, emp in enumerate(empleadas_raw):
        if not isinstance(emp, dict):
            raise ConfigError(f"empleadas[{idx}] debe ser un objeto.")
        try:
            emp_id = int(emp["id"])
            nombre = str(emp["nombre"]).strip()
            color_id = str(emp["color_id"]).strip()
            bloque_min = int(emp["bloque_habitual_min"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ConfigError(f"Datos incompletos o inválidos en empleadas[{idx}].") from exc

        if emp_id in ids_vistos:
            raise ConfigError(f"ID de empleada duplicado: {emp_id}.")
        ids_vistos.add(emp_id)

        nombre_norm = _normalizar_clave(nombre)
        if nombre_norm in nombres_vistos:
            raise ConfigError(f"Nombre de empleada duplicado: '{nombre}'.")
        nombres_vistos.add(nombre_norm)

        if color_id in colores_vistos:
            raise ConfigError(f"color_id duplicado: '{color_id}' (cada empleada debe tener uno único).")
        colores_vistos.add(color_id)

        horarios_raw = emp.get("horarios_por_dia", {})
        if not isinstance(horarios_raw, dict) or not horarios_raw:
            raise ConfigError(f"La empleada '{nombre}' debe tener horarios_por_dia.")

        horarios: dict[int, FranjaHoraria] = {}
        for dia_str, franja_raw in horarios_raw.items():
            dia_norm = _normalizar_clave(str(dia_str))
            if dia_norm not in DIAS_SEMANA:
                raise ConfigError(f"Día de semana inválido '{dia_str}' para '{nombre}'.")
            dia_idx = DIAS_SEMANA[dia_norm]
            if dia_idx in horarios:
                raise ConfigError(f"Día '{dia_str}' repetido para '{nombre}'.")
            if not isinstance(franja_raw, dict) or "inicio" not in franja_raw or "fin" not in franja_raw:
                raise ConfigError(
                    f"La franja de {nombre}.{dia_str} debe incluir 'inicio' y 'fin'."
                )
            inicio = _parsear_hora(franja_raw["inicio"], f"{nombre}.{dia_str}.inicio")
            fin = _parsear_hora(franja_raw["fin"], f"{nombre}.{dia_str}.fin")
            try:
                horarios[dia_idx] = FranjaHoraria(inicio=inicio, fin=fin)
            except ValueError as exc:
                raise ConfigError(f"Franja inválida en {nombre}.{dia_str}: {exc}") from exc

        try:
            empleadas.append(
                Empleada(
                    id=emp_id,
                    nombre=nombre,
                    color_id=color_id,
                    bloque_habitual_min=bloque_min,
                    horarios_por_dia=horarios,
                )
            )
        except ValueError as exc:
            raise ConfigError(str(exc)) from exc

    return ConfigSistema(
        zona_horaria=tz,
        fecha_implementacion=fecha_impl,
        modo_solo_lectura=bool(data.get("modo_solo_lectura", True)),
        calendario_id=str(data.get("calendario_id", "")).strip(),
        hoja_sheets_id=str(data.get("hoja_sheets_id", "")).strip(),
        credenciales_path=str(data.get("credenciales_path", "")).strip(),
        password_local=str(data.get("password_local", "")),
        semanas_libre_adelante=semanas,
        empleadas=tuple(empleadas),
    )


def cargar_config(ruta: str | Path) -> ConfigSistema:
    path = Path(ruta)
    if not path.exists():
        raise ConfigError(f"No se encontró el archivo de configuración: {path}")
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"El archivo de configuración no es un JSON válido: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"No se pudo leer el archivo de configuración: {exc}") from exc
    return cargar_config_desde_dict(data)
