"""Normalización de títulos, detección de LIBRE/bloqueos y verificación (RF14-RF18)."""

from __future__ import annotations

import heapq
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from enum import Enum
from functools import lru_cache

from turnos.modelos import Clienta, Empleada, MotivoVerificacion
from turnos.telefonos import buscar_duplicado_telefono, extraer_telefono_de_texto


# Palabras de un nombre que van en minúscula ("Maria de la Fuente").
PARTICULAS_DE_NOMBRE = frozenset({"de", "del", "la", "las", "los", "y", "da", "das", "do", "dos", "di", "van", "von"})


class TipoEventoCalendar(str, Enum):
    LIBRE = "libre"
    BLOQUEO = "bloqueo"
    TURNO = "turno"


@dataclass(frozen=True)
class ResultadoInterpretacion:
    tipo: TipoEventoCalendar
    titulo_original: str
    empleada: Empleada | None = None
    empleada_conflicto: Empleada | None = None  # Segunda empleada si color != título (RF17)
    nombre_clienta_detectado: str | None = None
    servicio: str | None = None
    telefono_extraido: str | None = None
    clienta_exacta: Clienta | None = None
    clientas_sugeridas: tuple[Clienta, ...] = field(default_factory=tuple)
    clienta_por_telefono: Clienta | None = None
    titulo_normalizado: str | None = None
    color_id_esperado: str | None = None
    requiere_normalizar_calendar: bool = False
    motivos_verificacion: tuple[MotivoVerificacion, ...] = field(default_factory=tuple)
    motivo_bloqueo: str | None = None
    nombre_sugerido: str | None = None
    apellido_sugerido: str | None = None
    texto_previo: str | None = None  # «viole», «suegra» antes del nombre de una clienta cargada (sugerida)

    @property
    def requiere_verificacion(self) -> bool:
        return len(self.motivos_verificacion) > 0


@lru_cache(maxsize=65536)  # cada pasada compara los títulos con todas las clientas: los nombres se repiten
def normalizar_texto_busqueda(texto: str) -> str:
    """Quita tildes, pasa a minúsculas y colapsa espacios para comparar nombres."""
    sin_tildes = "".join(
        c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn"
    )
    return " ".join(sin_tildes.lower().split())


def separar_texto_previo(nombre: str, clientas: Sequence[Clienta]) -> tuple[str, Clienta] | None:
    """«viole vero Rossi» -> («viole», Vero Rossi): el título termina con el nombre completo de una clienta de la
    lista y antes trae un texto libre (un nombre, «suegra», «hermana de»). Puede ser un turno que pidió ella para
    otra persona. Sin texto antes, o con dos clientas que se llaman igual, no hay nada."""
    palabras = nombre.split()
    claves = [normalizar_texto_busqueda(p) for p in palabras]
    mejor: tuple[int, Clienta] | None = None
    repetida = False
    for clienta in clientas:
        completo = normalizar_texto_busqueda(clienta.nombre_completo).split()
        n = len(completo)
        if n < 2 or n >= len(palabras) or claves[-n:] != completo:
            continue
        if mejor is not None and n == mejor[0] and clienta.id != mejor[1].id:
            repetida = True
        elif mejor is None or n > mejor[0]:
            mejor, repetida = (n, clienta), False
    if mejor is None or repetida:
        return None
    return " ".join(palabras[: len(palabras) - mejor[0]]), mejor[1]


def clienta_que_lo_pidio(interp: ResultadoInterpretacion) -> Clienta | None:
    """«viole Vero Rossi»: la clienta del final, que pidió el turno para otra persona (si el título la trae así)."""
    return interp.clientas_sugeridas[0] if interp.texto_previo and interp.clientas_sugeridas else None


