"""Carga y validación del archivo de configuración (RNF2)."""

from __future__ import annotations

import json
import os
import re
import tempfile
import unicodedata
from collections.abc import Sequence
from dataclasses import replace
from datetime import date, time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from turnos.modelos import (
    DESCUENTO_VOLVER,
    MAX_DESCUENTO,
    MAX_MENSAJE_RECORDATORIO,
    MAX_REGALO,
    MENSAJE_CUMPLE,
    MENSAJE_RECORDATORIO,
    MENSAJE_VOLVER,
    REGALO_CUMPLE,
    CambioDeHorario,
    ConfigSistema,
    DiaCerrado,
    DiaEspecial,
    Empleada,
    FranjaHoraria,
    HorarioLocal,
    clave_de_nombre,
)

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
# Los LIBRE van desde hoy hasta dentro de 2 meses: 9 semanas cubren dos meses enteros. No se elige en la
# pantalla; ``"semanas_de_libre"`` en config.json solo hace falta para pruebas (por ejemplo, menos LIBRE).
SEMANAS_DE_LIBRE = 9
# Claves que el sistema ya no usa: se ignoran y se sacan del archivo la próxima vez que se guarda.
# ``semanas_libre_adelante`` era la de antes (6 en config.example.json); ahora son siempre 2 meses.
CLAVES_RETIRADAS = frozenset({"semanas_libre_adelante"})
# Claves del sistema que se escriben solo si no tienen el valor de siempre: si no están, se borran del archivo.
CLAVES_OPCIONALES = frozenset({"semanas_de_libre", "mensaje_recordatorio", "descuento_volver", "mensaje_volver",
                               "regalo_cumple", "mensaje_cumple", "clave_resumen", "resumen_por_mail",
                               "mail_resumen", "sin_color_de", "sin_color_hasta"})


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
                evento_google_id=(str(d["evento_google_id"]) if d.get("evento_google_id") else None),
                empleada_id=_id_opcional(d.get("empleada_id"))))
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"dias_cerrados[{i}]: {exc}") from exc
    return tuple(sorted(dias, key=lambda d: (d.desde, d.hasta)))


def _id_opcional(valor: Any) -> int | None:
    if valor is None:
        return None
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ValueError("empleada_id debe ser el número de una empleada.")
    return valor


def _parsear_semana(nombre: str, horarios_raw: Any, contexto: str) -> dict[int, tuple[FranjaHoraria, ...]]:
    """{"lunes": {"inicio": "09:00", "fin": "13:00"}, "martes": [{...}, {...}]} → franjas por día (0 = lunes)."""
    if not isinstance(horarios_raw, dict) or not horarios_raw:
        raise ConfigError(f"La empleada '{nombre}' debe tener {contexto}.")
    horarios: dict[int, tuple[FranjaHoraria, ...]] = {}
    for dia_str, franja_raw in horarios_raw.items():
        dia_norm = _normalizar_clave(str(dia_str))
        if dia_norm not in DIAS_SEMANA:
            raise ConfigError(f"Día de semana inválido '{dia_str}' para '{nombre}'.")
        dia_idx = DIAS_SEMANA[dia_norm]
        if dia_idx in horarios:
            raise ConfigError(f"Día '{dia_str}' repetido para '{nombre}'.")
        horarios[dia_idx] = _parsear_franjas(nombre, franja_raw, f"{nombre}.{dia_str}")
    return horarios


