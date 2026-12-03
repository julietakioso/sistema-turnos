"""Carga y validación del archivo de configuración (RNF2)."""

from __future__ import annotations

import json
import os
import tempfile
import unicodedata
from collections.abc import Sequence
from dataclasses import replace
from datetime import date, time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from turnos.modelos import ConfigSistema, DiaCerrado, Empleada, FranjaHoraria, HorarioLocal, clave_de_nombre

DIAS_SEMANA: dict[str, int] = {
    "lunes": 0,
    "martes": 1,
    "miercoles": 2,
    "jueves": 3,
    "viernes": 4,
    "sabado": 5,
    "domingo": 6,
}

NOMBRE_DIA_POR_INDICE: dict[int, str] = {v: k for k, v in DIAS_SEMANA.items()}
INTERVALO_SYNC_DEFECTO_SEG = 15
INTERVALO_SYNC_MIN_SEG = 10
INTERVALO_SYNC_MAX_SEG = 300
ULTIMO_TURNO_DEFECTO = "18:30"  # más tarde es sobreturno


class ConfigError(ValueError):
    """Error de validación en el archivo de configuración."""


# Nombres de config.example.json: mientras sigan, las empleadas no están cargadas de verdad.
NOMBRES_DE_EJEMPLO = frozenset({"empleadauno", "empleadados", "empleadatres"})


def empleadas_de_ejemplo(empleadas: Sequence[Empleada]) -> list[str]:
    """Nombres de empleadas que siguen como en config.example.json (EmpleadaUno, etc.)."""
    return [e.nombre for e in empleadas if clave_de_nombre(e.nombre) in NOMBRES_DE_EJEMPLO]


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


def _parsear_horario_local(valor: Any) -> dict[int, HorarioLocal | None] | None:
    """{"lunes": {"abre": "09:00", "cierra": "19:30", "ultimo_turno": "18:30"}, ..., "domingo": null}."""
    if valor is None:
        return None
    if not isinstance(valor, dict):
        raise ConfigError("horario_local debe ser un objeto con un horario por día (o null si ese día no abre).")
    horario: dict[int, HorarioLocal | None] = {i: None for i in range(7)}
    for dia, datos in valor.items():
        dia_norm = _normalizar_clave(str(dia))
        if dia_norm not in DIAS_SEMANA:
            raise ConfigError(f"Día inválido en horario_local: {dia}.")
        if datos is None:
            continue
        if not isinstance(datos, dict):
            raise ConfigError(f"horario_local.{dia} debe tener abre, cierra y ultimo_turno (o null si no abre).")
        contexto = f"horario_local.{dia}"
        try:
            horario[DIAS_SEMANA[dia_norm]] = HorarioLocal(
                _parsear_hora(datos.get("abre"), contexto), _parsear_hora(datos.get("cierra"), contexto),
                _parsear_hora(datos.get("ultimo_turno"), contexto))
        except ValueError as exc:
            raise ConfigError(f"{contexto}: {exc}") from exc
    if all(h is None for h in horario.values()):
        raise ConfigError("horario_local: el local tiene que abrir al menos un día.")
    return horario