def es_titulo_libre(
    titulo: str,
    empleadas: Sequence[Empleada] = (),
) -> bool:
    """Reconoce 'LIBRE', 'Turno libre' y variantes como 'LIBRE - Empleada' (RF10)."""
    norm = normalizar_texto_busqueda(titulo)
    if norm in {"libre", "turno libre"}:
        return True
    if empleadas and re.search(r"[-–—]", titulo):
        partes = [p.strip() for p in re.split(r"\s*[-–—]\s*", titulo.strip()) if p.strip()]
        if (
            len(partes) == 2
            and normalizar_texto_busqueda(partes[0]) in {"libre", "turno libre"}
            and _buscar_empleada_por_nombre(partes[1], empleadas) is not None
        ):
            return True
    return False


def formatear_titulo_estandar(
    nombre_clienta: str,
    empleada_nombre: str,
    servicio: str | None = None,
) -> str:
    """Genera el título estándar (RF14): 'Nombre Apellido - [Servicio - ]Empleada'."""
    clienta_limpia = " ".join(nombre_clienta.split())
    emp_limpia = " ".join(empleada_nombre.split())
    servicio_limpio = " ".join(servicio.split()) if servicio else ""
    if servicio_limpio:
        return f"{clienta_limpia} - {servicio_limpio} - {emp_limpia}"
    return f"{clienta_limpia} - {emp_limpia}"


def separar_nombre_apellido(nombre_completo: str) -> tuple[str, str, bool]:
    """Separa un nombre completo en (nombre, apellido, es_ambiguo) (RF18).

    - 2 palabras: separación clara (es_ambiguo=False).
    - 1 palabra o 3+ palabras: devuelve la mejor separación inicial y marca es_ambiguo=True.
    """
    palabras = [p for p in nombre_completo.strip().split() if p]
    if not palabras:
        return "", "", True
    if len(palabras) == 1:
        return palabras[0], "", True
    if len(palabras) == 2:
        return palabras[0], palabras[1], False
    if len(palabras) == 3:
        return palabras[0], " ".join(palabras[1:]), True
    return " ".join(palabras[:2]), " ".join(palabras[2:]), True


def separar_observacion(texto: str, clientas: Sequence[Clienta] = ()) -> tuple[str, str, Clienta | None]:
    """Separa a la clienta de una observación escrita a continuación, sin guion («Jorgelina Lopez manos»).

    Devuelve (nombre, observación, clienta de la lista o None). Se reconoce la observación:
    - si el principio es justo el nombre de una clienta de la lista: lo que sigue es la observación;
    - si el nombre viene con mayúscula (al menos dos palabras, como «Jorgelina Lopez» o «María del Carmen») y lo
      que sigue, todo en minúscula («manos»).
    Si no se puede saber (por ejemplo «Jorgelina lopez manos» y no está en la lista), todo es el nombre.
    Es solo para proponer: lo confirma una persona en Verificación.
    """
    palabras = texto.split()
    for k in range(len(palabras), 1, -1):  # primero el nombre más largo: «Ana Ruiz Gómez» antes que «Ana Ruiz»
        clave = normalizar_texto_busqueda(" ".join(palabras[:k]))
        iguales = [c for c in clientas if normalizar_texto_busqueda(c.nombre_completo) == clave]
        if iguales:
            resto = " ".join(palabras[k:]) if _con_letras(palabras[k:]) else ""
            return " ".join(palabras[:k]), resto, iguales[0] if len(iguales) == 1 else None
    i, mayusculas = 0, 0
    while i < len(palabras):
        if palabras[i][:1].isupper():
            i, mayusculas = i + 1, mayusculas + 1
            continue
        j = i
        while j < len(palabras) and palabras[j].lower() in PARTICULAS_DE_NOMBRE:
            j += 1
        if i > 0 and j > i and j < len(palabras) and palabras[j][:1].isupper():
            i = j  # «del» en «María del Carmen»: sigue el nombre
            continue
        break
    if (mayusculas >= 2 and 0 < i < len(palabras) and not any(p[:1].isupper() for p in palabras[i:])
            and _con_letras(palabras[i:])):
        return " ".join(palabras[:i]), " ".join(palabras[i:]), None
    return " ".join(palabras), "", None