def _parsear_franjas(nombre: str, franja_raw: Any, contexto: str) -> tuple[FranjaHoraria, ...]:
    if isinstance(franja_raw, dict):
        franjas_lista_raw = [franja_raw]
    elif isinstance(franja_raw, list) and franja_raw:
        franjas_lista_raw = franja_raw
    else:
        raise ConfigError(
            f"La franja de {contexto} debe ser un objeto con 'inicio' y 'fin' o una lista de franjas."
        )
    franjas_dia: list[FranjaHoraria] = []
    for f_idx, item in enumerate(franjas_lista_raw):
        if not isinstance(item, dict) or "inicio" not in item or "fin" not in item:
            raise ConfigError(f"La franja {f_idx + 1} de {contexto} debe incluir 'inicio' y 'fin'.")
        inicio = _parsear_hora(item["inicio"], f"{contexto}[{f_idx}].inicio")
        fin = _parsear_hora(item["fin"], f"{contexto}[{f_idx}].fin")
        try:
            franjas_dia.append(FranjaHoraria(inicio=inicio, fin=fin))
        except ValueError as exc:
            raise ConfigError(f"Franja inválida en {contexto}: {exc}") from exc
    franjas_dia.sort(key=lambda f: (f.inicio, f.fin))
    unidas_dia: list[FranjaHoraria] = [franjas_dia[0]]
    for curr in franjas_dia[1:]:
        prev = unidas_dia[-1]
        if curr.inicio < prev.fin:
            raise ConfigError(
                f"Franjas superpuestas en {contexto}: "
                f"{prev.inicio.strftime('%H:%M')}-{prev.fin.strftime('%H:%M')} y "
                f"{curr.inicio.strftime('%H:%M')}-{curr.fin.strftime('%H:%M')}."
            )
        if curr.inicio == prev.fin:
            unidas_dia[-1] = FranjaHoraria(inicio=prev.inicio, fin=curr.fin)
        else:
            unidas_dia.append(curr)
    return tuple(unidas_dia)


def _parsear_cambios(nombre: str, valor: Any) -> tuple[CambioDeHorario, ...]:
    """[{"desde": "2026-12-21", "horarios_por_dia": {...}}]: su horario nuevo desde esa fecha."""
    if valor is None:
        return ()
    if not isinstance(valor, list):
        raise ConfigError(f"cambios_de_horario de '{nombre}' debe ser una lista.")
    cambios = []
    for i, c in enumerate(valor):
        if not isinstance(c, dict):
            raise ConfigError(f"cambios_de_horario[{i}] de '{nombre}' debe tener desde y horarios_por_dia.")
        try:
            desde = date.fromisoformat(str(c.get("desde")))
            hasta = date.fromisoformat(str(c["hasta"])) if c.get("hasta") else None
        except ValueError as exc:
            raise ConfigError(f"cambios_de_horario[{i}] de '{nombre}': fecha inválida (usar YYYY-MM-DD).") from exc
        cambios.append(CambioDeHorario(desde, _parsear_semana(nombre, c.get("horarios_por_dia"),
                                                              f"horarios_por_dia desde el {desde.isoformat()}"), hasta))
    return tuple(cambios)


def _parsear_especiales(nombre: str, valor: Any) -> tuple[DiaEspecial, ...]:
    """[{"fecha": "2026-12-24", "franjas": [{"inicio": "09:00", "fin": "14:00"}], "motivo": "Nochebuena"}]."""
    if valor is None:
        return ()
    if not isinstance(valor, list):
        raise ConfigError(f"dias_especiales de '{nombre}' debe ser una lista.")
    dias = []
    for i, d in enumerate(valor):
        if not isinstance(d, dict):
            raise ConfigError(f"dias_especiales[{i}] de '{nombre}' debe tener fecha y franjas.")
        try:
            fecha = date.fromisoformat(str(d.get("fecha")))
        except ValueError as exc:
            raise ConfigError(f"dias_especiales[{i}] de '{nombre}': fecha inválida (usar YYYY-MM-DD).") from exc
        franjas = _parsear_franjas(nombre, d.get("franjas"), f"{nombre} el {fecha.isoformat()}")
        dias.append(DiaEspecial(fecha, franjas, str(d.get("motivo") or "").strip()))
    return tuple(dias)


def _semana_a_dict(horarios: Any) -> dict[str, Any]:
    return {
        NOMBRE_DIA_POR_INDICE[dia_idx]: _franjas_a_json(franjas)
        for dia_idx, franjas in sorted(horarios.items())
        if franjas
    }