def _parsear_dias_cerrados(valor: Any) -> tuple[DiaCerrado, ...]:
    if valor is None:
        return ()
    if not isinstance(valor, list):
        raise ConfigError("dias_cerrados debe ser una lista.")
    dias: list[DiaCerrado] = []
    for i, d in enumerate(valor):
        if not isinstance(d, dict):
            raise ConfigError(f"dias_cerrados[{i}] debe ser un objeto con desde, hasta y motivo.")
        try:
            dias.append(DiaCerrado(
                id=str(d.get("id") or f"d{i}"), desde=date.fromisoformat(str(d.get("desde"))),
                hasta=date.fromisoformat(str(d.get("hasta") or d.get("desde"))),
                motivo=str(d.get("motivo") or "").strip(), feriado=bool(d.get("feriado", True)),
                evento_google_id=(str(d["evento_google_id"]) if d.get("evento_google_id") else None)))
        except ValueError as exc:
            raise ConfigError(f"dias_cerrados[{i}]: {exc}") from exc
    return tuple(sorted(dias, key=lambda d: (d.desde, d.hasta)))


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

    semanas_raw = data.get("semanas_libre_adelante", 6)
    if isinstance(semanas_raw, bool) or not isinstance(semanas_raw, int):
        raise ConfigError("semanas_libre_adelante debe ser un número entero.")
    semanas = semanas_raw
    if not (1 <= semanas <= 12):
        raise ConfigError("semanas_libre_adelante debe estar entre 1 y 12.")

    intervalo_raw = data.get("intervalo_sync_segundos", INTERVALO_SYNC_DEFECTO_SEG)
    if isinstance(intervalo_raw, bool) or not isinstance(intervalo_raw, int):
        raise ConfigError("intervalo_sync_segundos debe ser un número entero.")
    intervalo_sync = intervalo_raw
    if not (INTERVALO_SYNC_MIN_SEG <= intervalo_sync <= INTERVALO_SYNC_MAX_SEG):
        raise ConfigError(
            f"intervalo_sync_segundos debe estar entre {INTERVALO_SYNC_MIN_SEG} y {INTERVALO_SYNC_MAX_SEG}."
        )

    ultimo_turno = _parsear_hora(data.get("ultimo_turno", ULTIMO_TURNO_DEFECTO), "ultimo_turno")
    horario_local = _parsear_horario_local(data.get("horario_local"))
    dias_cerrados = _parsear_dias_cerrados(data.get("dias_cerrados"))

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

        horarios: dict[int, tuple[FranjaHoraria, ...]] = {}
        for dia_str, franja_raw in horarios_raw.items():
            dia_norm = _normalizar_clave(str(dia_str))
            if dia_norm not in DIAS_SEMANA:
                raise ConfigError(f"Día de semana inválido '{dia_str}' para '{nombre}'.")
            dia_idx = DIAS_SEMANA[dia_norm]
            if dia_idx in horarios:
                raise ConfigError(f"Día '{dia_str}' repetido para '{nombre}'.")

            if isinstance(franja_raw, dict):
                franjas_lista_raw = [franja_raw]
            elif isinstance(franja_raw, list) and franja_raw:
                franjas_lista_raw = franja_raw
            else:
                raise ConfigError(
                    f"La franja de {nombre}.{dia_str} debe ser un objeto con 'inicio' y 'fin' o una lista de franjas."
                )

            franjas_dia: list[FranjaHoraria] = []
            for f_idx, item in enumerate(franjas_lista_raw):
                if not isinstance(item, dict) or "inicio" not in item or "fin" not in item:
                    raise ConfigError(
                        f"La franja {f_idx + 1} de {nombre}.{dia_str} debe incluir 'inicio' y 'fin'."
                    )
                inicio = _parsear_hora(item["inicio"], f"{nombre}.{dia_str}[{f_idx}].inicio")
                fin = _parsear_hora(item["fin"], f"{nombre}.{dia_str}[{f_idx}].fin")
                try:
                    franjas_dia.append(FranjaHoraria(inicio=inicio, fin=fin))
                except ValueError as exc:
                    raise ConfigError(f"Franja inválida en {nombre}.{dia_str}: {exc}") from exc

            franjas_dia.sort(key=lambda f: (f.inicio, f.fin))
            unidas_dia: list[FranjaHoraria] = [franjas_dia[0]]
            for curr in franjas_dia[1:]:
                prev = unidas_dia[-1]
                if curr.inicio < prev.fin:
                    raise ConfigError(
                        f"Franjas superpuestas en {nombre}.{dia_str}: "
                        f"{prev.inicio.strftime('%H:%M')}-{prev.fin.strftime('%H:%M')} y "
                        f"{curr.inicio.strftime('%H:%M')}-{curr.fin.strftime('%H:%M')}."
                    )
                if curr.inicio == prev.fin:
                    unidas_dia[-1] = FranjaHoraria(inicio=prev.inicio, fin=curr.fin)
                else:
                    unidas_dia.append(curr)
            horarios[dia_idx] = tuple(unidas_dia)

        anteriores_raw = emp.get("colores_anteriores", [])
        if not isinstance(anteriores_raw, list):
            raise ConfigError(f"colores_anteriores de '{nombre}' debe ser una lista.")
        nombres_viejos_raw = emp.get("nombres_anteriores", [])
        if not isinstance(nombres_viejos_raw, list):
            raise ConfigError(f"nombres_anteriores de '{nombre}' debe ser una lista.")
        try:
            empleadas.append(
                Empleada(
                    id=emp_id,
                    nombre=nombre,
                    color_id=color_id,
                    bloque_habitual_min=bloque_min,
                    horarios_por_dia=horarios,
                    colores_anteriores=tuple(str(x) for x in anteriores_raw),
                    nombres_anteriores=tuple(str(x) for x in nombres_viejos_raw),
                )
            )
        except ValueError as exc:
            raise ConfigError(str(exc)) from exc

    # Un color o un nombre anterior que hoy es el de alguna empleada deja de contar como anterior.
    actuales = {e.color_id for e in empleadas}
    nombres_actuales = {clave_de_nombre(e.nombre) for e in empleadas}
    empleadas = [
        replace(
            e,
            colores_anteriores=tuple(x for x in e.colores_anteriores if x not in actuales),
            nombres_anteriores=tuple(x for x in e.nombres_anteriores if clave_de_nombre(x) not in nombres_actuales),
        )
        for e in empleadas
    ]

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
        intervalo_sync_segundos=intervalo_sync,
        ultimo_turno=ultimo_turno,
        horario_local=horario_local,
        dias_cerrados=dias_cerrados,
    )