def _con_letras(palabras: Sequence[str]) -> bool:
    """Una observación tiene alguna palabra («manos»); solo números es otra cosa (por ejemplo un teléfono)."""
    return any(c.isalpha() for p in palabras for c in p)


_NUMERO_SUELTO = re.compile(r"[(+]*\d[\d\s().-]*\d")


def separar_numero(texto: str) -> tuple[str, str]:
    """Separa del nombre un número que no se pudo leer como teléfono («15 4445 5676», sin característica).

    Devuelve (texto sin el número, el número como estaba escrito). Solo si tiene 6 cifras o más.
    """
    for m in sorted(_NUMERO_SUELTO.finditer(texto), key=lambda m: -len(re.sub(r"\D", "", m.group()))):
        if len(re.sub(r"\D", "", m.group())) >= 6:
            resto = " ".join((texto[:m.start()] + " " + texto[m.end():]).split())
            return resto, " ".join(m.group().split())
    return texto, ""


def _puntaje(ratio: float, solapamiento: float | None) -> float:
    """Cuánto se parecen dos nombres: las letras (``ratio`` de difflib) y las palabras en común."""
    return ratio if solapamiento is None else max(ratio, 0.55 * ratio + 0.45 * solapamiento)


def _cota_por_largo(a: str, b: str) -> float:
    """``SequenceMatcher.real_quick_ratio`` sin armar el comparador: el ``ratio`` no puede pasar de esto."""
    return 2.0 * min(len(a), len(b)) / (len(a) + len(b)) if a or b else 1.0


@lru_cache(maxsize=65536)
def _letras(texto: str) -> Counter[str]:
    return Counter(texto)


def _cota_por_letras(a: str, b: str) -> float:
    """``SequenceMatcher.quick_ratio`` (las letras en común, sin importar el orden), contando las letras de cada
    nombre una sola vez: tampoco baja del ``ratio``."""
    letras_b = _letras(b)
    iguales = sum(min(n, letras_b[letra]) for letra, n in _letras(a).items())
    return 2.0 * iguales / (len(a) + len(b)) if a or b else 1.0


def buscar_clientas_parecidas(
    nombre_buscado: str,
    clientas: Sequence[Clienta],
    limite: int = 5,
    umbral_minimo: float = 0.45,
) -> tuple[Clienta | None, tuple[Clienta, ...]]:
    """Busca coincidencia exacta (sin mayúsculas ni tildes) y contactos parecidos (RF16).

    Si existen dos o más clientas homónimas exactas, devuelve clienta_exacta=None
    y todas las coincidencias exactas primero en clientas_sugeridas para verificación manual.
    """
    objetivo = normalizar_texto_busqueda(nombre_buscado)
    if not objetivo:
        return None, ()

    # Con una exacta no hacen falta las parecidas (comparar con todas es lo que más tarda: la sincronización lo
    # hace con cada turno en cada pasada).
    exactas = [c for c in clientas if normalizar_texto_busqueda(c.nombre_completo) == objetivo]
    if len(exactas) == 1:
        return exactas[0], (exactas[0],)
    if len(exactas) > 1:
        return None, tuple(exactas[:limite])

    puntuadas: list[tuple[float, Clienta]] = []
    mejores: list[float] = []  # los `limite` mejores puntajes hasta ahora: lo que no llega a ellos no entra
    tokens_objetivo = set(objetivo.split())
    for clienta in clientas:
        candidato = normalizar_texto_busqueda(clienta.nombre_completo)
        tokens_cand = set(candidato.split())
        solapamiento = (len(tokens_objetivo & tokens_cand) / max(len(tokens_objetivo), len(tokens_cand))
                        if tokens_objetivo and tokens_cand else None)
        piso = max(umbral_minimo, mejores[0]) if 0 < limite <= len(mejores) else umbral_minimo
        # Primero las cotas de difflib (que no bajan del parecido real): si ni así llega, no se calcula.
        if _puntaje(_cota_por_largo(objetivo, candidato), solapamiento) < piso:
            continue
        if _puntaje(_cota_por_letras(objetivo, candidato), solapamiento) < piso:
            continue
        puntaje = _puntaje(SequenceMatcher(None, objetivo, candidato).ratio(), solapamiento)
        if puntaje >= umbral_minimo:
            puntuadas.append((puntaje, clienta))
            if len(mejores) < limite:
                heapq.heappush(mejores, puntaje)
            elif limite > 0 and puntaje > mejores[0]:
                heapq.heapreplace(mejores, puntaje)

    puntuadas.sort(key=lambda item: (-item[0], normalizar_texto_busqueda(item[1].nombre_completo)))
    return None, tuple(c for _, c in puntuadas[:limite])