def _franjas_a_json(franjas: Any) -> Any:
    lista = [{"inicio": f.inicio.strftime("%H:%M"), "fin": f.fin.strftime("%H:%M")} for f in franjas]
    return lista[0] if len(lista) == 1 else lista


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

    semanas_raw = data.get("semanas_de_libre", SEMANAS_DE_LIBRE)
    if isinstance(semanas_raw, bool) or not isinstance(semanas_raw, int):
        raise ConfigError("semanas_de_libre debe ser un número entero.")
    semanas = semanas_raw
    if not (1 <= semanas <= 12):
        raise ConfigError("semanas_de_libre debe estar entre 1 y 12.")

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
    mensaje = data.get("mensaje_recordatorio", MENSAJE_RECORDATORIO)
    if not isinstance(mensaje, str) or not mensaje.strip() or len(mensaje) > MAX_MENSAJE_RECORDATORIO:
        raise ConfigError(f"mensaje_recordatorio debe ser un texto de 1 a {MAX_MENSAJE_RECORDATORIO} letras.")
    descuento_volver = data.get("descuento_volver", DESCUENTO_VOLVER)
    if not isinstance(descuento_volver, str) or not descuento_volver.strip() or len(descuento_volver) > MAX_DESCUENTO:
        raise ConfigError(f"descuento_volver debe ser un texto de 1 a {MAX_DESCUENTO} letras (por ejemplo «10%»).")
    mensaje_volver = data.get("mensaje_volver", MENSAJE_VOLVER)
    if (not isinstance(mensaje_volver, str) or not mensaje_volver.strip()
            or len(mensaje_volver) > MAX_MENSAJE_RECORDATORIO):
        raise ConfigError(f"mensaje_volver debe ser un texto de 1 a {MAX_MENSAJE_RECORDATORIO} letras.")
    regalo_cumple = data.get("regalo_cumple", REGALO_CUMPLE)
    if not isinstance(regalo_cumple, str) or not regalo_cumple.strip() or len(regalo_cumple) > MAX_REGALO:
        raise ConfigError(f"regalo_cumple debe ser un texto de 1 a {MAX_REGALO} letras.")
    mensaje_cumple = data.get("mensaje_cumple", MENSAJE_CUMPLE)
    if (not isinstance(mensaje_cumple, str) or not mensaje_cumple.strip()
            or len(mensaje_cumple) > MAX_MENSAJE_RECORDATORIO):
        raise ConfigError(f"mensaje_cumple debe ser un texto de 1 a {MAX_MENSAJE_RECORDATORIO} letras.")
    clave_resumen = data.get("clave_resumen", "")
    if not isinstance(clave_resumen, str):
        raise ConfigError("clave_resumen no es válida: borrá esa línea y creá la contraseña del resumen de nuevo.")
    resumen_por_mail = data.get("resumen_por_mail", True)
    if not isinstance(resumen_por_mail, bool):
        raise ConfigError("resumen_por_mail debe ser true o false.")
    mail_resumen = data.get("mail_resumen", "")
    if not isinstance(mail_resumen, str) or (mail_resumen.strip() and not es_mail(mail_resumen)):
        raise ConfigError("mail_resumen debe ser un mail (por ejemplo, alguien@gmail.com) o estar vacío.")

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

        horarios = _parsear_semana(nombre, emp.get("horarios_por_dia", {}), "horarios_por_dia")
        cambios = _parsear_cambios(nombre, emp.get("cambios_de_horario"))
        especiales = _parsear_especiales(nombre, emp.get("dias_especiales"))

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
                    cambios_de_horario=cambios,
                    dias_especiales=especiales,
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

    sin_color_de, sin_color_hasta = _parsear_sin_color(data, empleadas)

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
        mensaje_recordatorio=mensaje,
        descuento_volver=descuento_volver,
        mensaje_volver=mensaje_volver,
        regalo_cumple=regalo_cumple,
        mensaje_cumple=mensaje_cumple,
        clave_resumen=clave_resumen,
        resumen_por_mail=resumen_por_mail,
        mail_resumen=mail_resumen.strip(),
        sin_color_de=sin_color_de,
        sin_color_hasta=sin_color_hasta,
    )


def _parsear_sin_color(data: dict[str, Any], empleadas: list[Empleada]) -> tuple[str, date | None]:
    """«sin_color_de» (nombre de una empleada) y «sin_color_hasta» (AAAA-MM-DD): van juntos o no va ninguno."""
    nombre = data.get("sin_color_de") or ""
    hasta = data.get("sin_color_hasta") or ""
    if not nombre and not hasta:
        return "", None
    if not isinstance(nombre, str) or not isinstance(hasta, str) or not nombre.strip() or not hasta.strip():
        raise ConfigError("sin_color_de (nombre de una empleada) y sin_color_hasta (AAAA-MM-DD) van juntos.")
    if clave_de_nombre(nombre) not in {clave_de_nombre(e.nombre) for e in empleadas}:
        raise ConfigError(f"sin_color_de: no hay una empleada que se llame {nombre!r}.")
    try:
        fecha = date.fromisoformat(hasta.strip())
    except ValueError as exc:
        raise ConfigError(f"sin_color_hasta inválida: {hasta!r} (usar AAAA-MM-DD).") from exc
    return nombre.strip(), fecha