def config_a_dict(config: ConfigSistema) -> dict[str, Any]:
    """Serializa ConfigSistema a un diccionario JSON-compatible."""
    return {
        "zona_horaria": config.zona_horaria.key,
        "fecha_implementacion": config.fecha_implementacion.isoformat(),
        "modo_solo_lectura": config.modo_solo_lectura,
        "calendario_id": config.calendario_id,
        "hoja_sheets_id": config.hoja_sheets_id,
        "credenciales_path": config.credenciales_path,
        "password_local": config.password_local,
        "semanas_libre_adelante": config.semanas_libre_adelante,
        "intervalo_sync_segundos": config.intervalo_sync_segundos,
        "ultimo_turno": config.ultimo_turno.strftime("%H:%M"),
        **({"horario_local": {
            NOMBRE_DIA_POR_INDICE[i]: ({"abre": h.abre.strftime("%H:%M"), "cierra": h.cierra.strftime("%H:%M"),
                                        "ultimo_turno": h.ultimo_turno.strftime("%H:%M")} if h else None)
            for i, h in sorted(config.horario_local.items())
        }} if config.horario_local is not None else {}),
        "dias_cerrados": [
            {"id": d.id, "desde": d.desde.isoformat(), "hasta": d.hasta.isoformat(), "motivo": d.motivo,
             "feriado": d.feriado, **({"evento_google_id": d.evento_google_id} if d.evento_google_id else {})}
            for d in config.dias_cerrados
        ],
        "empleadas": [
            {
                "id": emp.id,
                "nombre": emp.nombre,
                "color_id": emp.color_id,
                "bloque_habitual_min": emp.bloque_habitual_min,
                "horarios_por_dia": {
                    NOMBRE_DIA_POR_INDICE[dia_idx]: (
                        {
                            "inicio": franjas[0].inicio.strftime("%H:%M"),
                            "fin": franjas[0].fin.strftime("%H:%M"),
                        }
                        if len(franjas) == 1
                        else [
                            {
                                "inicio": f.inicio.strftime("%H:%M"),
                                "fin": f.fin.strftime("%H:%M"),
                            }
                            for f in franjas
                        ]
                    )
                    for dia_idx, franjas in sorted(emp.horarios_por_dia.items())
                    if franjas
                },
                **({"colores_anteriores": list(emp.colores_anteriores)} if emp.colores_anteriores else {}),
                **({"nombres_anteriores": list(emp.nombres_anteriores)} if emp.nombres_anteriores else {}),
            }
            for emp in config.empleadas
        ],
    }


CLAVES_EMPLEADA = frozenset(
    {"id", "nombre", "color_id", "bloque_habitual_min", "horarios_por_dia", "colores_anteriores", "nombres_anteriores"}
)


def _mezclar(previo: dict[str, Any], nuevo: dict[str, Any], propias: frozenset[str] | set[str]) -> dict[str, Any]:
    """``nuevo`` con las claves de ``previo`` que el sistema no maneja, en el orden del archivo."""
    resultado = {k: nuevo[k] if k in nuevo else v for k, v in previo.items() if k in nuevo or k not in propias}
    for k, v in nuevo.items():
        resultado.setdefault(k, v)
    return resultado


def _conservar_claves_ajenas(data: dict[str, Any], path: Path) -> dict[str, Any]:
    """Lo que se haya agregado a mano en config.json y el sistema no usa (notas, etc.) queda como estaba."""
    try:
        previo = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return data
    if not isinstance(previo, dict):
        return data
    resultado = _mezclar(previo, data, set(data))
    previas = {
        str(e.get("id")): e for e in previo.get("empleadas") or [] if isinstance(e, dict)
    } if isinstance(previo.get("empleadas"), list) else {}
    resultado["empleadas"] = [
        _mezclar(previas.get(str(e["id"]), {}), e, CLAVES_EMPLEADA) for e in data["empleadas"]
    ]
    return resultado


def guardar_config(config: ConfigSistema, ruta: str | Path) -> None:
    """Valida y guarda la configuración en disco de forma atómica (por ejemplo al editar horarios en Nosotras)."""
    path = Path(ruta)
    data = _conservar_claves_ajenas(config_a_dict(config), path)
    cargar_config_desde_dict(data)
    contenido = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    tmp_path: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as fh:
            tmp_path = Path(fh.name)
            fh.write(contenido)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except OSError as exc:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise ConfigError(f"No se pudo guardar el archivo de configuración: {exc}") from exc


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