def _buscar_empleada_por_nombre(
    texto: str, empleadas: Sequence[Empleada]
) -> Empleada | None:
    norm = normalizar_texto_busqueda(texto)
    for emp in empleadas:
        if normalizar_texto_busqueda(emp.nombre) == norm:
            return emp
    for emp in empleadas:  # títulos que todavía dicen un nombre que la empleada tuvo antes
        if any(normalizar_texto_busqueda(viejo) == norm for viejo in emp.nombres_anteriores):
            return emp
    return None


def _buscar_empleada_parecida(
    texto: str, empleadas: Sequence[Empleada]
) -> Empleada | None:
    """Detecta apodos o typos cercanos al nombre de una empleada (ej. 'Juli' -> 'Julieta')."""
    norm = normalizar_texto_busqueda(texto)
    if not norm or " " in norm:
        return None
    for emp in empleadas:
        emp_norm = normalizar_texto_busqueda(emp.nombre)
        if norm == emp_norm:
            return emp
        if len(norm) >= 3 and (emp_norm.startswith(norm) or norm.startswith(emp_norm)):
            return emp
        if len(norm) >= 3 and SequenceMatcher(None, norm, emp_norm).ratio() >= 0.78:
            return emp
    return None


def _buscar_empleada_por_color(
    color_id: str | None, empleadas: Sequence[Empleada]
) -> Empleada | None:
    if not color_id:
        return None
    color_limpio = str(color_id).strip()
    for emp in empleadas:
        if emp.color_id == color_limpio:
            return emp
    for emp in empleadas:  # turnos cargados con un color que la empleada tuvo antes (RF17)
        if color_limpio in emp.colores_anteriores:
            return emp
    return None


_PREFIJOS_BLOQUEO_GLOBAL = ("cerrado", "feriado")
_PREFIJOS_BLOQUEO_EMPLEADA = ("no disponible", "franco", "vacaciones")