def es_mail(texto: str) -> bool:
    """Algo@algo.algo, sin espacios."""
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", texto.strip()))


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
        **({"semanas_de_libre": config.semanas_libre_adelante}
           if config.semanas_libre_adelante != SEMANAS_DE_LIBRE else {}),
        **({"mensaje_recordatorio": config.mensaje_recordatorio}
           if config.mensaje_recordatorio != MENSAJE_RECORDATORIO else {}),
        **({"descuento_volver": config.descuento_volver} if config.descuento_volver != DESCUENTO_VOLVER else {}),
        **({"mensaje_volver": config.mensaje_volver} if config.mensaje_volver != MENSAJE_VOLVER else {}),
        **({"regalo_cumple": config.regalo_cumple} if config.regalo_cumple != REGALO_CUMPLE else {}),
        **({"mensaje_cumple": config.mensaje_cumple} if config.mensaje_cumple != MENSAJE_CUMPLE else {}),
        **({"sin_color_de": config.sin_color_de, "sin_color_hasta": config.sin_color_hasta.isoformat()}
           if config.sin_color_de and config.sin_color_hasta else {}),
        **({"clave_resumen": config.clave_resumen} if config.clave_resumen else {}),
        **({"resumen_por_mail": False} if not config.resumen_por_mail else {}),
        **({"mail_resumen": config.mail_resumen} if config.mail_resumen else {}),
        "intervalo_sync_segundos": config.intervalo_sync_segundos,
        "ultimo_turno": config.ultimo_turno.strftime("%H:%M"),
        **({"horario_local": {
            NOMBRE_DIA_POR_INDICE[i]: ({"abre": h.abre.strftime("%H:%M"), "cierra": h.cierra.strftime("%H:%M"),
                                        "ultimo_turno": h.ultimo_turno.strftime("%H:%M")} if h else None)
            for i, h in sorted(config.horario_local.items())
        }} if config.horario_local is not None else {}),
        "dias_cerrados": [
            {"id": d.id, "desde": d.desde.isoformat(), "hasta": d.hasta.isoformat(), "motivo": d.motivo,
             "feriado": d.feriado, **({"evento_google_id": d.evento_google_id} if d.evento_google_id else {}),
             **({"empleada_id": d.empleada_id} if d.empleada_id is not None else {})}
            for d in config.dias_cerrados
        ],
        "empleadas": [
            {
                "id": emp.id,
                "nombre": emp.nombre,
                "color_id": emp.color_id,
                "bloque_habitual_min": emp.bloque_habitual_min,
                "horarios_por_dia": _semana_a_dict(emp.horarios_por_dia),
                **({"colores_anteriores": list(emp.colores_anteriores)} if emp.colores_anteriores else {}),
                **({"nombres_anteriores": list(emp.nombres_anteriores)} if emp.nombres_anteriores else {}),
                **({"cambios_de_horario": [
                    {"desde": c.desde.isoformat(), **({"hasta": c.hasta.isoformat()} if c.hasta else {}),
                     "horarios_por_dia": _semana_a_dict(c.horarios_por_dia)}
                    for c in emp.cambios_de_horario
                ]} if emp.cambios_de_horario else {}),
                **({"dias_especiales": [
                    {"fecha": d.fecha.isoformat(), "franjas": [
                        {"inicio": f.inicio.strftime("%H:%M"), "fin": f.fin.strftime("%H:%M")} for f in d.franjas],
                     **({"motivo": d.motivo} if d.motivo else {})}
                    for d in emp.dias_especiales
                ]} if emp.dias_especiales else {}),
            }
            for emp in config.empleadas
        ],
    }


CLAVES_EMPLEADA = frozenset(
    {"id", "nombre", "color_id", "bloque_habitual_min", "horarios_por_dia", "colores_anteriores", "nombres_anteriores",
     "cambios_de_horario", "dias_especiales"}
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
    resultado = _mezclar(previo, data, set(data) | CLAVES_OPCIONALES)
    resultado = {k: v for k, v in resultado.items() if k not in CLAVES_RETIRADAS}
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