def detectar_bloqueo_titulo(
    titulo: str,
    color_id: str | None,
    empleadas: Sequence[Empleada],
) -> tuple[bool, Empleada | None, str | None, MotivoVerificacion | None, Empleada | None]:
    """Detecta bloqueos cargados por convención en Google Calendar (RF10).

    - Solo 'CERRADO' / 'FERIADO' generan bloqueo global de todo el local (empleada=None).
    - 'FRANCO', 'NO DISPONIBLE' y 'VACACIONES' requieren una empleada identificable sin
      conflicto; si no puede determinarse, se deriva a verificación para nunca cerrar
      por error todo el local.

    Devuelve: (es_bloqueo, empleada, motivo_texto, motivo_verificacion, empleada_conflicto).
    """
    norm = normalizar_texto_busqueda(titulo)
    if not norm:
        return False, None, None, None, None

    # Bloqueos globales del local: 'CERRADO', 'CERRADO - ...', 'Cerrado por inventario', 'FERIADO...'
    primera_palabra = norm.split()[0]
    if primera_palabra in _PREFIJOS_BLOQUEO_GLOBAL:
        return True, None, titulo.strip(), None, None

    partes = [p.strip() for p in re.split(r"\s*[-–—]\s*", titulo.strip()) if p.strip()]
    if not partes:
        return False, None, None, None, None

    primera_norm = normalizar_texto_busqueda(partes[0])
    if primera_norm in _PREFIJOS_BLOQUEO_EMPLEADA:
        emp_titulo: Empleada | None = None
        for parte in partes[1:]:
            emp = _buscar_empleada_por_nombre(parte, empleadas)
            if emp is not None:
                emp_titulo = emp
                break
        emp_color = _buscar_empleada_por_color(color_id, empleadas)

        if emp_titulo is not None and emp_color is not None and emp_titulo.id != emp_color.id:
            return True, emp_color, titulo.strip(), MotivoVerificacion.CONFLICTO_EMPLEADA, emp_titulo

        empleada_resuelta = emp_titulo or emp_color
        if empleada_resuelta is None:
            # Nunca convertir un franco/vacaciones sin empleada en cierre de todo el local
            return True, None, titulo.strip(), MotivoVerificacion.SIN_COLOR, None
        # Si escribieron texto adicional que parece apodo/typo de otra empleada, marcar conflicto
        if emp_titulo is None and len(partes) > 1:
            for parte in partes[1:]:
                parecida = _buscar_empleada_parecida(parte, empleadas)
                if parecida is not None and parecida.id != empleada_resuelta.id:
                    return True, empleada_resuelta, titulo.strip(), MotivoVerificacion.CONFLICTO_EMPLEADA, parecida
        return True, empleada_resuelta, titulo.strip(), None, None

    return False, None, None, None, None


def _partir_segmentos_titulo(titulo: str, empleadas: Sequence[Empleada]) -> list[str]:
    """Separa segmentos por guión tolerando espacios y 'Nombre Apellido-Empleada'."""
    limpio = titulo.strip()
    if re.search(r"\s[-–—]\s|\s[-–—]|[-–—]\s", limpio):
        # Cortar solo guiones con espacio en al menos un lado para preservar apellidos con guión
        partes = re.split(r"\s+[-–—]\s*|\s*[-–—]\s+", limpio)
    elif re.search(r"[-–—]", limpio):
        candidatas = [p.strip() for p in re.split(r"\s*[-–—]\s*", limpio) if p.strip()]
        # Solo partir guiones sin espacios si al final hay una empleada conocida
        # (evita romper apellidos compuestos como 'Ana Pérez-Gómez')
        if len(candidatas) >= 2 and _buscar_empleada_por_nombre(candidatas[-1], empleadas) is not None:
            partes = candidatas
        else:
            partes = [limpio]
    else:
        partes = [limpio]
    return [" ".join(p.split()) for p in partes if p.strip()]


def _extraer_empleada_de_segmentos(
    segmentos: list[str],
    empleadas: Sequence[Empleada],
) -> tuple[Empleada | None, Empleada | None, list[str]]:
    """Extrae la empleada del título: va solo al final, después del último guion (formato estándar RF14).

    - 'Julieta - Sofi': la clienta es Julieta y la empleada Sofi, aunque haya una empleada Julieta.
    - Si al final no hay una empleada, el título no nombra a ninguna (la da el color).
    - 'Ana López - Julieta - Sofi': otra empleada en el medio es un conflicto (va a verificación).
    - La misma empleada repetida en el medio ('Ana - Juli - EmpleadaDos', con EmpleadaDos como su nombre
      de antes) cuenta una sola vez. El primer segmento es siempre la clienta.
    """
    if not segmentos:
        return None, None, []

    emp_final = _buscar_empleada_por_nombre(segmentos[-1], empleadas)
    if len(segmentos) == 1:
        return (emp_final, None, []) if emp_final is not None else (None, None, list(segmentos))
    if emp_final is None:
        return None, None, list(segmentos)

    resto = segmentos[:-1]
    nombradas = [
        (idx, emp) for idx, seg in enumerate(resto) if idx > 0
        for emp in [_buscar_empleada_por_nombre(seg, empleadas)] if emp is not None
    ]
    otras = [emp for _, emp in nombradas if emp.id != emp_final.id]
    if otras:
        indices = {idx for idx, _ in nombradas}
        return emp_final, otras[0], [seg for idx, seg in enumerate(resto) if idx not in indices]
    repetidas = {idx for idx, _ in nombradas}
    return emp_final, None, [seg for idx, seg in enumerate(resto) if idx not in repetidas]


def interpretar_evento_calendar(
    titulo: str,
    color_id: str | None,
    empleadas: Sequence[Empleada],
    clientas: Sequence[Clienta],
    pais_telefono: str = "AR",
) -> ResultadoInterpretacion:
    """Interpreta un evento de Google Calendar según RF10, RF14, RF15, RF16 y RF17."""
    titulo_original = titulo or ""

    if es_titulo_libre(titulo_original, empleadas=empleadas):
        emp_libre = _buscar_empleada_por_color(color_id, empleadas)
        if emp_libre is None and re.search(r"[-–—]", titulo_original):
            partes = [p.strip() for p in re.split(r"\s*[-–—]\s*", titulo_original.strip()) if p.strip()]
            if len(partes) == 2:
                emp_libre = _buscar_empleada_por_nombre(partes[1], empleadas)
        return ResultadoInterpretacion(
            tipo=TipoEventoCalendar.LIBRE,
            titulo_original=titulo_original,
            empleada=emp_libre,
        )

    es_bloqueo, emp_bloqueo, motivo_bloqueo, motivo_verif_bloqueo, emp_conf_bloqueo = (
        detectar_bloqueo_titulo(titulo_original, color_id, empleadas)
    )
    if es_bloqueo:
        if motivo_verif_bloqueo is not None:
            # Bloqueo individual ambiguo o en conflicto -> panel de verificación, NO cierre global
            return ResultadoInterpretacion(
                tipo=TipoEventoCalendar.TURNO,
                titulo_original=titulo_original,
                empleada=emp_bloqueo,
                empleada_conflicto=emp_conf_bloqueo,
                motivo_bloqueo=motivo_bloqueo,
                motivos_verificacion=(motivo_verif_bloqueo,),
            )
        return ResultadoInterpretacion(
            tipo=TipoEventoCalendar.BLOQUEO,
            titulo_original=titulo_original,
            empleada=emp_bloqueo,
            motivo_bloqueo=motivo_bloqueo,
        )

    telefono_extraido, titulo_sin_tel = extraer_telefono_de_texto(
        titulo_original, pais=pais_telefono
    )
    clienta_por_tel = buscar_duplicado_telefono(telefono_extraido, clientas)

    emp_por_color = _buscar_empleada_por_color(color_id, empleadas)
    segmentos = _partir_segmentos_titulo(titulo_sin_tel, empleadas)
    emp_por_titulo, emp_titulo_conflicto, segmentos_restantes = _extraer_empleada_de_segmentos(
        segmentos, empleadas
    )

    motivos: list[MotivoVerificacion] = []
    empleada_final: Empleada | None = None
    empleada_conflicto: Empleada | None = None

    if emp_titulo_conflicto is not None:
        # Dos empleadas distintas nombradas en el título
        empleada_final = emp_por_color or emp_por_titulo
        empleada_conflicto = (
            emp_titulo_conflicto
            if empleada_final is None or emp_titulo_conflicto.id != empleada_final.id
            else emp_por_titulo
        )
        motivos.append(MotivoVerificacion.CONFLICTO_EMPLEADA)
    elif emp_por_color is not None and emp_por_titulo is not None:
        if emp_por_color.id != emp_por_titulo.id:
            # RF17: conflicto color ≠ título → verificación y descuento provisorio a ambas
            empleada_final = emp_por_color
            empleada_conflicto = emp_por_titulo
            motivos.append(MotivoVerificacion.CONFLICTO_EMPLEADA)
        else:
            empleada_final = emp_por_color
    elif emp_por_color is not None:
        # RF15: solo Nombre Apellido (o con servicio) + color de la empleada
        empleada_final = emp_por_color
    elif emp_por_titulo is not None:
        # RF15: sin color pero empleada clara en el título → completa color automáticamente
        empleada_final = emp_por_titulo
    else:
        # RF17: sin color ni empleada identificable
        motivos.append(MotivoVerificacion.SIN_COLOR)

    # La empleada va solo al final. Si al final no hay ninguna pero el título empieza con el nombre de una
    # ('Juli - Ana Ruiz'), está dado vuelta o es una clienta que se llama igual: no se adivina (RF15).
    if (
        emp_por_titulo is None
        and len(segmentos) >= 2
        and _buscar_empleada_por_nombre(segmentos[0], empleadas) is not None
        and MotivoVerificacion.TITULO_INVALIDO not in motivos
    ):
        motivos.append(MotivoVerificacion.TITULO_INVALIDO)

    nombre_clienta: str | None = None
    servicio: str | None = None
    if len(segmentos_restantes) == 0:
        motivos.append(MotivoVerificacion.TITULO_INVALIDO)
    elif len(segmentos_restantes) == 1:
        nombre_clienta = segmentos_restantes[0]
    elif len(segmentos_restantes) == 2:
        nombre_clienta = segmentos_restantes[0]
        servicio = segmentos_restantes[1]
        # Si el supuesto "servicio" se parece mucho a una empleada (ej. apodo 'Juli'),
        # no adivinar (RF15) y enviar a verificación.
        emp_parecida = _buscar_empleada_parecida(servicio, empleadas)
        if emp_parecida is not None:
            if empleada_final is not None and emp_parecida.id != empleada_final.id:
                empleada_conflicto = emp_parecida
                if MotivoVerificacion.CONFLICTO_EMPLEADA not in motivos:
                    motivos.append(MotivoVerificacion.CONFLICTO_EMPLEADA)
            elif MotivoVerificacion.TITULO_INVALIDO not in motivos:
                motivos.append(MotivoVerificacion.TITULO_INVALIDO)
    else:
        # Más de 2 segmentos sin contar la empleada: ambiguo, no adivinar (RF15)
        motivos.append(MotivoVerificacion.TITULO_INVALIDO)

    # Si no hubo guiones pero el nombre contiene el nombre exacto de una empleada al final
    # (ej. 'Ana López Julieta'), es un título mal separado: enviar a verificación sin adivinar.
    if nombre_clienta and len(segmentos) == 1:
        palabras_nom = nombre_clienta.split()
        if len(palabras_nom) >= 3 and _buscar_empleada_por_nombre(palabras_nom[-1], empleadas) is not None:
            if MotivoVerificacion.TITULO_INVALIDO not in motivos:
                motivos.append(MotivoVerificacion.TITULO_INVALIDO)

    clienta_exacta: Clienta | None = None
    clientas_sugeridas: tuple[Clienta, ...] = ()
    nombre_sugerido: str | None = None
    apellido_sugerido: str | None = None

    texto_previo: str | None = None
    if nombre_clienta:
        clienta_exacta, clientas_sugeridas = buscar_clientas_parecidas(
            nombre_clienta, clientas
        )
        if clienta_exacta is None:
            pedida = separar_texto_previo(nombre_clienta, clientas)
            if pedida is not None:
                # Solo se sugiere: a mano en el Calendar puede ser otra cosa («debe mil Susana Fleytas»), así que
                # pasa por Verificación. Los que agenda el sistema con «Lo pidió otra persona» ya vienen ligados.
                texto_previo, sugerida = pedida
                clientas_sugeridas = (sugerida,)
        if clienta_exacta is None:
            nom, ape, es_ambiguo = separar_nombre_apellido(nombre_clienta)
            nombre_sugerido = nom or None
            apellido_sugerido = ape or None
            if clienta_por_tel is not None:
                motivos.append(MotivoVerificacion.TELEFONO_EXISTENTE)
                if clienta_por_tel not in clientas_sugeridas:
                    clientas_sugeridas = (clienta_por_tel, *clientas_sugeridas)
            elif es_ambiguo and len(nombre_clienta.split()) >= 3:
                motivos.append(MotivoVerificacion.NOMBRE_COMPUESTO)
            else:
                motivos.append(MotivoVerificacion.NOMBRE_DESCONOCIDO)
        elif clienta_por_tel is not None and clienta_por_tel.id != clienta_exacta.id:
            # Nombre coincide con una clienta, pero el teléfono pertenece a OTRA clienta (RF16/RF19)
            motivos.append(MotivoVerificacion.TELEFONO_EXISTENTE)
            if clienta_por_tel not in clientas_sugeridas:
                clientas_sugeridas = (clienta_por_tel, *clientas_sugeridas)
        elif telefono_extraido and clienta_exacta.telefono != telefono_extraido:
            # Es una clienta de la lista, pero ese teléfono no está en su ficha (no tiene, o tiene otro): puede ser
            # su número nuevo u otra persona que se llama igual. Se confirma en Verificación (RF15/RF16).
            motivos.append(MotivoVerificacion.TELEFONO_NUEVO)

    # Normalización automática de formato y color (RF15 / RF16):
    # Solo normaliza cuando la interpretación es inequívoca y nunca adivina ante ambigüedad.
    titulo_normalizado: str | None = None
    color_id_esperado: str | None = None
    requiere_normalizar = False

    bloquea_normalizacion = any(
        m in motivos
        for m in (
            MotivoVerificacion.CONFLICTO_EMPLEADA,
            MotivoVerificacion.SIN_COLOR,
            MotivoVerificacion.TITULO_INVALIDO,
            MotivoVerificacion.NOMBRE_COMPUESTO,
            MotivoVerificacion.TELEFONO_EXISTENTE,
            MotivoVerificacion.TELEFONO_NUEVO,
        )
    )
    if not bloquea_normalizacion and empleada_final is not None and nombre_clienta is not None:
        nombre_para_titulo = (
            clienta_exacta.nombre_completo if clienta_exacta is not None else nombre_clienta
        )
        titulo_normalizado = formatear_titulo_estandar(
            nombre_para_titulo, empleada_final.nombre, servicio=servicio
        )
        color_id_esperado = empleada_final.color_id
        requiere_normalizar = (
            titulo_normalizado != titulo_original.strip()
            or (color_id or "").strip() != color_id_esperado
        )

    return ResultadoInterpretacion(
        tipo=TipoEventoCalendar.TURNO,
        titulo_original=titulo_original,
        empleada=empleada_final,
        empleada_conflicto=empleada_conflicto,
        nombre_clienta_detectado=nombre_clienta,
        servicio=servicio,
        telefono_extraido=telefono_extraido,
        clienta_exacta=clienta_exacta,
        clientas_sugeridas=clientas_sugeridas,
        clienta_por_telefono=clienta_por_tel,
        titulo_normalizado=titulo_normalizado,
        color_id_esperado=color_id_esperado,
        requiere_normalizar_calendar=requiere_normalizar,
        motivos_verificacion=tuple(motivos),
        nombre_sugerido=nombre_sugerido,
        apellido_sugerido=apellido_sugerido,
        texto_previo=texto_previo,
    )
